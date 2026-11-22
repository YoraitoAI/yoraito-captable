"""Conversion ratio and the change log (the parts of the 19 Nov review still open after #1 to #3)."""

import json

from fastapi.testclient import TestClient

from yoraito_captable import cli
from yoraito_captable import mcp_server as m
from yoraito_captable.dilution import waterfall_analysis
from yoraito_captable.models import EquityGrant, GrantType, ShareClass, ShareClassType, Stakeholder, StakeholderType
from yoraito_captable.ownership import calculate_ownership, exit_holders
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app

PEOPLE = [Stakeholder(id="f", company_id="c", name="Founder", type=StakeholderType.FOUNDER),
          Stakeholder(id="v", company_id="c", name="Fund", type=StakeholderType.INVESTOR)]
COMMON = ShareClass(id="cs", company_id="c", name="Common", type=ShareClassType.COMMON)


def grants(preferred_shares: int):
    return [EquityGrant(id="g1", company_id="c", stakeholder_id="f", share_class_id="cs", grant_type=GrantType.RSA, quantity=8_000, grant_date="2024-01-01"),
            EquityGrant(id="g2", company_id="c", stakeholder_id="v", share_class_id="ps", grant_type=GrantType.RSA, quantity=preferred_shares, grant_date="2024-06-01")]


def test_preferred_counts_as_converted_in_fully_diluted():
    # 1,000 preferred converting 2:1 are 2,000 common: fully diluted 10,000, the fund 20%. Issued stays 9,000.
    preferred = ShareClass(id="ps", company_id="c", name="Series Seed", type=ShareClassType.PREFERRED, conversion_ratio=2.0)
    result = calculate_ownership("c", PEOPLE, [COMMON, preferred], grants(1_000), {}, as_of_date="2026-01-01")
    rows = {row["name"]: row for row in result["stakeholders"]}
    assert result["total_issued"] == 9_000 and result["total_fully_diluted"] == 10_000
    assert rows["Fund"]["shares"] == 2_000 and rows["Fund"]["percentage"] == 20.0 and rows["Fund"]["preferred_conversion"] == 1_000
    issued = calculate_ownership("c", PEOPLE, [COMMON, preferred], grants(1_000), {}, as_of_date="2026-01-01", fully_diluted=False)
    assert {row["name"]: row["shares"] for row in issued["stakeholders"]}["Fund"] == 1_000
    # A ratio of 1 changes nothing.
    one = ShareClass(id="ps", company_id="c", name="Series Seed", type=ShareClassType.PREFERRED)
    assert calculate_ownership("c", PEOPLE, [COMMON, one], grants(1_000), {}, as_of_date="2026-01-01")["total_fully_diluted"] == 9_000


def test_waterfall_converts_preferred_at_its_ratio():
    # 1,000 preferred at $10 (1x preference $10,000) converting 2:1. A $100,000 exit: converting gives 2,000 of 10,000
    # common = $20,000, more than the $10,000 preference, so the fund converts and takes $20,000.
    preferred = ShareClass(id="ps", company_id="c", name="Series Seed", type=ShareClassType.PREFERRED, issue_price=10.0, conversion_ratio=2.0)
    holders = exit_holders(PEOPLE, [COMMON, preferred], grants(1_000), as_of_date="2026-01-01")
    result = waterfall_analysis(100_000, holders)
    paid = {row["name"]: row for row in result["distribution"]}
    assert paid["Fund"]["converted"] and paid["Fund"]["proceeds"] == 20_000.0 and paid["Founder"]["proceeds"] == 80_000.0


def test_every_write_is_logged_with_its_surface(capsys):
    cli.main(["company", "create", "Acme", "--date", "2026-01-01"])
    company_id = capsys.readouterr().out.split("(id: ")[1].split(")")[0]
    cli.main(["stakeholder", "add", company_id, "Founder A", "--type", "founder"])
    json.loads(m.captable_add_stakeholder(company_id, "Angel", "investor"))
    client = TestClient(app)
    assert client.post("/api/companies", data={"name": "Beta"}).status_code == 200

    store = CapTableStore()
    try:
        changes = store.get_changes(company_id)
    finally:
        store.close()
    entries = sorted((row["source"], row["entity"]) for row in changes)
    assert entries == [("cli", "company"), ("cli", "stakeholder"), ("mcp", "stakeholder")]
    assert {json.loads(row["data"])["name"] for row in changes} == {"Acme", "Founder A", "Angel"}

    # The same log through the CLI, the web app and MCP.
    cli.main(["changes", company_id])
    assert "stakeholder" in capsys.readouterr().out
    assert len(client.get(f"/api/changes/{company_id}").json()) == 3
    assert len(json.loads(m.captable_changes(company_id))) == 3
