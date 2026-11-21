"""Equity plans (the option pool), stock issuances, rounds and transactions (exercise, cancel, expire, repurchase,
transfer), and ownership on a date. Every number is worked out by hand in the comments."""

import json
import re

import pytest

from yoraito_captable import cli, service
from yoraito_captable import mcp_server as m
from yoraito_captable.records import load_company, ownership_of, waterfall_holders
from yoraito_captable.storage import CapTableStore


@pytest.fixture
def store():
    s = CapTableStore(source="test")
    yield s
    s.close()


@pytest.fixture
def acme(store):
    company = service.create_company(store, "Acme", "2025-01-01")
    founder = service.add_stakeholder(store, company.id, "Founder", "founder")
    employee = service.add_stakeholder(store, company.id, "Employee", "employee")
    common = service.add_share_class(store, company.id, "Common")
    options = service.add_share_class(store, company.id, "Options", "option")
    stock = service.issue_shares(store, company.id, founder.id, common.id, 8_000_000, 0.0001, "2025-01-01", "CS-1")
    plan = service.add_plan(store, company.id, "2025 Plan", 1_000_000, common.id)
    # 48,000 ISOs, monthly over 48 months after a 12-month cliff: 12,000 vest on 2026-01-01, then 1,000 a month.
    grant = service.issue_grant(store, company.id, employee.id, options.id, 48_000, "iso", "2025-01-01", 0.10, plan_id=plan.id)
    return dict(company=company, founder=founder, employee=employee, common=common, options=options, stock=stock,
                plan=plan, grant=grant)


def row(result, stakeholder_id):
    return next(r for r in result["stakeholders"] if r["id"] == stakeholder_id)


def test_exercise_turns_vested_options_into_shares_from_its_date(store, acme):
    company, grant, employee = acme["company"], acme["grant"], acme["employee"]
    with pytest.raises(service.CapTableError, match="12,000 options .* can be exercised"):
        service.exercise(store, grant.id, 12_001, "2026-01-15")
    service.exercise(store, grant.id, 10_000, "2026-01-15")
    with pytest.raises(service.CapTableError, match="2,000 options"):
        service.exercise(store, grant.id, 2_001, "2026-01-20")

    records = load_company(store, company.id)
    before = ownership_of(records, company.id, "2025-12-31")
    assert (row(before, employee.id)["issued"], row(before, employee.id)["options"]) == (0, 48_000)
    after = ownership_of(records, company.id, "2026-02-01")
    assert (row(after, employee.id)["issued"], row(after, employee.id)["options"]) == (10_000, 38_000)
    # 8,000,000 founder shares + 10,000 exercised; fully diluted adds the 38,000 options left.
    assert (after["total_issued"], after["total_fully_diluted"]) == (8_010_000, 8_048_000)
    assert after["pools"] == [{"plan_id": acme["plan"].id, "name": "2025 Plan", "authorized": 1_000_000, "granted": 48_000,
                               "exercised": 10_000, "returned": 0, "outstanding": 38_000, "available": 952_000}]


def test_cancel_stops_vesting_and_returns_shares_to_the_pool(store, acme):
    company, grant, employee, plan = acme["company"], acme["grant"], acme["employee"], acme["plan"]
    service.exercise(store, grant.id, 10_000, "2026-01-15")
    # Leaves on 2026-06-30: 17 months vested = 17,000; the 31,000 unvested are cancelled.
    service.cancel(store, grant.id, 31_000, "2026-06-30")
    later = ownership_of(load_company(store, company.id), company.id, "2027-06-01")
    assert row(later, employee.id)["vested"] == 17_000          # no more vesting after leaving
    assert (row(later, employee.id)["issued"], row(later, employee.id)["options"]) == (10_000, 7_000)
    assert service.pool(store, company.id, plan.id)["available"] == 983_000
    # The 7,000 vested options left expire after 90 days; quantity 0 means everything left.
    service.cancel(store, grant.id, 0, "2026-09-28", expire=True)
    assert service.pool(store, company.id, plan.id)["available"] == 990_000
    with pytest.raises(service.CapTableError, match="0 left to cancel"):
        service.cancel(store, grant.id, 1, "2026-10-01")
    with pytest.raises(service.CapTableError, match="has 990,000 shares available and this grant needs 990,001"):
        service.issue_grant(store, company.id, employee.id, acme["options"].id, 990_001, "iso", "2026-10-01", plan_id=plan.id)


def test_the_available_pool_can_be_counted_in_fully_diluted(store, acme):
    company = acme["company"]
    service.exercise(store, acme["grant"].id, 10_000, "2026-01-15")
    service.cancel(store, acme["grant"].id, 0, "2026-06-30")   # everything left: 38,000
    records = load_company(store, company.id)
    without = ownership_of(records, company.id, "2027-01-01")
    assert without["total_fully_diluted"] == 8_010_000
    pooled = ownership_of(records, company.id, "2027-01-01", include_unallocated_pool=True)
    # 1,000,000 authorized - 10,000 exercised = 990,000 available; 8,010,000 + 990,000 = 9,000,000.
    assert pooled["total_fully_diluted"] == 9_000_000
    pool_row = row(pooled, f"pool:{acme['plan'].id}")
    assert (pool_row["name"], pool_row["shares"], pool_row["percentage"]) == ("Available pool (2025 Plan)", 990_000, 11.0)


