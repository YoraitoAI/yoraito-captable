"""Equity statements, and the approval and acceptance record of a grant (with its documents)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, ocf, service
from yoraito_captable.records import load_company
from yoraito_captable.statements import record_approval, statement_data, statement_html
from yoraito_captable.storage import CapTableStore
from yoraito_captable.views import dashboard
from yoraito_captable.web.app import app


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    common = service.add_share_class(store, c, "Common").id
    options = service.add_share_class(store, c, "Options", "option").id
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee", "ana@fernhill.example").id
    founder = service.add_stakeholder(store, c, "Founder", "founder").id
    service.issue_shares(store, c, founder, common, 8_000_000, 0.0001, "2025-01-01", "CS-1")
    service.add_valuation(store, c, 0.40, "2025-01-01")
    grant = service.issue_grant(store, c, ana, options, 48_000, "iso", "2025-01-01", 0.10).id
    yield store, c, ana, grant
    store.close()


def test_statement_numbers(co):
    store, c, ana, grant = co
    company = service.get_company(store, c)
    d = statement_data(load_company(store, c), company, ana, date(2026, 3, 15))
    g = d["grants"][0]
    # 14 whole months of 48 by 15 March 2026: 14,000 vested. At $0.10 that costs $1,400 to exercise; the 409A is
    # $0.40, so the spread is 14,000 x $0.30 = $4,200. Then 1,000 a month: 12 dates from 1 April 2026 to 1 March 2027.
    assert (g["vested"], g["cost_to_exercise"], g["value_at_fmv"]) == (14_000, 1_400.0, 4_200.0)
    assert [u["date"] for u in d["upcoming"]][:2] == ["2026-04-01", "2026-05-01"] and len(d["upcoming"]) == 12
    html = statement_html(load_company(store, c), company, ana, date(2026, 3, 15))
    assert "<h1>Ana Ruiz</h1>" in html and "$1,400.00" in html and "$4,200.00" in html and "Vesting in the next 12 months" in html
    assert "—" not in html and "–" not in html
    with pytest.raises(service.CapTableError):
        statement_data(load_company(store, c), company, "nobody", date(2026, 3, 15))


def test_approval_and_acceptance_with_documents(co):
    store, c, ana, grant = co
    assert "acceptance" in {t["code"] for t in dashboard(load_company(store, c), c, date(2026, 1, 1))["tasks"]}
    with pytest.raises(service.CapTableError, match="before the grant date"):
        record_approval(store, grant, accepted_date="2024-12-31")
    g = record_approval(store, grant, "2024-12-20", "2025-01-10", ("Board consent.pdf", b"%PDF consent"), ("signed.pdf", b"%PDF signed"))
    assert (g.board_approval_date, g.accepted_date) == ("2024-12-20", "2025-01-10")
    assert g.board_consent_document.endswith("board-consent-Board_consent.pdf") and g.agreement_document.endswith("agreement-signed.pdf")
    kept = record_approval(store, grant)                                   # empty fields keep what is recorded
    assert kept.accepted_date == "2025-01-10" and kept.agreement_document == g.agreement_document
    assert "acceptance" not in {t["code"] for t in dashboard(load_company(store, c), c, date(2026, 1, 1))["tasks"]}
    # Accepted dates travel through OCF.
    copy = service.create_company(store, "Copy").id
    assert ocf.preview(store, copy, ocf.read_package(ocf.export_zip(store, c)), commit=True)["imported"]
    assert [row["accepted_date"] for row in store.get_grants(copy)] == ["2025-01-10"]


def test_web_and_cli(capsys, tmp_path, co):
    store, c, ana, grant = co
    store.close()
    client = TestClient(app)
    page = client.get(f"/api/companies/{c}/stakeholders/{ana}/statement.html?as_of_date=2026-03-15")
    assert page.status_code == 200 and "Ana Ruiz" in page.text
    saved = client.post(f"/api/companies/{c}/grants/{grant}/approval", data={"accepted_date": "2025-01-12"},
                        files={"agreement": ("signed.pdf", b"%PDF-1.4 signed", "application/pdf")}).json()
    assert saved["accepted_date"] == "2025-01-12"
    doc = client.get(f"/api/companies/{c}/documents/{saved['agreement_document']}")
    assert doc.status_code == 200 and doc.content == b"%PDF-1.4 signed"
    assert client.get(f"/api/companies/{c}/documents/..%2F..%2Fdata.duckdb").status_code == 404
    other = client.post("/api/companies", data={"name": "Other"}).json()
    assert client.post(f"/api/companies/{other['id']}/grants/{grant}/approval", data={"accepted_date": "2025-01-12"}).status_code == 404
    consent = tmp_path / "consent.pdf"
    consent.write_bytes(b"%PDF consent")
    cli.main(["approve", grant, "--board-date", "2024-12-20", "--consent", str(consent)])
    assert "board approval 2024-12-20, accepted 2025-01-12, consent kept, agreement kept" in capsys.readouterr().out
    out = tmp_path / "ana.html"
    cli.main(["statement", c, ana, str(out), "--date", "2026-03-15"])
    assert "$1,400.00" in out.read_text(encoding="utf-8")
