"""Compliance trackers: ISO $100,000 limit, Rule 701, Form 3921. Every number is worked out in the comments."""

import io
import json
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, compliance, service
from yoraito_captable import mcp_server as m
from yoraito_captable.records import load_company
from yoraito_captable.storage import CapTableStore
from yoraito_captable.views import dashboard
from yoraito_captable.web.app import app


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2024-06-01").id
    common = service.add_share_class(store, c, "Common").id
    options = service.add_share_class(store, c, "Options", "option").id
    founder = service.add_stakeholder(store, c, "Founder", "founder").id
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
    lena = service.add_stakeholder(store, c, "Lena Brandt", "advisor").id
    service.issue_shares(store, c, founder, common, 8_000_000, 0.0001, "2024-06-01")
    service.add_valuation(store, c, 0.40, "2025-01-01")
    service.add_valuation(store, c, 0.90, "2026-02-01")
    big = service.issue_grant(store, c, ana, options, 1_000_000, "iso", "2025-01-01", 0.40).id
    service.issue_grant(store, c, ana, options, 10_000, "iso", "2026-06-01", 0.90, "immediate")
    service.issue_grant(store, c, lena, options, 3_000_000, "nso", "2025-06-01", 0.40)
    service.exercise(store, big, 100_000, "2026-03-01")
    yield store, c, ana, big
    store.close()


def test_iso_limit_by_person_and_year(co):
    store, c, ana, big = co
    rows = {(r["name"], r["year"]): r for r in compliance.iso_limit(load_company(store, c))}
    y2026 = rows[("Ana Ruiz", 2026)]
    # 2026: the cliff (250,000 on 1 Jan) and 11 monthly tranches to 1 Dec bring the big grant to 479,166 shares, at the
    # $0.40 FMV of its grant: $191,666.40. The first 250,000 ($100,000) are ISOs; 229,166 ($91,666.40) are over.
    # The 10,000 granted on 1 June (vested at once, FMV $0.90) come after the limit is used up: all over.
    big_row = next(g for g in y2026["grants"] if g["grant_id"] == big)
    assert (big_row["shares"], big_row["value"], big_row["excess_shares"], big_row["excess_value"]) == (479_166, 191_666.4, 229_166, 91_666.4)
    assert y2026["excess_shares"] == 239_166 and y2026["value"] == 200_666.4 and y2026["over"]
    # 2027: 729,166 - 479,166 = 250,000 shares x $0.40 = $100,000 exactly, which is within the limit.
    assert rows[("Ana Ruiz", 2027)]["value"] == 100_000 and not rows[("Ana Ruiz", 2027)]["over"]
    assert ("Ana Ruiz", 2025) not in rows                              # nothing exercisable before the cliff


def test_cancelled_shares_never_become_exercisable(co):
    store, c, ana, big = co
    service.cancel(store, big, 0, "2026-06-30")
    rows = {(r["name"], r["year"]): r for r in compliance.iso_limit(load_company(store, c))}
    # 2026 now stops at the 1 June tranche: floor(1,000,000 x 17 / 48) = 354,166 shares.
    assert next(g for g in rows[("Ana Ruiz", 2026)]["grants"] if g["grant_id"] == big)["shares"] == 354_166
    assert ("Ana Ruiz", 2027) not in rows


def test_rule_701_window_and_limits(co):
    store, c, *_ = co
    r = compliance.rule_701(load_company(store, c), date(2026, 12, 31))
    # 1 Jan 2025 to 1 Jun 2025: 1,000,000 x $0.40 + 3,000,000 x $0.40 = $1,600,000 for 4,000,000 shares. Over $1M, and
    # over 15% of the 8,100,000 common outstanding (1,215,000), so total assets decide.
    assert r["largest_12_months"] == {"amount": 1_600_000.0, "shares": 4_000_000, "start": "2025-01-01", "end": "2025-06-01", "grants": 2}
    assert (r["common_outstanding"], r["fifteen_percent_shares"], r["status"], r["disclosure_required"]) == (8_100_000, 1_215_000, "check", False)


def test_form_3921_rows_and_export(co):
    store, c, *_ = co
    rows = compliance.form_3921(load_company(store, c), 2026)
    # Exercised 1 Mar 2026 at $0.40; the 409A on that date is the $0.90 one of 1 Feb 2026; spread 100,000 x $0.50.
    assert rows == [{"employee": "Ana Ruiz", "email": "", "grant_id": rows[0]["grant_id"], "box1_grant_date": "2025-01-01",
                     "box2_exercise_date": "2026-03-01", "box3_exercise_price": 0.4, "box4_fmv_on_exercise": 0.9,
                     "box5_shares": 100_000, "spread": 50_000.0, "missing_fmv": False}]
    assert compliance.form_3921(load_company(store, c), 2025) == []
    with zipfile.ZipFile(io.BytesIO(compliance.form_3921_xlsx(load_company(store, c), "Fernhill Labs", 2026))) as book:
        sheet = book.read("xl/worksheets/sheet1.xml").decode()
    assert "<t>Ana Ruiz</t>" in sheet and "<t>2026-03-01</t>" in sheet


def test_dashboard_web_mcp_and_cli(capsys, co):
    store, c, *_ = co
    board = dashboard(load_company(store, c), c, date(2027, 1, 15))
    codes = {t["code"]: t for t in board["tasks"]}
    assert codes["form-3921"]["count"] == 1 and codes["form-3921"]["level"] == "required"
    assert codes["rule-701"]["level"] == "attention" and "iso-limit" in codes
    store.close()
    report = TestClient(app).get(f"/api/companies/{c}/compliance?as_of_date=2027-01-15").json()
    assert report["form_3921"]["year"] == 2026 and len(report["form_3921"]["rows"]) == 1 and report["iso_over"]
    assert TestClient(app).get(f"/api/companies/{c}/form3921/2026.xlsx").content[:2] == b"PK"
    assert json.loads(m.captable_compliance(c, "2027-01-15"))["rule_701"]["status"] == "check"
    cli.main(["compliance", c, "--date", "2027-01-15"])
    out = capsys.readouterr().out
    assert "ISO $100,000 limit: Ana Ruiz 2026: $200,666.40 first exercisable; 239,166 shares ($100,666.40) are NSOs" in out
    assert "Form 3921 2026: 1 ISO exercise(s)" in out
