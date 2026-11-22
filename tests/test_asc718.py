"""ASC 718: Black-Scholes, the simplified-method term, straight-line recognition and forfeitures."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, service
from yoraito_captable import mcp_server as m
from yoraito_captable.asc718 import black_scholes, expense, grant_values
from yoraito_captable.records import load_company
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app


def test_black_scholes_textbook_value():
    # Hull's example: S = K = 100, one year, 20% volatility, 5% rate: 10.4506.
    assert round(black_scholes(100, 100, 1, 0.2, 0.05), 4) == 10.4506
    assert black_scholes(10, 0, 4, 0.5, 0.03) == 10                       # no strike: the share itself
    assert black_scholes(10, 4, 0, 0.5, 0.03) == 6                        # no time: the intrinsic value


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    options = service.add_share_class(store, c, "Options", "option").id
    common = service.add_share_class(store, c, "Common").id
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
    ben = service.add_stakeholder(store, c, "Ben Okoro", "employee").id
    service.add_valuation(store, c, 0.40, "2025-01-01")
    iso = service.issue_grant(store, c, ana, options, 48_000, "iso", "2025-01-01", 0.40).id
    rsu = service.issue_grant(store, c, ben, common, 4_800, "rsu", "2025-01-01").id
    yield store, c, iso, rsu
    store.close()


def test_fair_value_inputs(co):
    store, c, iso, rsu = co
    values = {v["grant_id"]: v for v in grant_values(load_company(store, c), 0.6, 0.04)}
    # Vesting: 12,000 at one year, then 1,000 a month to 48 months: a weighted average of 25.875 months (2.16 years).
    # Simplified term = (2.16 + 10) / 2, about 6.08 years.
    assert abs(values[iso]["expected_term_years"] - 6.078) < 0.01
    assert values[iso]["fair_value_per_share"] == round(black_scholes(0.40, 0.40, values[iso]["expected_term_years"], 0.6, 0.04), 6)
    assert values[iso]["fair_value"] == round(values[iso]["fair_value_per_share"] * 48_000, 2)
    assert (values[rsu]["fair_value_per_share"], values[rsu]["fair_value"]) == (0.4, 1_920.0)   # RSU: the FMV


def test_straight_line_adds_up_to_the_fair_value(co):
    store, c, iso, rsu = co
    report = expense(load_company(store, c), "2025-01-01", "2029-03-31", "quarter")
    by_grant = {e["grant_id"]: e for e in report["expense"]}
    fair = {v["grant_id"]: v["fair_value"] for v in report["grants"]}
    # Over the whole vesting period every dollar of fair value is expensed, and none before the grant.
    assert abs(sum(by_grant[iso]["by_period"]) - fair[iso]) < 0.05 and abs(sum(by_grant[rsu]["by_period"]) - 1_920) < 0.05
    # The first quarter: straight line (89 of 1,461 days), though nothing has vested yet.
    assert abs(by_grant[rsu]["by_period"][0] - 1_920 * 89 / 1_461) < 0.01


def test_forfeiture_reverses_only_unvested_shares(co):
    store, c, iso, rsu = co
    value = next(v["fair_value"] for v in grant_values(load_company(store, c), 0.6, 0.04) if v["grant_id"] == iso)
    # Leaves on 30 June 2026 with 17,000 of 48,000 vested: the unvested 31,000 are cancelled and their expense reversed.
    service.cancel(store, iso, 31_000, "2026-06-30")
    to_date = lambda end: next(e for e in expense(load_company(store, c), "2025-01-01", end, "year")["expense"] if e["grant_id"] == iso)["to_date"]
    assert to_date("2027-12-31") == round(value * 17_000 / 48_000, 2)
    # The vested 17,000 then expire unexercised: vested awards keep their expense.
    service.cancel(store, iso, 0, "2026-09-28", expire=True)
    assert to_date("2027-12-31") == round(value * 17_000 / 48_000, 2)


def test_missing_409a_and_inputs(co):
    store, c, iso, rsu = co
    lena = service.add_stakeholder(store, c, "Lena Brandt", "advisor").id
    old = service.issue_grant(store, c, lena, service.listing(store, "share-classes", c)[0]["id"], 1_000, "nso", "2024-06-01", 0.10).id
    report = expense(load_company(store, c), "2025-01-01", "2025-12-31")
    assert any(old in p and "no 409A" in p for p in report["problems"])
    with pytest.raises(ValueError, match="volatility is a fraction"):
        expense(load_company(store, c), "2025-01-01", "2025-12-31", volatility=60)


def test_web_mcp_and_cli(capsys, tmp_path, co):
    store, c, iso, rsu = co
    store.close()
    client = TestClient(app)
    r = client.post(f"/api/companies/{c}/asc718", json={"start": "2025-01-01", "end": "2025-12-31", "period": "quarter"}).json()
    assert [p["end"] for p in r["periods"]] == ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"] and len(r["totals"]) == 4
    book = client.get(f"/api/companies/{c}/asc718.xlsx?start=2025-01-01&end=2025-12-31")
    assert book.status_code == 200 and zipfile.is_zipfile(io.BytesIO(book.content))
    assert client.post(f"/api/companies/{c}/asc718", json={"end": "2025-12-31"}).status_code == 400
    assert len(json.loads(m.captable_asc718(c, "2025-01-01", "2025-12-31", "year"))["totals"]) == 1
    path = tmp_path / "asc718.xlsx"
    cli.main(["asc718", c, "--from", "2025-01-01", "--to", "2025-12-31", "--file", str(path)])
    out = capsys.readouterr().out
    assert "2025-10-01 to 2025-12-31" in out and "Wrote" in out and zipfile.is_zipfile(path)
