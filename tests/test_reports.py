"""Reports: the securities ledger, the vesting schedule and stakeholders, on an as-of date."""

import io
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, service
from yoraito_captable.importer import read_xlsx
from yoraito_captable.records import load_company
from yoraito_captable.reports import ledger_xlsx, vesting_rows
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    common = service.add_share_class(store, c, "Common").id
    options = service.add_share_class(store, c, "Options", "option").id
    founder = service.add_stakeholder(store, c, "Founder", "founder", "f@fernhill.example").id
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
    fund = service.add_stakeholder(store, c, "Kestrel Fund", "investor").id
    stock = service.issue_shares(store, c, founder, common, 8_000_000, 0.0001, "2025-01-01", "CS-1").id
    grant = service.issue_grant(store, c, ana, options, 48_000, "iso", "2025-01-01", 0.10).id
    service.exercise(store, grant, 12_000, "2026-01-15")
    service.cancel(store, grant, 30_000, "2026-06-30")
    service.transfer(store, stock, fund, 1_000_000, "2026-02-01")
    service.add_note(store, c, fund, 100_000, 0.08, "2025-01-01")
    service.add_valuation(store, c, 0.10, "2024-12-15")
    yield store, c, grant
    store.close()


def test_ledger_has_every_security_and_what_is_outstanding(co):
    store, c, grant = co
    book = read_xlsx(ledger_xlsx(load_company(store, c), "Fernhill Labs", date(2026, 12, 31)))
    assert list(book) == ["Stock", "Grants", "SAFEs and notes", "Transactions", "409A valuations"]
    stock = book["Stock"][1]
    assert (stock[1], stock[3], stock[10]) == ("Founder", 8_000_000, 7_000_000)          # 1,000,000 transferred
    g = dict(zip(book["Grants"][0], book["Grants"][1]))
    # 48,000 granted; vesting stopped at the 30,000 cancelled on 2026-06-30 (18,000 kept), 12,000 exercised: 6,000 left.
    assert (g["Vested"], g["Exercised"], g["Cancelled or expired"], g["Outstanding"]) == (18_000, 12_000, 30_000, 6_000)
    note = dict(zip(book["SAFEs and notes"][0], book["SAFEs and notes"][1]))
    # 8% simple interest on $100,000 for 2025-01-01 to 2026-12-31 (729 days): $115,978.0822.
    assert note["Principal and interest on 2026-12-31"] == 115_978.0822
    assert [row[2] for row in book["Transactions"][1:]] == ["exercise", "transfer", "cancel"]


def test_vesting_schedule_stops_at_a_cancellation(co):
    store, c, grant = co
    rows = vesting_rows(load_company(store, c), date(2026, 3, 1))
    # 12,000 at the cliff on 2026-01-01, then 1,000 a month; the cancellation on 2026-06-30 stops it after 1 June.
    assert rows[0] == {"holder": "Ana Ruiz", "grant": grant, "type": "ISO", "date": "2026-01-01", "shares": 12_000, "cumulative": 12_000,
                       "of": 48_000, "status": "vested"}
    assert rows[-1]["date"] == "2026-06-01" and rows[-1]["cumulative"] == 17_000
    assert [r["status"] for r in rows].count("vested") == 3                              # Jan, Feb, Mar on 1 March


def test_web_and_cli(capsys, tmp_path, co):
    store, c, _ = co
    store.close()
    client = TestClient(app)
    assert [r["name"] for r in client.get("/api/reports").json()] == ["captable", "ledger", "vesting", "stakeholders"]
    for name in ("captable", "ledger", "vesting", "stakeholders"):
        response = client.get(f"/api/companies/{c}/reports/{name}.xlsx?as_of_date=2026-12-31")
        assert response.status_code == 200 and zipfile.is_zipfile(io.BytesIO(response.content)), name
    people = read_xlsx(client.get(f"/api/companies/{c}/reports/stakeholders.xlsx?as_of_date=2026-12-31").content)["Stakeholders"]
    assert people[1][:3] == ["Founder", "founder", "f@fernhill.example"]
    assert client.get(f"/api/companies/{c}/reports/nope.xlsx").status_code == 404
    path = tmp_path / "ledger.xlsx"
    cli.main(["report", c, "ledger", str(path), "--date", "2026-12-31"])
    assert "Wrote" in capsys.readouterr().out and zipfile.is_zipfile(path)
