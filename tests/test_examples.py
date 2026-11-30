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
    assert (cap["total_issued"], cap["total_fully_diluted"]) == (10_500_000, 10_855_552)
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


def test_the_stakeholder_list_shows_vesting_and_the_cliff(store):
    from datetime import date

    from yoraito_captable.views import vesting_summary

    company = birchway(store)
    records = load_company(store, company)
    summary = vesting_summary(records, date(2026, 11, 30))
    names = {s.id: s.name for s in records.stakeholders}
    by_name = {names[sid]: v for sid, v in summary.items()}
    # Only holders with active grants have vesting; stock issued outright (the founders' common) has none.
    assert by_name and all(v["schedules"] for v in by_name.values())
    for v in by_name.values():
        assert v["vested"] + v["unvested"] > 0
        if v["unvested"]:
            assert v["next_vest_date"] > "2026-11-30" and v["fully_vested_date"] >= v["next_vest_date"]
        assert v["cliff_date"] == "" or v["cliff_date"] > "2026-11-30"
def test_a_valuation_change_is_split_into_company_value_and_shares(store):
    from yoraito_captable import service
    from yoraito_captable.views import valuation_history

    company = birchway(store)
    # A later 409A: FMV per share falls from $0.45 to $0.40. The company's value went up 5%; the shares went up 18%.
    first = service.add_valuation(store, company, 0.45, "2026-01-15", "Carver", "OPM backsolve", 10_000_000, 4_500_000)
    second = service.add_valuation(store, company, 0.40, "2026-09-15", "Carver", "OPM backsolve", 11_800_000, 4_725_000)
    history = {h["id"]: h for h in valuation_history(load_company(store, company))}
    assert history[first.id]["equity_value_per_share"] == 0.45 and history[first.id]["shares_recorded"]
    change = history[second.id]["change"]
    assert (change["fmv_percent"], change["equity_value_percent"], change["shares_percent"]) == (-11.1, 5.0, 18.0)
    assert change["explanation"] == "FMV per share down 11.1%: company value up 5%, shares up 18%"
    # Shares not recorded come from the cap table on the valuation's date, and say so.
    third = service.add_valuation(store, company, 0.50, "2026-11-01")
    row = {h["id"]: h for h in valuation_history(load_company(store, company))}[third.id]
    assert not row["shares_recorded"] and row["shares_valued"] > 0 and row["equity_value"] is None
    assert row["change"]["explanation"].startswith("FMV per share up 25%: company value not recorded, shares ")
    # The new fields can be corrected, and refuse a negative number.
    assert service.update_valuation(store, third.id, shares_valued=12_000_000, equity_value=6_000_000).equity_value == 6_000_000
    with pytest.raises(service.CapTableError):
        service.add_valuation(store, company, 0.5, "2026-11-02", shares_valued=-1)
