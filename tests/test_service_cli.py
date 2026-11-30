"""The CLI and MCP write through service.py: ids printed, list and show, references checked, names unique."""

import json
import re

import pytest

from yoraito_captable import cli
from yoraito_captable import mcp_server as m


def run(capsys, *argv) -> str:
    cli.main(list(argv))
    return capsys.readouterr().out


def refused(capsys, *argv) -> str:
    with pytest.raises(SystemExit) as stop:
        cli.main(list(argv))
    assert stop.value.code == 1
    return capsys.readouterr().err


def new_id(output: str) -> str:
    return re.search(r"\(id: ([^)]+)\)", output).group(1)


@pytest.fixture
def company(capsys):
    company_id = new_id(run(capsys, "company", "create", "Acme", "--date", "2026-01-15"))
    founder = new_id(run(capsys, "stakeholder", "add", company_id, "Founder A", "--type", "founder"))
    common = new_id(run(capsys, "share-class", "add", company_id, "Common"))
    return company_id, founder, common


def test_every_add_prints_the_new_id_and_list_shows_it(capsys, company):
    company_id, founder, common = company
    grant = new_id(run(capsys, "grant", "issue", company_id, founder, common, "4000", "--type", "rsa", "--date", "2026-01-15",
                       "--board-approval", "2026-01-10"))
    assert founder in run(capsys, "stakeholder", "list", company_id)
    assert common in run(capsys, "share-class", "list", company_id)
    rows = json.loads(run(capsys, "grant", "list", company_id, "--json"))
    assert [row["id"] for row in rows] == [grant] and rows[0]["board_approval_date"] == "2026-01-10"
    assert "Acme" in run(capsys, "company", "list")
    shown = run(capsys, "company", "show", company_id)
    assert "Stakeholders    1" in shown and "Grants          1" in shown
    assert "Vested on 2027-01-15: 1,000 of 4,000" in run(capsys, "grant", "show", grant, "--date", "2027-01-15")
    assert "No safes yet." in run(capsys, "safe", "list", company_id)


def test_names_are_unique_within_a_company(capsys, company):
    company_id, _, _ = company
    assert "already a stakeholder" in refused(capsys, "stakeholder", "add", company_id, "  founder   a ")
    assert "already exists" in refused(capsys, "share-class", "add", company_id, "COMMON")
    assert "already exists" in refused(capsys, "company", "create", "acme")
    # The same name in another company is fine.
    other = new_id(run(capsys, "company", "create", "Beta"))
    assert "Founder A" in run(capsys, "stakeholder", "add", other, "Founder A")


def test_references_must_exist_in_the_same_company(capsys, company):
    company_id, founder, common = company
    other = new_id(run(capsys, "company", "create", "Beta"))
    outsider = new_id(run(capsys, "stakeholder", "add", other, "Outsider"))
    assert "no stakeholder" in refused(capsys, "grant", "issue", company_id, outsider, common, "100")
    assert "no share class" in refused(capsys, "grant", "issue", company_id, founder, "missing", "100")
    assert "no company" in refused(capsys, "stakeholder", "add", "nope", "Someone")
    assert "no stakeholder" in refused(capsys, "safe", "add", company_id, "nobody", "1000")


def test_bad_values_are_refused_with_a_reason(capsys, company):
    company_id, founder, common = company
    assert "YYYY-MM-DD" in refused(capsys, "grant", "issue", company_id, founder, common, "100", "--date", "03/04/2026")
    assert "more than zero" in refused(capsys, "grant", "issue", company_id, founder, common, "0")
    assert "fraction" in refused(capsys, "safe", "add", company_id, founder, "1000", "--discount", "20")
    assert "more than zero" in refused(capsys, "valuation", "add", company_id, "0")


def test_mcp_writes_are_checked_the_same_way_and_list(capsys, company):
    company_id, founder, common = company
    with pytest.raises(ValueError, match="already a stakeholder"):
        m.captable_add_stakeholder(company_id, "Founder A")
    with pytest.raises(ValueError, match="no share class"):
        m.captable_issue_grant(company_id, founder, "missing", 10)
    grant = json.loads(m.captable_issue_grant(company_id, founder, common, 10, "rsa", "2026-02-01"))
    listed = json.loads(m.captable_list("grants", company_id))
    assert [row["id"] for row in listed] == [grant["id"]]
    assert {row["name"] for row in json.loads(m.captable_list("companies"))} == {"Acme"}


def test_web_company_create_uses_the_same_checks(company):
    from fastapi.testclient import TestClient
    from yoraito_captable.web.app import app
    client = TestClient(app)
    refused = client.post("/api/companies", data={"name": " ACME "})
    assert refused.status_code == 400 and "already exists" in refused.json()["detail"]
    assert client.post("/api/companies", data={"name": "Gamma", "incorporation_date": "2026-13-40"}).status_code == 400
    assert client.post("/api/companies", data={"name": "Gamma"}).status_code == 200


def test_companies_are_us_only_for_now():
    from yoraito_captable import service
    from yoraito_captable.storage import CapTableStore

    store = CapTableStore(source="test")
    # Compliance (409A, ISO limits, Rule 701, Form 3921) and the dollar amounts are US rules, so other countries
    # are refused with the reason, rather than created and shown US checks.
    for i, name in enumerate(("US", "us", "USA", "United States")):
        assert service.create_company(store, f"Acme {i}", "", name).jurisdiction == "US"
    for other in ("IN", "India", "UK", "SG"):
        with pytest.raises(service.CapTableError, match="Only US companies are supported for now"):
            service.create_company(store, f"Elsewhere {other}", "", other)
    store.close()


def test_an_older_non_us_company_is_told_its_checks_are_us_only():
    from fastapi.testclient import TestClient

    from yoraito_captable.models import Company
    from yoraito_captable.storage import CapTableStore
    from yoraito_captable.web.app import app

    store = CapTableStore(source="test")  # YORAITO_HOME is a temporary folder (conftest)
    store.save_company(Company(id="old-in", name="Old India Co", jurisdiction="IN"))
    store.close()
    client = TestClient(app)
    tasks = client.get("/api/companies/old-in/dashboard").json()["tasks"]
    assert tasks[0]["code"] == "jurisdiction" and "US only" in tasks[0]["title"]
    refused = client.post("/api/companies", data={"name": "New India Co", "jurisdiction": "IN"})
    assert refused.status_code == 400 and "Only US companies" in refused.json()["detail"]
