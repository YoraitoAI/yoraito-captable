"""Yoraito AI in the web app: answers from the app's own tools, numbers checked, names hidden from models that do not
run here, grants proposed but never saved by the model."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import assistant, drafts, importer, llm, service
from yoraito_captable.assistant import ask, unchecked_numbers
from yoraito_captable.storage import CapTableStore

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


class Script:
    """A stand-in model: returns the replies in order and keeps every conversation it was sent."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.replies.pop(0)


def call(tool, **arguments):
    return {"content": "", "tool_calls": [{"id": f"c-{tool}", "name": tool, "arguments": arguments}]}


def say(text):
    return {"content": text, "tool_calls": []}


@pytest.fixture
def birchway(monkeypatch):
    monkeypatch.setattr(assistant, "describe_model", lambda: {"configured": True, "provider": "ollama", "model": "test", "local": True})
    store = CapTableStore(source="test")
    company = service.create_company(store, "Birchway Labs", "2025-03-03").id
    assert importer.preview(store, company, importer.read_xlsx((EXAMPLES / "Birchway Labs cap table.xlsx").read_bytes()), commit=True)["ok"]
    service.add_stakeholder(store, company, "Ana Ruiz", "employee")
    yield store, company
    store.close()


def test_it_answers_from_the_cap_table_and_says_what_it_read(birchway):
    store, company = birchway
    model = Script(call("cap_table"), say("Rhea Castillo holds the most: 5,000,000 shares, 46.06% fully diluted."))
    result = ask(store, company, [{"role": "user", "content": "Who owns the most?"}], "2026-11-23", chat=model)
    assert result["error"] is None and result["unchecked"] == []
    assert result["steps"] == [{"tool": "cap_table", "label": "Read the cap table on 23 Nov 2026", "href": "#/captable", "ok": True}]
    tool_reply = model.seen[1][-1]
    assert tool_reply["role"] == "tool" and '"fully_diluted_shares": "10,855,552"' in tool_reply["content"]


def test_a_number_that_is_not_in_the_data_is_flagged(birchway):
    store, company = birchway
    model = Script(call("cap_table"), say("The founders hold 46% and 32%, so 78.30% together."))
    result = ask(store, company, [{"role": "user", "content": "What do the founders hold?"}], "2026-11-23", chat=model)
    assert result["unchecked"] == ["78.30%"]          # 46% and 32% are roundings of 46.06 and 32.24; the sum is not data


def test_numbers_are_matched_at_the_precision_written():
    data = [{"pct": 46.06, "shares": 10855552, "price": 1.963723, "raise": 5000000, "on": "2026-11-23"}]
    text = "46% of 10,855,552 shares, about 10.9 million; $1.96 a share; a $5M round; 3 grants over 12 months on 2026-11-23."
    assert unchecked_numbers(text, data) == []
    assert unchecked_numbers("47% and $2.10", data) == ["47%", "$2.10"]


def test_a_model_that_does_not_run_here_never_sees_a_name(birchway, monkeypatch):
    store, company = birchway
    monkeypatch.setattr(assistant, "describe_model", lambda: {"configured": True, "provider": "openai", "model": "x", "local": False})
    people = sorted(p["name"] for p in store.get_stakeholders(company))
    mira = f"Stakeholder {people.index('Mira Patel') + 1}"
    model = Script(call("holder", name=mira), say(f"{mira} has 20,000 vested options."))
    result = ask(store, company, [{"role": "user", "content": "How much has Mira Patel vested?"}], "2026-11-23", chat=model)
    sent = " ".join(m.get("content") or "" for conversation in model.seen for m in conversation)
    assert not any(name in sent for name in people)                    # not in the question, not in the tool's answer
    assert mira in sent
    assert result["answer"] == "Mira Patel has 20,000 vested options."  # names put back here
    assert result["steps"][0]["label"] == "Read Mira Patel's grants and vesting"


