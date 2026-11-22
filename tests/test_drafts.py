"""Issue equity in drafts: check (nothing saved), the before and after impact, and issue all or nothing."""

import json

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, drafts, service
from yoraito_captable import mcp_server as m
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app

PASTE = ("Stakeholder,Class,Type,Quantity,Price,Grant date,Board approval\n"
         "Ana Ruiz,Options,ISO,60000,0.40,2025-07-01,2025-06-25\n"
         'Ben Okoro,Options,ISO,"40,000",$0.40,2025-07-01,\n')


@pytest.fixture
def store():
    s = CapTableStore(source="test")
    yield s
    s.close()


@pytest.fixture
def co(store):
    company = service.create_company(store, "Fernhill Labs", "2025-01-01")
    common = service.add_share_class(store, company.id, "Common")
    service.add_share_class(store, company.id, "Options", "option")
    founder = service.add_stakeholder(store, company.id, "Founder", "founder")
    service.add_stakeholder(store, company.id, "Ana Ruiz", "employee")
    service.add_stakeholder(store, company.id, "Ben Okoro", "employee")
    service.issue_shares(store, company.id, founder.id, common.id, 8_000_000, 0.0001, "2025-01-01")
    plan = service.add_plan(store, company.id, "2025 Plan", 1_000_000, common.id)
    service.add_valuation(store, company.id, 0.40, "2025-06-01")
    return company, plan, founder


def test_check_reports_by_row_shows_the_impact_and_saves_nothing(store, co):
    company, plan, founder = co
    draft = drafts.create_draft(store, company.id, "July hires", plan.id)
    drafts.save_rows(store, draft.id, drafts.parse_csv(PASTE))
    outcome = drafts.check_draft(store, draft.id)
    assert outcome["ok"] and outcome["errors"] == 0
    assert outcome["rows"][1]["warnings"] == [next(w for w in outcome["rows"][1]["warnings"] if "no board approval" in w)]
    impact = outcome["impact"]
    # 8,000,000 + 60,000 + 40,000; the pool drops by 100,000; the founder goes from 100% to 8.0M / 8.1M = 98.77%.
    assert (impact["fully_diluted_before"], impact["fully_diluted_after"]) == (8_000_000, 8_100_000)
    assert impact["pools"] == [{"plan_id": plan.id, "name": "2025 Plan", "available_before": 1_000_000, "available_after": 900_000}]
    assert next(h for h in impact["holders"] if h["id"] == founder.id)["percentage_after"] == 98.77
    assert store.get_grants(company.id) == []                                   # rolled back
    assert not [c for c in store.get_changes(company.id) if c["entity"] == "grant"]


def test_a_bad_row_stops_the_whole_draft(store, co):
    company, plan, _ = co
    draft = drafts.create_draft(store, company.id, "", plan.id)
    drafts.save_rows(store, draft.id, [
        {"stakeholder": "Ana Ruiz", "class": "Options", "type": "iso", "quantity": 60_000, "price": 0.40, "grant date": "2025-07-01"},
        {"stakeholder": "Ben Okoro", "class": "Options", "type": "iso", "quantity": 950_000, "price": 0.40, "grant date": "2025-07-01"},
        {"stakeholder": "Nobody", "class": "Options", "quantity": 10, "price": 0.40, "grant date": "2025-07-01"},
        {"stakeholder": "Ana Ruiz", "class": "Options", "type": "iso", "quantity": 10, "price": 0.30, "grant date": "2025-07-01"},
    ])
    outcome = drafts.check_draft(store, draft.id)
    errors = [r["errors"] for r in outcome["rows"]]
    assert errors[0] == []
    assert "has 940,000 shares available and this grant needs 950,000" in errors[1][0]   # 1,000,000 - 60,000 left
    assert "no stakeholder 'Nobody'" in errors[2][0]
    assert "Option grant to Ana Ruiz has an exercise price of 0.3, below the 409A value of 0.4" in errors[3][0]
    with pytest.raises(service.CapTableError, match="nothing was issued: 3 error"):
        drafts.issue_draft(store, draft.id)
    assert store.get_grants(company.id) == []


def test_issue_is_all_at_once_and_final(store, co):
    company, plan, _ = co
    draft = drafts.create_draft(store, company.id, "July hires", plan.id)
    drafts.save_rows(store, draft.id, drafts.parse_csv(PASTE.replace(",", "\t").replace('"40\t000"', "40000")))
    outcome = drafts.issue_draft(store, draft.id)
    assert len(outcome["issued"]) == 2 and len(store.get_grants(company.id)) == 2
    issued = drafts.get_draft(store, draft.id)
    assert issued.status == "issued" and all(row.get("grant_id") for row in issued.rows)
    assert service.pool(store, company.id, plan.id)["available"] == 900_000
    with pytest.raises(service.CapTableError, match="already issued"):
        drafts.issue_draft(store, draft.id)
    with pytest.raises(service.CapTableError, match="cannot be changed"):
        drafts.save_rows(store, draft.id, [])


def test_web_cli_and_mcp(capsys, tmp_path, store, co):
    company, plan, _ = co
    store.close()
    client = TestClient(app)
    draft = client.post(f"/api/companies/{company.id}/drafts", json={"name": "Web hires", "plan_id": plan.id}).json()
    saved = client.post(f"/api/companies/{company.id}/drafts/{draft['id']}/rows", json={"csv": PASTE}).json()
    assert len(saved["rows"]) == 2 and saved["rows"][1]["quantity"] == 40_000
    checked = client.post(f"/api/companies/{company.id}/drafts/{draft['id']}/check").json()
    assert checked["ok"] and checked["impact"]["fully_diluted_after"] == 8_100_000
    other = client.post("/api/companies", data={"name": "Other"}).json()
    assert client.post(f"/api/companies/{other['id']}/drafts/{draft['id']}/issue").status_code == 404
    issued = client.post(f"/api/companies/{company.id}/drafts/{draft['id']}/issue").json()
    assert len(issued["issued"]) == 2

    # MCP checks a proposal and saves nothing.
    proposal = json.loads(m.captable_check_grants(company.id, [{"stakeholder": "Ana Ruiz", "share_class": "Options",
                                                                "quantity": 5_000, "exercise_price": 0.4, "grant_date": "2025-08-01"}], plan.id))
    assert proposal["ok"] and proposal["impact"]["pools"][0]["available_after"] == 895_000
    assert len(json.loads(m.captable_list("grants", company.id))) == 2

    # CLI: create, load a CSV, check, issue.
    csv_file = tmp_path / "grants.csv"
    csv_file.write_text("Stakeholder,Class,Quantity,Price,Grant date\nBen Okoro,Options,1000,0.40,2025-09-01\n", encoding="utf-8")
    cli.main(["draft", "create", company.id, "September", "--plan", plan.id])
    draft_id = capsys.readouterr().out.split("(id: ")[1].rstrip(")\n")
    cli.main(["draft", "load", draft_id, str(csv_file)])
    cli.main(["draft", "check", draft_id])
    out = capsys.readouterr().out
    assert "Loaded 1 row(s)" in out and "2025 Plan available: 900,000 -> 899,000" in out and "ready to issue" in out
    cli.main(["draft", "issue", draft_id])
    assert "Issued 1 grant(s)" in capsys.readouterr().out
