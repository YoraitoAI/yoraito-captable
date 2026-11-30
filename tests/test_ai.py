"""AI features: code findings first, nothing identifying sent, failures said, proposals marked."""

import asyncio
import subprocess
import sys
import textwrap

import pytest

from yoraito_captable import ai, mcp_server
from yoraito_captable.checks import anomaly_findings, compliance_findings
from yoraito_captable.models import (
    SAFE, EquityGrant, GrantType, Stakeholder, StakeholderType, Valuation, VestingSchedule, VestingType,
)
from yoraito_captable.records import CompanyRecords
from yoraito_captable.storage import CapTableStore


def records() -> CompanyRecords:
    people = [
        Stakeholder(id="f", company_id="c", name="Asha Rao", email="asha@example.com", type=StakeholderType.FOUNDER),
        Stakeholder(id="d", company_id="c", name="Dev Shah", email="dev@example.com", type=StakeholderType.ADVISOR),
        Stakeholder(id="i", company_id="c", name="Iris Fund", type=StakeholderType.INVESTOR),
    ]
    grants = [
        EquityGrant(id="g1", company_id="c", stakeholder_id="f", share_class_id="x", grant_type=GrantType.RSA, quantity=9_000_000,
                    grant_date="2024-01-01", board_approval_date="2024-01-01"),
        # An ISO to an advisor, priced below the 409A, no board approval, expired but still active.
        EquityGrant(id="g2", company_id="c", stakeholder_id="d", share_class_id="x", grant_type=GrantType.ISO, quantity=50_000,
                    grant_date="2025-06-01", exercise_price=0.05, expiration_date="2025-12-31", vesting_schedule_id="v"),
        EquityGrant(id="g3", company_id="c", stakeholder_id="d", share_class_id="x", grant_type=GrantType.ISO, quantity=50_000,
                    grant_date="2025-06-01", exercise_price=0.05, expiration_date="2025-12-31", vesting_schedule_id="v"),
    ]
    return CompanyRecords(stakeholders=people, grants=grants,
                          safes=[SAFE(id="s", company_id="c", investor_id="i", amount=100_000)],
                          valuations=[Valuation(id="v1", company_id="c", date="2025-01-15", fmv_per_share=0.10)],
                          vesting_schedules={"v": VestingSchedule(id="v", type=VestingType.CLIFF)})


def codes(findings):
    return sorted({finding["code"] for finding in findings})


def test_checks_are_code():
    from datetime import date
    assert codes(compliance_findings(records(), date(2026, 6, 1))) == ["409a-expired", "below-fmv", "iso-non-employee", "no-board-approval"]
    found = anomaly_findings(records(), date(2026, 6, 1))
    assert codes(found) == ["concentration", "duplicate-grant", "expired-active", "safe-no-terms"]
    assert any("Asha Rao holds" in finding["message"] for finding in found)


def test_without_a_model_the_findings_are_still_there(monkeypatch):
    monkeypatch.setattr(ai, "get_llm_call", lambda: None)
    result = ai.check_compliance(records())
    assert result["findings"] and result["ai_notes"] is None and result["ai_error"] == ai.NO_MODEL
    proposal = ai.suggest_grant_size("engineer", "senior", "series_a")
    assert proposal["kind"] == "AI proposal" and proposal["proposal"] is None and "not calculated" in proposal["note"]
    assert "AI not available" in ai.explain_scenario({"scenario": "A"})


def test_the_model_sees_labels_and_answers_come_back_with_names(monkeypatch):
    sent = []

    def model(system, prompt):
        sent.append(prompt)
        return '["Stakeholder 2 is an advisor holding ISOs", "Check Stakeholder 1 vesting"]'

    monkeypatch.setattr(ai, "get_llm_call", lambda: model)
    result = ai.detect_anomalies(records())
    prompt = sent[0]
    for secret in ("Asha Rao", "Dev Shah", "Iris Fund", "asha@example.com", "dev@example.com"):
        assert secret not in prompt
    assert "Stakeholder 1 holds" in prompt  # the code's finding, with a label
    assert result["ai_notes"] == ["Dev Shah is an advisor holding ISOs", "Check Asha Rao vesting"]
    assert result["ai_error"] is None and result["findings"]


def test_failures_and_oversized_tables_are_said(monkeypatch):
    def broken(system, prompt):
        raise TimeoutError("no answer in 120 s")

    monkeypatch.setattr(ai, "get_llm_call", lambda: broken)
    result = ai.check_compliance(records())
    assert result["ai_error"] == "The AI model failed: no answer in 120 s" and result["findings"]
    calls = []
    monkeypatch.setattr(ai, "get_llm_call", lambda: (lambda system, prompt: calls.append(prompt) or "[]"))
    monkeypatch.setattr(ai, "MAX_PAYLOAD_CHARS", 500)
    result = ai.check_compliance(records())
    assert "nothing was sent" in result["ai_error"] and not calls


def test_scenario_explanations_use_labels(monkeypatch):
    sent = []
    monkeypatch.setattr(ai, "get_llm_call", lambda: (lambda system, prompt: sent.append(prompt) or "Holder 1 keeps 70%."))
    text = ai.explain_scenario({"ownership_before": {"Asha Rao": 100.0}, "ownership_after": {"Asha Rao": 70.0, "New Investor": 20.0}})
    assert "Asha Rao" not in sent[0] and text == "Asha Rao keeps 70%."


def test_mcp_tools_say_whether_they_write():
    tools = {tool.name: tool for tool in asyncio.run(mcp_server.mcp.list_tools())}
    assert len(tools) >= 15
    assert all(tool.annotations is not None and tool.annotations.read_only_hint is not None for tool in tools.values())
    assert tools["captable_issue_grant"].annotations.read_only_hint is False
    assert tools["captable_ownership"].annotations.read_only_hint is True
    assert tools["captable_changes"].annotations.read_only_hint is True
    writes = {name for name, tool in tools.items() if tool.annotations.read_only_hint is False}
    assert writes == {"captable_create_company", "captable_add_stakeholder", "captable_add_share_class", "captable_issue_grant",
                      "captable_add_safe", "captable_add_note", "captable_track_valuation", "captable_add_plan",
                      "captable_add_round", "captable_issue_shares", "captable_record_transaction", "captable_create_draft",
                      "captable_record_acceptance", "captable_set_holder_terms"}


def test_a_database_held_by_another_process_gets_a_clear_message(yoraito_home):
    store = CapTableStore()
    path = store.db_path
    store.close()
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import duckdb, sys, time
        connection = duckdb.connect({path!r})
        print("ready", flush=True)
        sys.stdin.readline()
    """)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "ready"
        with pytest.raises(RuntimeError, match="open in another yoraito-captable process"):
            CapTableStore(path)
    finally:
        holder.stdin.close()
        holder.wait(timeout=30)