def test_grants_are_proposed_and_checked_but_nothing_is_saved(birchway):
    store, company = birchway
    grants_before = len(store.get_grants(company))
    model = Script(call("propose_grants", grants=[{"name": "ana ruiz", "quantity": 30000, "grant_type": "iso"}]),
                   say("The grant is ready to apply; the check found the 409A is more than a year old."))
    result = ask(store, company, [{"role": "user", "content": "Grant Ana Ruiz 30,000 ISOs"}], "2026-11-23", chat=model)
    proposal = result["proposal"]
    assert proposal["rows"] == [{"stakeholder": "Ana Ruiz", "grant_type": "iso", "quantity": 30000, "grant_date": "2026-11-23",
                                 "vesting": "4y1c", "share_class": "Options", "exercise_price": 0.2}]
    assert not proposal["ok"] and any("409A" in e for e in proposal["errors"])
    assert proposal["fully_diluted_after"] - proposal["fully_diluted_before"] >= 30000
    assert len(store.get_grants(company)) == grants_before and drafts.list_drafts(store, company) == []
    service.add_valuation(store, company, 0.45, "2026-11-01", "Carver Valuation Partners")
    again = ask(store, company, [{"role": "user", "content": "Grant Ana Ruiz 30,000 ISOs"}], "2026-11-23",
                chat=Script(call("propose_grants", grants=[{"name": "Ana Ruiz", "quantity": 30000}]), say("Ready to apply.")))
    assert again["proposal"]["ok"] and again["proposal"]["rows"][0]["exercise_price"] == 0.45


def test_an_answer_without_looking_is_asked_again_and_then_marked(birchway):
    store, company = birchway
    model = Script(say("Probably the founders."), say("The founders, most likely."))
    result = ask(store, company, [{"role": "user", "content": "Who owns the most?"}], "2026-11-23", chat=model)
    assert "Use the tools" in model.seen[1][-1]["content"]
    assert result["answer"] == "The founders, most likely." and result["steps"] == []


def test_a_bad_tool_call_is_answered_with_the_reason(birchway):
    store, company = birchway
    model = Script(call("holder", name="Nobody Here"), say("There is no such stakeholder."))
    result = ask(store, company, [{"role": "user", "content": "What does Nobody Here hold?"}], "2026-11-23", chat=model)
    assert "no stakeholder called 'Nobody Here'" in model.seen[1][-1]["content"]
    assert result["steps"][0] == {"tool": "holder", "label": "Could not use holder for Nobody Here", "href": "", "ok": False}


def test_without_a_model_it_says_how_to_set_one_up(birchway, monkeypatch):
    store, company = birchway
    monkeypatch.setattr(assistant, "get_chat_call", lambda: None)
    result = ask(store, company, [{"role": "user", "content": "Who owns the most?"}], "2026-11-23")
    assert result["answer"] is None and "Ollama" in result["error"]


def test_the_web_app_answers_and_describes_the_model(birchway, monkeypatch):
    store, company = birchway
    monkeypatch.setattr(assistant, "get_chat_call", lambda: Script(call("tasks"), say("Record a new 409A.")))
    monkeypatch.setattr(llm, "_resolve", lambda: {"provider": "ollama", "api_key": "", "base_url": "http://localhost:11434/v1",
                                                  "model": "qwen3.5:4b", "local": True})
    from yoraito_captable.web.app import app
    client = TestClient(app)
    reply = client.post(f"/api/companies/{company}/assistant", json={"messages": [{"role": "user", "content": "What needs doing?"}],
                                                                       "as_of_date": "2026-11-23"})
    assert reply.status_code == 200 and reply.json()["answer"] == "Record a new 409A."
    assert reply.json()["steps"][0]["href"] == "#/dashboard"
    assert client.get("/api/assistant").json() == {"configured": True, "provider": "ollama", "model": "qwen3.5:4b", "local": True}
    assert client.post(f"/api/companies/{company}/assistant", json={"messages": []}).status_code == 400


# ---- each provider's wire format ---------------------------------------------------------------------------------

CONVERSATION = [{"role": "system", "content": "rules"}, {"role": "user", "content": "q"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "cap_table", "arguments": {"as_of": "2026-11-23"}}]},
                {"role": "tool", "tool_call_id": "c1", "name": "cap_table", "content": "{}"}]
TOOLS = [{"name": "cap_table", "description": "d", "parameters": {"type": "object", "properties": {}}}]


