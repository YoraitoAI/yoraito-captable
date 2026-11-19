"""The web app, the MCP server and the CLI load a company the same way and agree on ownership."""

import json

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli
from yoraito_captable import mcp_server as m
from yoraito_captable.models import EquityGrant, GrantStatus, GrantType, StakeholderType, VestingSchedule, VestingType
from yoraito_captable.records import load_company, to_record, vesting_preset
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app


def company_with_founder_and_employee():
    company = json.loads(m.captable_create_company("Paths Co"))["id"]
    founder = json.loads(m.captable_add_stakeholder(company, "Founder", "founder"))["id"]
    employee = json.loads(m.captable_add_stakeholder(company, "Employee", "employee"))["id"]
    common = json.loads(m.captable_add_share_class(company, "Common"))["id"]
    m.captable_issue_grant(company, founder, common, 9000, "rsa", "2022-01-01", vesting="none")
    m.captable_issue_grant(company, employee, common, 1000, "iso", "2022-01-01")
    return company


def test_data_goes_to_the_test_home(yoraito_home):
    store = CapTableStore()
    store.close()
    assert str(yoraito_home) in store.db_path


def test_web_ownership_with_stakeholders():
    company = company_with_founder_and_employee()
    response = TestClient(app).get(f"/api/ownership/{company}", params={"as_of_date": "2026-01-01"})
    assert response.status_code == 200
    rows = {row["name"]: row for row in response.json()["stakeholders"]}
    assert rows["Founder"]["shares"] == 9000 and rows["Founder"]["percentage"] == 90.0
    assert rows["Employee"]["shares"] == 1000 and rows["Employee"]["vested"] == 1000  # 4 years after the grant


def test_mcp_ownership_matches_web():
    company = company_with_founder_and_employee()
    result = json.loads(m.captable_ownership(company, "2026-01-01"))
    web = TestClient(app).get(f"/api/ownership/{company}", params={"as_of_date": "2026-01-01"}).json()
    assert result == web


def test_mcp_grants_vest_on_their_schedule():
    company = json.loads(m.captable_create_company("Vesting Co"))["id"]
    employee = json.loads(m.captable_add_stakeholder(company, "Employee", "employee"))["id"]
    common = json.loads(m.captable_add_share_class(company, "Common"))["id"]
    standard = json.loads(m.captable_issue_grant(company, employee, common, 4800, "iso", "2025-01-01"))
    immediate = json.loads(m.captable_issue_grant(company, employee, common, 100, "iso", "2025-01-01", vesting="immediate"))
    assert standard["vesting_schedule_id"] and immediate["vesting_schedule_id"] is None
    # 18 months after a 1-year cliff on a 4-year schedule: 18/48 of 4,800, plus the 100 vested at once.
    result = json.loads(m.captable_ownership(company, "2026-07-01"))
    assert result["stakeholders"][0]["vested"] == 1800 + 100
    with pytest.raises(ValueError, match="unknown vesting preset"):
        m.captable_issue_grant(company, employee, common, 1, "iso", "2025-01-01", vesting="3y")


def test_cli_fully_diluted_can_be_turned_off(capsys):
    company = company_with_founder_and_employee()
    cli.main(["ownership", company, "--date", "2026-01-01"])
    out = capsys.readouterr().out
    assert "Issued shares: 9,000" in out and "Fully diluted shares: 10,000" in out and "Percentages of: fully diluted" in out
    assert "90.00%" in out
    cli.main(["ownership", company, "--date", "2026-01-01", "--no-fully-diluted"])
    out = capsys.readouterr().out
    assert "Percentages of: issued" in out and "100.00%" in out


def test_cli_vesting_presets(capsys):
    company = company_with_founder_and_employee()
    store = CapTableStore()
    founder = next(s["id"] for s in store.get_stakeholders(company) if s["name"] == "Founder")
    common = store.get_share_classes(company)[0]["id"]
    store.close()
    cli.main(["grant", "issue", company, founder, common, "4800", "--type", "rsa", "--date", "2025-01-01", "--vesting", "4y"])
    grant_id = capsys.readouterr().out.rsplit("id: ", 1)[1].strip(")\n")
    cli.main(["vesting", grant_id, "--date", "2025-07-01"])
    assert "Vested: 600" in capsys.readouterr().out  # 6 of 48 months, no cliff


def test_records_decode_enums_and_custom_schedules():
    store = CapTableStore()
    try:
        schedule = VestingSchedule(id="m1", type=VestingType.MILESTONE, custom_schedule=[{"month": 6, "percentage": 0.5}])
        store.save_vesting_schedule(schedule)
        store.save_grant(EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                                     grant_type=GrantType.NSO, quantity=10, grant_date="2025-01-01", vesting_schedule_id="m1"))
        records = load_company(store, "c1")
    finally:
        store.close()
    grant = records.grants[0]
    assert grant.grant_type is GrantType.NSO and grant.status is GrantStatus.ACTIVE
    assert records.vesting_schedules["m1"].custom_schedule == [{"month": 6, "percentage": 0.5}]
    assert to_record(type(grant), {"grant_type": "rsu", "status": "cancelled", "id": "x", "company_id": "c", "stakeholder_id": "s",
                                   "share_class_id": "sc", "ignored_column": 1}).status is GrantStatus.CANCELLED
    assert vesting_preset("none") is None
    assert StakeholderType("founder") is StakeholderType.FOUNDER
