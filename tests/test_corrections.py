"""Correcting mistakes: edit with the same checks as an add, delete only what nothing refers to, log both."""

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, drafts, service
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Larkspur Analytics", "2025-01-01").id
    common = service.add_share_class(store, c, "Common", authorized_shares=10_000_000).id
    options = service.add_share_class(store, c, "Options", "option").id
    rhea = service.add_stakeholder(store, c, "Rhea Castillo", "founder").id
    mira = service.add_stakeholder(store, c, "Mira Patle", "employee").id          # a typo to fix
    stock = service.issue_shares(store, c, rhea, common, 5_000_000, 0.0001, "2025-02-01").id
    plan = service.add_plan(store, c, "2025 Stock Plan", 1_000_000, common).id
    grant = service.issue_grant(store, c, mira, options, 40_000, "iso", "2025-07-01", 0.12, plan_id=plan).id
    value = service.add_valuation(store, c, 0.21, "2025-06-01").id                  # meant to be 0.12
    yield store, dict(c=c, common=common, options=options, rhea=rhea, mira=mira, stock=stock, plan=plan, grant=grant, value=value)
    store.close()


def test_edits_use_the_same_checks(co):
    store, r = co
    fixed = service.update_stakeholder(store, r["mira"], name="Mira Patel", email="mira@larkspur.example")
    assert (fixed.name, fixed.email, fixed.type.value) == ("Mira Patel", "mira@larkspur.example", "employee")
    with pytest.raises(service.CapTableError, match="already exists"):
        service.update_stakeholder(store, r["mira"], name=" rhea  castillo ")
    assert service.update_valuation(store, r["value"], fmv_per_share=0.12).fmv_per_share == 0.12
    # Topping up the pool is an edit of the plan; it cannot drop below the 40,000 granted.
    assert service.update_plan(store, r["plan"], authorized_shares=1_500_000).authorized_shares == 1_500_000
    with pytest.raises(service.CapTableError, match="40,000 shares of 2025 Stock Plan are granted"):
        service.update_plan(store, r["plan"], authorized_shares=39_999)
    with pytest.raises(service.CapTableError, match="5,000,000 shares of Common are issued"):
        service.update_share_class(store, r["common"], authorized_shares=4_000_000)
    log = [(c["action"], c["entity"]) for c in store.get_changes(r["c"])][:3]
    assert log == [("saved", "plan"), ("saved", "valuation"), ("saved", "stakeholder")]


def test_deletes_only_what_nothing_refers_to(co):
    store, r = co
    for what, record_id, reason in (("stakeholders", r["mira"], "Mira Patle has grants"), ("share-classes", r["common"], "used by stock, plans"),
                                    ("plans", r["plan"], "grants drawn from it")):
        with pytest.raises(service.CapTableError, match=reason):
            service.delete_record(store, what, record_id)
    service.exercise(store, r["grant"], 10_000, "2026-08-01")
    with pytest.raises(service.CapTableError, match="record a cancellation or repurchase instead"):
        service.delete_record(store, "grants", r["grant"])
    # A stock issuance with nothing recorded against it was entered by mistake: it can go, and the log keeps it.
    service.delete_record(store, "issuances", r["stock"])
    assert store.get_issuances(r["c"]) == []
    last = store.get_changes(r["c"])[0]
    assert (last["action"], last["entity"], last["entity_id"]) == ("deleted", "issuance", r["stock"])
    service.delete_record(store, "valuations", r["value"])
    with pytest.raises(service.CapTableError, match="no valuation"):
        service.get_record(store, "valuations", r["value"])


def test_drafts_can_be_thrown_away_until_issued(co):
    store, r = co
    draft = drafts.create_draft(store, r["c"], "Scratch")
    drafts.delete_draft(store, draft.id)
    with pytest.raises(service.CapTableError, match="no draft"):
        drafts.get_draft(store, draft.id)


def test_web_and_cli(capsys, co):
    store, r = co
    other = service.create_company(store, "Other Co").id
    store.close()
    client = TestClient(app)
    saved = client.post(f"/api/companies/{r['c']}/records/stakeholders/{r['mira']}", json={"name": "Mira Patel", "type": "employee"})
    assert saved.status_code == 200 and saved.json()["name"] == "Mira Patel"
    assert client.post(f"/api/companies/{r['c']}/records/stakeholders/{r['mira']}", json={"nmae": "x"}).status_code == 400
    elsewhere = client.post(f"/api/companies/{other}/records/stakeholders/{r['mira']}", json={"name": "X"})
    assert elsewhere.status_code == 400 and "in company" in elsewhere.json()["detail"]
    refused = client.delete(f"/api/companies/{r['c']}/records/plans/{r['plan']}")
    assert refused.status_code == 400 and "grants drawn from it" in refused.json()["detail"]
    assert client.delete(f"/api/companies/{other}/records/valuations/{r['value']}").status_code == 400
    assert client.delete(f"/api/companies/{r['c']}/records/valuations/{r['value']}").json() == {"deleted": r["value"], "what": "valuations"}
    cli.main(["edit", "plans", r["plan"], "--set", "authorized_shares=1200000", "--set", "name=2025 Equity Plan"])
    assert "Saved plan" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["edit", "plans", r["plan"], "--set", "colour=blue"])
    assert "not a field of plans" in capsys.readouterr().err
    cli.main(["delete", "issuances", r["stock"]])
    assert "Deleted issuance" in capsys.readouterr().out
