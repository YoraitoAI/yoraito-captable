"""Anti-dilution series by series: the provision is a term of each preferred series, tested against that series' own
original issue price, and every holder of the series gets the adjustment. A holder's own terms (a side letter)
replace it for their shares. Birchway Labs' Series Seed Preferred was issued at $1.00 (Kestrel Seed Fund 1,500,000,
Harbor Angels 500,000); a $2M round at $8M pre-money with a 10% pool prices at about $0.6235."""

from pathlib import Path

import pytest

from yoraito_captable import importer, ocf, service
from yoraito_captable.records import load_company
from yoraito_captable.rounds import model_round
from yoraito_captable.storage import CapTableStore

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def birchway():
    store = CapTableStore(source="test")
    company = service.create_company(store, "Birchway Labs", "2025-03-03").id
    importer.preview(store, company, importer.read_xlsx((EXAMPLES / "Birchway Labs cap table.xlsx").read_bytes()), commit=True)
    people = {s["name"]: s["id"] for s in store.get_stakeholders(company)}
    classes = {c["name"]: c["id"] for c in store.get_share_classes(company)}
    yield store, company, people, classes
    store.close()


def run(store, company, pre_money=8_000_000):
    model = model_round(load_company(store, company), 2_000_000, pre_money, 10, "2026-11-30")
    return model, {h["name"]: h for h in model["holders"]}


def test_the_series_provision_protects_every_holder_of_the_series(birchway):
    store, company, people, classes = birchway
    service.update_share_class(store, classes["Series Seed Preferred"], anti_dilution="Broad-based weighted average")
    model, rows = run(store, company)
    kestrel, harbor = rows["Kestrel Seed Fund"], rows["Harbor Angels"]
    assert kestrel["anti_dilution_shares"] > 0 and harbor["anti_dilution_shares"] > 0
    # The same conversion price for the whole series, so the same extra per preferred share.
    assert abs(kestrel["anti_dilution_shares"] / 1_500_000 - harbor["anti_dilution_shares"] / 500_000) < 1e-5
    assert kestrel["protected"] and "the series' terms" in kestrel["protection"][0]
    [seed] = model["series_adjustments"]
    assert (seed["share_class"], seed["provision"], seed["original_issue_price"]) == ("Series Seed Preferred", "broad_weighted_average", 1.0)
    assert model["price_per_share"] < seed["conversion_price_after"] < 1.0
    assert seed["extra_shares"] == kestrel["anti_dilution_shares"] + harbor["anti_dilution_shares"]
    assert model["post_money_shares"] == sum(h["shares_after"] for h in model["holders"])
    # Common holders are not protected and dilute.
    assert "anti_dilution_shares" not in rows["Rhea Castillo"]


def test_issue_by_issue_only_the_series_in_a_down_round_is_adjusted(birchway):
    store, company, people, classes = birchway
    service.update_share_class(store, classes["Series Seed Preferred"], anti_dilution="broad_weighted_average")
    series_a = service.add_share_class(store, company, "Series A Preferred", "preferred", issue_price=2.0,
                                       anti_dilution="broad_weighted_average").id
    service.issue_shares(store, company, people["Kestrel Seed Fund"], series_a, 100_000, 2.0, "2026-06-01")
    # $20M pre-money: about $1.53 a share, below Series A's $2.00 and above the Seed's $1.00.
    model, rows = run(store, company, pre_money=20_000_000)
    assert 1.0 < model["price_per_share"] < 2.0
    [adjusted] = model["series_adjustments"]
    assert adjusted["share_class"] == "Series A Preferred" and adjusted["shares_outstanding"] == 100_000
    notes = " | ".join(rows["Kestrel Seed Fund"]["protection"])
    assert "Series Seed Preferred" in notes and "not a down round for this series" in notes
    assert "Series A Preferred" in notes and "more shares" in notes
    # Only the 100,000 Series A shares earn extra; averaging the two series (the old way) would have missed it.
    assert 0 < rows["Kestrel Seed Fund"]["anti_dilution_shares"] < 100_000
    assert "anti_dilution_shares" not in rows["Harbor Angels"]


def test_a_holders_own_terms_replace_the_series_provision_for_their_shares(birchway):
    store, company, people, classes = birchway
    service.update_share_class(store, classes["Series Seed Preferred"], anti_dilution="broad_weighted_average")
    _, broad = run(store, company)
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], anti_dilution="full_ratchet", note="side letter")
    model, rows = run(store, company)
    assert rows["Kestrel Seed Fund"]["anti_dilution_shares"] > broad["Kestrel Seed Fund"]["anti_dilution_shares"]
    assert "their terms" in rows["Kestrel Seed Fund"]["protection"][0]
    assert rows["Harbor Angels"]["anti_dilution_shares"] == broad["Harbor Angels"]["anti_dilution_shares"]
    assert model["series_adjustments"][0]["holder_terms"] == ["Kestrel Seed Fund"]


def test_without_a_provision_everyone_dilutes_equally(birchway):
    store, company, _, _ = birchway
    model, rows = run(store, company)
    assert model["series_adjustments"] == [] and not any(h["protection"] for h in model["holders"])
    assert (rows["Rhea Castillo"]["percentage_after"], rows["New investor"]["percentage_after"]) == (31.17, 20.0)


def test_the_provision_is_checked_and_carried(birchway, tmp_path):
    store, company, _, classes = birchway
    with pytest.raises(service.CapTableError, match="term of preferred stock"):
        service.update_share_class(store, classes["Common"], anti_dilution="full_ratchet")
    with pytest.raises(service.CapTableError, match="anti-dilution is one of"):
        service.update_share_class(store, classes["Series Seed Preferred"], anti_dilution="half ratchet")
    # The value this field used to document reads as broad-based.
    assert service.update_share_class(store, classes["Series Seed Preferred"], anti_dilution="weighted_average").anti_dilution == "broad_weighted_average"
    # OCF out and back in keeps it.
    package = ocf.read_package(ocf.export_zip(store, company))
    copy = service.create_company(store, "Birchway copy", "2025-03-03").id
    assert ocf.preview(store, copy, package, commit=True)["ok"]
    copied = {c["name"]: c["anti_dilution"] for c in store.get_share_classes(copy)}
    assert copied["Series Seed Preferred"] == "broad_weighted_average" and copied["Common"] == "none"
    # And the import workbook takes it as a column.
    assert ("Anti-dilution", "anti_dilution", "text", False) in dict(importer.SHEETS)["Share classes"]