def capture(monkeypatch, reply):
    sent = {}

    def fake(url, body, headers=None):
        sent.update(url=url, body=body, headers=headers or {})
        return reply
    monkeypatch.setattr(llm, "_post_json", fake)
    return sent


def test_ollama_gets_its_own_format_without_thinking(monkeypatch):
    sent = capture(monkeypatch, {"message": {"content": "", "tool_calls": [{"function": {"name": "tasks", "arguments": {}}}]}})
    out = llm._make_ollama_chat("http://localhost:11434/v1", "qwen3.5:4b")(CONVERSATION, TOOLS)
    assert sent["url"] == "http://localhost:11434/api/chat" and sent["body"]["think"] is False
    assert sent["body"]["messages"][3] == {"role": "tool", "content": "{}", "tool_name": "cap_table"}
    assert sent["body"]["messages"][2]["tool_calls"] == [{"function": {"name": "cap_table", "arguments": {"as_of": "2026-11-23"}}}]
    assert out == {"content": "", "tool_calls": [{"id": "call_0", "name": "tasks", "arguments": {}}]}


def test_openai_compatible_servers_get_json_arguments(monkeypatch):
    sent = capture(monkeypatch, {"choices": [{"message": {"content": "done", "tool_calls": None}}]})
    out = llm._make_openai_chat("key", "https://openrouter.ai/api/v1", "m")(CONVERSATION, TOOLS)
    assert sent["url"] == "https://openrouter.ai/api/v1/chat/completions" and sent["headers"]["Authorization"] == "Bearer key"
    assert sent["body"]["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"as_of": "2026-11-23"}'
    assert sent["body"]["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "{}"}
    assert out == {"content": "done", "tool_calls": []}


def test_anthropic_gets_the_system_apart_and_tool_results_as_blocks(monkeypatch):
    sent = capture(monkeypatch, {"content": [{"type": "text", "text": "ok"}, {"type": "tool_use", "id": "t", "name": "tasks", "input": {}}]})
    out = llm._make_anthropic_chat("sk-ant-x", "claude")(CONVERSATION, TOOLS)
    assert sent["body"]["system"] == "rules" and sent["headers"]["x-api-key"] == "sk-ant-x"
    assert sent["body"]["messages"][1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "cap_table", "input": {"as_of": "2026-11-23"}}
    assert sent["body"]["messages"][2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "{}"}]}
    assert sent["body"]["tools"][0]["input_schema"] == {"type": "object", "properties": {}}
    assert out == {"content": "ok", "tool_calls": [{"id": "t", "name": "tasks", "arguments": {}}]}


def test_the_one_shot_ai_features_use_ollama_without_the_openai_package(monkeypatch):
    monkeypatch.setattr(llm, "_resolve", lambda: {"provider": "ollama", "api_key": "ollama", "base_url": "http://localhost:11434/v1",
                                                  "model": "qwen3.5:4b", "local": True})
    sent = capture(monkeypatch, {"message": {"content": "[\"a note\"]"}})
    assert llm.get_llm_call()("system", "user") == "[\"a note\"]"
    assert sent["url"].endswith("/api/chat") and "tools" not in sent["body"]


def test_a_name_is_matched_only_when_it_means_one_person(birchway):
    store, company = birchway
    ctx = assistant.Context(store, company, "2026-11-23")
    assert ctx.holder("mira").name == "Mira Patel" and ctx.holder("Patel").name == "Mira Patel"
    assert ctx.holder("Mira Patell").name == "Mira Patel"                       # a near spelling
    for unclear in ("Mira Castillo", "Weber Castillo"):                        # two people share a word with it
        with pytest.raises(service.CapTableError, match="use one of these names exactly"):
            ctx.holder(unclear)


def test_dates_are_checked_against_the_dates_in_the_data():
    data = [{"next": [{"date": "2027-11-24", "shares": 7500}, {"date": "2027-12-01", "shares": 1250}]}]
    assert unchecked_numbers("7,500 vest on November 24, 2027 and 1,250 on 1 Dec 2027 (2027-12-01).", data) == []
    assert unchecked_numbers("7,500 vest on November 26, 2027.", data) == ["November 26, 2027"]
    assert unchecked_numbers("It vests each November 24.", data) == []      # no year: not a date to check
