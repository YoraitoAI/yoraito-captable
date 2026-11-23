"""The MCP server as a yoraito-mcp pack, its audit log and instructions, and the tools added for AI clients."""

import asyncio
import json
import tomllib
from pathlib import Path

import pytest
from yoraito_core.mcp import AI_BOUNDARY

from yoraito_captable import drafts, service
from yoraito_captable import mcp_server as m
from yoraito_captable.storage import CapTableStore


class FakePackServer:
    """What yoraito-mcp passes to register: tool(name, **options) and skill(path)."""

    def __init__(self):
        self.tools, self.skills = {}, []

    def tool(self, name=None, **options):
        def add(fn):
            self.tools[name] = (fn, options)
            return fn
        return add

    def skill(self, source):
        self.skills.append(source)
        return "yoraito://skills/yoraito-captable"


def test_register_adds_every_tool_and_the_skill():
    server = FakePackServer()
    m.register(server, context=None)
    listed = {t.name for t in asyncio.run(m.mcp.list_tools())}
    assert set(server.tools) == listed and all(name.startswith("captable_") for name in listed)
    # The pack gets the plain functions (yoraito-mcp audits them itself) with the same read/write hints.
    fn, options = server.tools["captable_issue_grant"]
    assert fn is m.captable_issue_grant and options["annotations"].read_only_hint is False
    skill = server.skills[0].read_text(encoding="utf-8")
    assert skill.startswith("---\nname: yoraito-captable\n") and "captable_create_draft" in skill
    entry = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["entry-points"]["yoraito.mcp_packs"]
    assert entry == {"captable": "yoraito_captable.mcp_server:register"}


def test_the_standalone_server_states_the_boundary_and_logs_every_call(tmp_path, monkeypatch):
    assert AI_BOUNDARY in m.mcp.instructions and "only by a person" in m.mcp.instructions
    monkeypatch.setattr(m.AUDIT, "path", tmp_path / "calls.jsonl")
    asyncio.run(m.mcp.call_tool("captable_list", {"what": "companies"}))
    with pytest.raises(Exception, match="cannot list 'bogus'"):
        asyncio.run(m.mcp.call_tool("captable_list", {"what": "bogus", "company_id": "x"}))
    lines = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(line["tool"], line["status"]) for line in lines] == [("captable_list", "ok"), ("captable_list", "error")]
    assert lines[1]["prev_sha256"] != lines[0]["prev_sha256"]                  # hash-chained


def test_tools_for_ai_clients():
    store = CapTableStore(source="test")
    try:
        c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
        service.add_share_class(store, c, "Common")
        options = service.add_share_class(store, c, "Options", "option").id
        ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
        service.add_valuation(store, c, 0.40, "2025-01-01")
        grant = service.issue_grant(store, c, ana, options, 48_000, "iso", "2025-01-01", 0.40).id
    finally:
        store.close()
    tasks = json.loads(m.captable_tasks(c, "2026-01-15"))
    assert "acceptance" in {t["code"] for t in tasks["tasks"]} and tasks["snapshot"]["fully_diluted"] == 48_000
    assert "no-board-approval" in {f["code"] for f in json.loads(m.captable_health(c, "2026-01-15"))["recommended"]}
    person = json.loads(m.captable_stakeholder(c, ana, "2026-03-15"))
    assert person["grants"][0]["vested"] == 14_000 and len(person["upcoming"]) == 12

    made = json.loads(m.captable_create_draft(c, [{"stakeholder": "Ana Ruiz", "share_class": "Options", "quantity": 1_000,
                                                   "exercise_price": 0.4, "grant_date": "2025-06-01"}], "From the assistant"))
    assert made["check"]["ok"] and "draft issue" in made["next"]
    store = CapTableStore(source="test")
    try:
        assert drafts.get_draft(store, made["draft_id"]).status == "in_progress"      # nothing issued
        assert len(store.get_grants(c)) == 1
    finally:
        store.close()
    assert json.loads(m.captable_tasks(c, "2026-01-15"))["drafts_in_progress"][0]["name"] == "From the assistant"

    accepted = json.loads(m.captable_record_acceptance(grant, accepted_date="2025-01-10"))
    assert accepted["accepted_date"] == "2025-01-10"
    with pytest.raises(ValueError, match="before the grant date"):
        m.captable_record_acceptance(grant, accepted_date="2024-01-01")
    package = json.loads(m.captable_export_ocf(c))
    assert package["Manifest.ocf.json"]["ocf_version"] == "1.2.0"
    assert any(t["object_type"] == "TX_EQUITY_COMPENSATION_ACCEPTANCE" for t in package["Transactions.ocf.json"]["items"])