def test_round_issuance_transfer_and_repurchase(store, acme):
    company, founder = acme["company"], acme["founder"]
    fund = service.add_stakeholder(store, company.id, "Fund", "investor")
    angel = service.add_stakeholder(store, company.id, "Angel", "investor")
    series_a = service.add_share_class(store, company.id, "Series A", "preferred", issue_price=1.0)
    round_ = service.add_round(store, company.id, "Series A", "2026-03-01", 1.0, 8_000_000, series_a.id)
    shares = service.issue_shares(store, company.id, fund.id, series_a.id, 2_000_000, round_id=round_.id)
    assert (shares.price_per_share, shares.issue_date) == (1.0, "2026-03-01")   # from the round

    service.transfer(store, shares.id, angel.id, 500_000, "2026-04-01")
    with pytest.raises(service.CapTableError, match="holds 1,500,000 shares"):
        service.transfer(store, shares.id, angel.id, 1_600_000, "2026-05-01")
    # Back-dated before the first transfer: the fund held 2,000,000 then, but only 1,500,000 are left now.
    with pytest.raises(service.CapTableError, match="holds 1,500,000 shares"):
        service.transfer(store, shares.id, angel.id, 1_800_000, "2026-03-15")
    service.repurchase(store, acme["stock"].id, 1_000_000, 0.0001, "2026-05-01")

    records = load_company(store, company.id)
    march = ownership_of(records, company.id, "2026-03-15", fully_diluted=False)
    assert (row(march, fund.id)["issued"], row(march, angel.id)["issued"], row(march, founder.id)["issued"]) == (2_000_000, 0, 8_000_000)
    june = ownership_of(records, company.id, "2026-06-01", fully_diluted=False)
    assert (row(june, fund.id)["issued"], row(june, angel.id)["issued"], row(june, founder.id)["issued"]) == (1_500_000, 500_000, 7_000_000)

    holders = {h.name: h for h in waterfall_holders(records, "2026-06-01")}
    assert (holders["Fund"].shares, holders["Fund"].preference) == (1_500_000, 1_500_000)
    assert (holders["Angel"].shares, holders["Angel"].preference) == (500_000, 500_000)
    assert holders["Founder"].shares == 7_000_000


def test_wrong_transactions_are_refused(store, acme):
    company = acme["company"]
    with pytest.raises(service.CapTableError, match="is a option class"):
        service.issue_shares(store, company.id, acme["founder"].id, acme["options"].id, 10)
    with pytest.raises(service.CapTableError, match="certificate 'cs-1' is already used"):
        service.issue_shares(store, company.id, acme["founder"].id, acme["common"].id, 10, certificate="cs-1")
    with pytest.raises(service.CapTableError, match="only issued stock can be transferred"):
        service.transfer(store, acme["grant"].id, acme["founder"].id, 1)
    with pytest.raises(service.CapTableError, match="before the grant date"):
        service.exercise(store, acme["grant"].id, 1, "2024-12-31")
    with pytest.raises(service.CapTableError, match="needs a different stakeholder"):
        service.transfer(store, acme["stock"].id, acme["founder"].id, 1)
    rsu = service.issue_grant(store, company.id, acme["employee"].id, acme["common"].id, 100, "rsu", "2025-01-01")
    with pytest.raises(service.CapTableError, match="only ISO and NSO"):
        service.exercise(store, rsu.id, 1)


def test_cli_and_mcp(capsys, store, acme):
    company, grant = acme["company"], acme["grant"]
    store.close()  # the CLI opens the database itself
    cli.main(["exercise", grant.id, "5000", "--date", "2026-02-01"])
    assert re.search(r"Exercised 5,000 options of grant \S+ on 2026-02-01 at 0.1 \(id: \S+\)", capsys.readouterr().out)
    cli.main(["ownership", company.id, "--date", "2026-03-01", "--include-pool"])
    out = capsys.readouterr().out
    assert "Pool 2025 Plan: 1,000,000 authorized, 43,000 outstanding, 5,000 exercised, 952,000 available (counted in fully diluted)" in out
    cli.main(["plan", "list", company.id, "--json"])
    assert json.loads(capsys.readouterr().out)[0]["available"] == 952_000
    cli.main(["transaction", "list", company.id])
    assert "exercise" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["exercise", grant.id, "999999", "--date", "2026-02-01"])
    assert "Error:" in capsys.readouterr().err

    with pytest.raises(ValueError, match="kind must be"):
        m.captable_record_transaction("gift", grant.id, 1)
    done = json.loads(m.captable_record_transaction("cancel", grant.id, 0, "2026-03-01"))
    assert (done["kind"], done["quantity"]) == ("cancel", 43_000)
    assert json.loads(m.captable_list("transactions", company.id))[1]["kind"] == "cancel"


def test_an_over_granted_plan_is_flagged(store, acme):
    """Data saved without the service (an import, an older database) can over-grant; the checks say so."""
    from dataclasses import replace
    from yoraito_captable.checks import anomaly_findings
    store.save_grant(replace(acme["grant"], id="big", quantity=960_000, grant_date="2025-02-01"))
    findings = [f for f in anomaly_findings(load_company(store, acme["company"].id)) if f["code"] == "pool-over-granted"]
    # 48,000 + 960,000 = 1,008,000 granted against 1,000,000 authorized.
    assert [f["message"] for f in findings] == ["Plan 2025 Plan has granted 8,000 shares more than its 1,000,000 authorized."]
