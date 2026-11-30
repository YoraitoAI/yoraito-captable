"""Importing a cap table from the workbook: preview saves nothing, errors are by sheet and row, import is whole."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, importer, service
from yoraito_captable.storage import CapTableStore
from yoraito_captable.views import _sheet, _xlsx
from yoraito_captable.web.app import app

JAN_1 = float((date(2025, 1, 1) - date(1899, 12, 30)).days)  # how Excel stores 2025-01-01


def workbook(**override) -> bytes:
    sheets = {
        "Share classes": [["Name*", "Type", "Authorized", "Issue price"], ["Common", "common", 10_000_000, ""],
                          ["Options", "option", "", ""], ["Series Seed Preferred", "preferred", 2_000_000, 1.25]],
        "Stakeholders": [["Name*", "Type"], ["Founder", "founder"], ["Ana Ruiz", "employee"], ["Kestrel Fund", "investor"]],
        "Equity plans": [["Name*", "Authorized*", "Class"], ["2025 Plan", 1_000_000, "Common"]],
        "Valuations": [["Date*", "FMV per share*"], ["2025-06-01", 0.40]],
        "Rounds": [["Name*", "Close date", "Price per share", "Class"], ["Seed", "2025-03-01", 1.25, "Series Seed Preferred"]],
        "Stock": [["Stakeholder*", "Class*", "Quantity*", "Price per share", "Issue date", "Certificate", "Round"],
                  ["Founder", "Common", 8_000_000, 0.0001, JAN_1, 1.0, ""],
                  ["Kestrel Fund", "Series Seed Preferred", 800_000, "", "", "PS-1", "Seed"]],
        "Grants": [["Stakeholder*", "Class*", "Type", "Quantity*", "Exercise price", "Grant date", "Plan"],
                   ["Ana Ruiz", "Options", "iso", "48,000", "$0.40", "2025-07-01", "2025 Plan"]],
        "SAFEs": [["Investor*", "Amount*", "Cap", "Discount"], ["Kestrel Fund", 100_000, 10_000_000, "20%"]],
    }
    sheets.update(override)
    return _xlsx([("Read me", _sheet([["ignored"]], [10]))] + [(name, _sheet(rows, [12] * len(rows[0]))) for name, rows in sheets.items()])


@pytest.fixture
def store():
    s = CapTableStore(source="test")
    yield s
    s.close()


def test_the_template_reads_back():
    sheets = importer.read_xlsx(importer.template_xlsx())
    assert list(sheets)[:3] == ["Read me", "Share classes", "Stakeholders"]
    assert sheets["Grants"][0][:4] == ["Stakeholder*", "Class*", "Type", "Quantity*"]


def test_preview_saves_nothing_then_import_saves_everything(store):
    company = service.create_company(store, "Fernhill Labs")
    book = importer.read_xlsx(workbook())
    preview = importer.preview(store, company.id, book)
    assert preview["ok"] and not preview["imported"] and preview["unknown_sheets"] == []
    assert {s["sheet"]: s["added"] for s in preview["sheets"]}["Stock"] == 2
    # 8,000,000 + 800,000 outstanding. Fully diluted adds 48,000 options. The post-money SAFE is not a share yet; it
    # would own 100,000 / 10,000,000 = 1% of 8,848,000 / 0.99 = 8,937,373.7: 89,373 shares.
    assert (preview["result"]["outstanding"], preview["result"]["fully_diluted"]) == (8_800_000, 8_848_000)
    assert preview["result"]["safes_and_notes_if_converted"] == 89_373
    assert store.get_stakeholders(company.id) == [] and store.get_issuances(company.id) == []

    done = importer.preview(store, company.id, book, commit=True)
    assert done["imported"]
    stock = {r["certificate"]: r for r in store.get_issuances(company.id)}
    assert stock["1"]["issue_date"] == "2025-01-01"                                 # Excel date and number read
    assert (stock["PS-1"]["price_per_share"], stock["PS-1"]["issue_date"]) == (1.25, "2025-03-01")   # from the round
    assert store.get_safes(company.id)[0]["discount"] == 0.2
    assert store.get_grants(company.id)[0]["plan_id"] == store.get_plans(company.id)[0]["id"]


def test_errors_are_by_sheet_and_row_and_nothing_is_saved(store):
    company = service.create_company(store, "Fernhill Labs")
    book = importer.read_xlsx(workbook(
        Grants=[["Stakeholder*", "Class*", "Quantity*"], ["Ana Ruiz", "Options", 100], ["Nobody", "Options", 100]],
        Stock=[["Stakeholder*", "Class*", "Quantity*"], ["Founder", "Common", 12.5]],
        Notes=[["Investor*", "Interest rate"], ["Kestrel Fund", "8%"]],
        Extra=[["Something"], ["else"]]))
    outcome = importer.preview(store, company.id, book, commit=True)
    problems = {s["sheet"]: s["problems"] for s in outcome["sheets"]}
    assert problems["Stock"] == [{"row": 2, "errors": ["Quantity 12.5 is not a whole number"]}]
    assert problems["Grants"][0]["row"] == 3 and "no stakeholder named 'Nobody'" in problems["Grants"][0]["errors"][0]
    assert problems["Notes"] == [{"row": 1, "errors": ["the column 'Principal' is missing"]}]
    assert outcome["unknown_sheets"] == ["Extra"] and not outcome["imported"] and outcome["errors"] == 3
    assert store.get_stakeholders(company.id) == []


def test_web_and_cli(capsys, tmp_path, store):
    company = service.create_company(store, "Fernhill Labs")
    store.close()
    client = TestClient(app)
    assert client.get("/api/import/template.xlsx").content[:2] == b"PK"
    files = {"file": ("cap.xlsx", workbook(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    preview = client.post(f"/api/companies/{company.id}/import", files=files).json()
    assert preview["ok"] and not preview["imported"]
    csv_text = "Name,Type\nLena Brandt,advisor\n"
    bad = client.post(f"/api/companies/{company.id}/import", files={"file": ("people.csv", csv_text, "text/csv")})
    assert bad.status_code == 400 and "choose which sheet" in bad.json()["detail"]
    one = client.post(f"/api/companies/{company.id}/import", files={"file": ("people.csv", csv_text, "text/csv")},
                      data={"sheet": "Stakeholders", "commit": "true"}).json()
    assert one["imported"] and one["sheets"][0]["added"] == 1

    path = tmp_path / "cap.xlsx"
    path.write_bytes(workbook(Stakeholders=[["Name*", "Type"], ["Founder", "founder"], ["Ana Ruiz", "employee"], ["Kestrel Fund", "investor"]]))
    cli.main(["import", company.id, str(path)])
    assert "Nothing saved yet" in capsys.readouterr().out
    cli.main(["import", company.id, str(path), "--commit"])
    assert "Imported." in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["import", company.id, str(path)])   # again: every name is now a duplicate
    assert "is already a stakeholder" in capsys.readouterr().out
