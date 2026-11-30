"""Holder terms: every holder dilutes equally unless their terms protect them (pro rata, anti-dilution, a fixed
percentage). Birchway Labs: a $2M round at $8M pre-money with a 10% pool prices at about $0.6235 a share, a down
round for the seed preferred bought at $1.00."""

from pathlib import Path

import pytest

from yoraito_captable import importer, service
from yoraito_captable.records import load_company
from yoraito_captable.rounds import model_round, waterfall
from yoraito_captable.storage import CapTableStore

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.fixture
def birchway():
    store = CapTableStore(source="test")
    company = service.create_company(store, "Birchway Labs", "2025-03-03").id
    importer.preview(store, company, importer.read_xlsx((EXAMPLES / "Birchway Labs cap table.xlsx").read_bytes()), commit=True)
    people = {s["name"]: s["id"] for s in store.get_stakeholders(company)}
    yield store, company, people
    store.close()


def run(store, company, **options):
    model = model_round(load_company(store, company), 2_000_000, 8_000_000, 10, "2026-11-30", **options)
    return model, {h["name"]: h for h in model["holders"]}


def test_without_terms_everyone_dilutes_equally(birchway):
    store, company, _ = birchway
    model, rows = run(store, company)
    assert model["terms_applied"] and not any(h["protection"] for h in model["holders"])
    assert (rows["Rhea Castillo"]["percentage_after"], rows["New investor"]["percentage_after"]) == (31.17, 20.0)
    assert model["new_investor_shares"] == model["new_money_shares"]
    assert rows["New investor"]["invests"] == 2_000_000


def test_pro_rata_buys_its_share_of_the_round_out_of_the_new_investors(birchway):
    store, company, people = birchway
    _, equal = run(store, company)
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], pro_rata=True, note="Seed SPA s.4")
    model, rows = run(store, company)
    kestrel = rows["Kestrel Seed Fund"]
    assert kestrel["pro_rata_shares"] > 0 and kestrel["protected"]
    assert kestrel["percentage_after"] > equal["Kestrel Seed Fund"]["percentage_after"]
    # Carved out of the round: the post-money shares do not change; the new investor gets those shares fewer.
    assert model["post_money_shares"] == sum(h["shares_after"] for h in model["holders"])
    assert rows["New investor"]["shares_after"] == model["new_money_shares"] - kestrel["pro_rata_shares"]
    assert round(rows["New investor"]["invests"] + kestrel["invests"], 2) == 2_000_000
    assert kestrel["protection"][0].startswith("Pro rata: buys")
    # Everyone without terms dilutes as before.
    assert rows["Rhea Castillo"]["shares_after"] == equal["Rhea Castillo"]["shares_after"]


def test_anti_dilution_in_a_down_round(birchway):
    store, company, people = birchway
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], anti_dilution="full_ratchet")
    model, rows = run(store, company)
    price = model["price_per_share"]
    ratchet = rows["Kestrel Seed Fund"]["anti_dilution_shares"]
    assert abs(ratchet - (1_500_000 / price - 1_500_000)) < 2   # repriced to the round price
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], anti_dilution="broad_weighted_average")
    _, rows = run(store, company)
    broad = rows["Kestrel Seed Fund"]["anti_dilution_shares"]
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], anti_dilution="narrow weighted average")
    _, rows = run(store, company)
    narrow = rows["Kestrel Seed Fund"]["anti_dilution_shares"]
    # Full ratchet protects most; narrow-based (only the preferred counted) more than broad-based.
    assert 0 < broad < narrow < ratchet
    # Shares issued on top of the round dilute everyone else, the new investor included.
    assert rows["New investor"]["percentage_after"] < 20.0
    # An up round for them leaves them alone.
    up = model_round(load_company(store, company), 2_000_000, 30_000_000, 10, "2026-11-30")
    kestrel = next(h for h in up["holders"] if h["name"] == "Kestrel Seed Fund")
    assert "anti_dilution_shares" not in kestrel and "not a down round" in kestrel["protection"][0]


def test_a_fixed_percentage_is_topped_up_until_the_raise_limit(birchway):
    store, company, people = birchway
    service.set_holder_terms(store, company, people["Juniper Capital"], fixed_percentage=5, fixed_until_raised=5_000_000)
    model, rows = run(store, company)
    juniper = rows["Juniper Capital"]
    assert juniper["top_up_shares"] > 0 and abs(juniper["percentage_after"] - 5.0) <= 0.01
    assert model["post_money_shares"] == sum(h["shares_after"] for h in model["holders"])
    # $2,350,850 raised so far plus this $2M is over a $4M limit: the protection has ended.
    service.set_holder_terms(store, company, people["Juniper Capital"], fixed_until_raised=4_000_000)
    _, rows = run(store, company)
    assert "top_up_shares" not in rows["Juniper Capital"] and "ended" in rows["Juniper Capital"]["protection"][0]


def test_terms_can_be_left_out_and_the_waterfall_follows_the_round(birchway):
    store, company, people = birchway
    service.set_holder_terms(store, company, people["Kestrel Seed Fund"], pro_rata=True, anti_dilution="full_ratchet")
    plain, _ = run(store, company, apply_terms=False)
    assert not plain["terms_applied"] and plain["new_investor_shares"] == plain["new_money_shares"]
    model, _ = run(store, company)
    result = waterfall(load_company(store, company), 50_000_000, "2026-11-30", model)
    paid = sum(d["proceeds"] for d in result["distribution"])
    assert abs(paid - 50_000_000) < 1
    names = {d["name"] for d in result["distribution"]}
    assert "Kestrel Seed Fund (pro rata)" in names and "Kestrel Seed Fund (protection)" in names


def test_terms_are_checked_and_go_with_the_stakeholder(birchway):
    store, company, people = birchway
    with pytest.raises(service.CapTableError, match="anti-dilution is one of"):
        service.set_holder_terms(store, company, people["Rhea Castillo"], anti_dilution="half ratchet")
    with pytest.raises(service.CapTableError, match="fixed percentage"):
        service.set_holder_terms(store, company, people["Rhea Castillo"], fixed_percentage=100)
    terms = service.set_holder_terms(store, company, people["Castillo Family Trust"], lock_up_until="2027-06-30")
    assert terms.lock_up_until == "2027-06-30" and not terms.protected
    service.delete_record(store, "stakeholders", people["Castillo Family Trust"], company)
    assert all(row["stakeholder_id"] != people["Castillo Family Trust"] for row in store.get_holder_terms(company))
