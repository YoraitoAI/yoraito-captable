"""The sample files in examples/ do what examples/README.md says, so they keep working as the app changes."""

from pathlib import Path

import pytest

from yoraito_captable import drafts, importer, ocf, service
from yoraito_captable.agreements import propose
from yoraito_captable.records import load_company, ownership_of
from yoraito_captable.storage import CapTableStore

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def store():
    s = CapTableStore(source="test")
    yield s
    s.close()


def birchway(store) -> str:
    company = service.create_company(store, "Birchway Labs", "2025-03-03").id
    data = importer.read_xlsx((EXAMPLES / "Birchway Labs cap table.xlsx").read_bytes())
    assert importer.preview(store, company, data, commit=True)["ok"]
    return company


def test_the_workbook_with_two_mistakes_is_refused_by_sheet_and_row(store):
    company = service.create_company(store, "Birchway Labs", "2025-03-03").id
    data = importer.read_xlsx((EXAMPLES / "Birchway Labs cap table (with two mistakes).xlsx").read_bytes())
    result = importer.preview(store, company, data)
    problems = {(sheet["sheet"], p["row"]): " ".join(p["errors"]) for sheet in result["sheets"] for p in sheet["problems"]}
    assert not result["ok"] and set(problems) == {("Stock", 3), ("Grants", 2)}
    assert "whole number" in problems[("Stock", 3)] and "Mira Patell" in problems[("Grants", 2)]
    assert store.get_stakeholders(company) == []                       # nothing saved


def test_the_workbook_imports_the_whole_company(store):
    company = birchway(store)
    cap = ownership_of(load_company(store, company), company, "2026-11-23")
    # The SAFEs and the note are not shares until they convert: 235,552 more if they did.
    assert (cap["total_issued"], cap["total_fully_diluted"]) == (10_500_000, 10_620_000)
    assert cap["total_with_convertibles"] == 10_855_552
    assert len(store.get_stakeholders(company)) == 9


def test_the_csv_and_the_offer_letter_make_a_draft_that_stops_on_the_409a(store):
    company = birchway(store)
    service.add_valuation(store, company, 0.45, "2026-11-01", "Carver Valuation Partners")
    service.add_stakeholder(store, company, "Ana Ruiz", "employee")
    offer = propose(store, company, "Offer letter - Ana Ruiz.docx", (EXAMPLES / "Offer letter - Ana Ruiz.docx").read_bytes())
    assert offer["missing"] == [] and offer["notes"] == []
    assert {k: offer["row"][k] for k in ("stakeholder", "share_class", "grant_type", "quantity", "exercise_price", "grant_date")} == {
        "stakeholder": "Ana Ruiz", "share_class": "Options", "grant_type": "iso", "quantity": 30_000, "exercise_price": 0.45,
        "grant_date": "2026-11-20"}
    draft = drafts.create_draft(store, company, "November grants", store.get_plans(company)[0]["id"])
    rows = drafts.parse_csv((EXAMPLES / "November grants.csv").read_text(encoding="utf-8")) + [offer["row"]]
    drafts.save_rows(store, draft.id, rows)
    check = drafts.check_draft(store, draft.id)
    errors = [e for row in check["rows"] for e in row["errors"]]
    assert not check["ok"] and len(errors) == 1 and "below the 409A" in errors[0] and "Mira Patel" in errors[0]


def test_the_ocf_package_previews_clean_in_a_new_company(store):
    company = service.create_company(store, "Northwind Robotics", "2023-09-12").id
    result = ocf.preview(store, company, ocf.read_package((EXAMPLES / "Northwind Robotics (OCF 1.2.0).zip").read_bytes()))
    assert result["ok"] and result["problems"] == []


def test_the_signed_documents_are_pdfs():
    for name in ("Board consent - November 2026 grants.pdf", "Signed option agreement - Ana Ruiz.pdf"):
        assert (EXAMPLES / name).read_bytes().startswith(b"%PDF-")
