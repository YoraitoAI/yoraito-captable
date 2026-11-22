"""OCF 1.2.0 export and import: a package this code writes reads back to the same cap table, and (when
OCF_SCHEMA_DIR points at the OCF repo's schema folder) every file validates against the OCF schema."""

import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, ocf, service
from yoraito_captable.records import load_company, ownership_of
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app

FIELDS = ("issued", "options", "unvested_units", "as_converted", "preferred_conversion", "shares", "vested")


@pytest.fixture
def store():
    s = CapTableStore(source="test")
    yield s
    s.close()


def build(store) -> str:
    """A company with every kind of record and transaction."""
    co = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    common = service.add_share_class(store, co, "Common", authorized_shares=10_000_000).id
    series_a = service.add_share_class(store, co, "Series A Preferred", "preferred", issue_price=1.0, conversion_ratio=1.5).id
    options = service.add_share_class(store, co, "Options", "option").id
    founder = service.add_stakeholder(store, co, "Founder", "founder", "founder@fernhill.example").id
    fund = service.add_stakeholder(store, co, "Kestrel Fund", "investor").id
    angel = service.add_stakeholder(store, co, "Harbor Angel", "investor").id
    emp = service.add_stakeholder(store, co, "Ana Ruiz", "employee").id
    adv = service.add_stakeholder(store, co, "Lena Brandt", "advisor").id
    stock = service.issue_shares(store, co, founder, common, 6_000_000, 0.0001, "2025-01-01", "CS-1").id
    rsa = service.issue_grant(store, co, founder, common, 2_000_000, "rsa", "2025-01-01").id
    plan = service.add_plan(store, co, "2025 Plan", 1_000_000, common, "2024-12-20").id
    service.add_valuation(store, co, 0.10, "2025-01-15", "Carver Valuation", "OPM")
    iso = service.issue_grant(store, co, emp, options, 48_000, "iso", "2025-02-01", 0.10, vesting_start="2025-01-15", plan_id=plan,
                              board_approval_date="2025-01-28", expiration_date="2035-01-31").id
    nso = service.issue_grant(store, co, adv, options, 12_000, "nso", "2025-03-01", 0.10, "4y", plan_id=plan).id
    from yoraito_captable.statements import record_approval
    record_approval(store, iso, accepted_date="2025-02-10")
    record_approval(store, rsa, accepted_date="2025-01-05")
    pref = service.issue_shares(store, co, fund, series_a, 1_000_000, 1.0, "2025-06-01", "PS-1").id
    service.transfer(store, pref, angel, 250_000, "2025-09-01", 1.2)
    service.transfer(store, pref, founder, 100_000, "2025-10-01", 1.3, angel)
    service.repurchase(store, stock, 500_000, 0.0001, "2025-11-01")
    service.repurchase(store, rsa, 100_000, 0.0001, "2026-03-01")
    service.exercise(store, iso, 12_000, "2026-02-15")
    service.cancel(store, iso, 30_000, "2026-06-30", "left the company")
    service.cancel(store, nso, 0, "2026-09-01", expire=True)
    service.add_safe(store, co, angel, 100_000, 8_000_000, 0.2, "2025-04-01")
    service.add_note(store, co, fund, 50_000, 0.08, "2025-05-01", "2027-05-01", 6_000_000, 0.15)
    return co


def snapshot(store, company_id, on):
    cap = ownership_of(load_company(store, company_id), company_id, on)
    return ({row["name"]: tuple(row[f] for f in FIELDS) for row in cap["stakeholders"]},
            cap["total_issued"], cap["total_fully_diluted"], [(c["name"], c["fully_diluted"]) for c in cap["classes"] if c["kind"] == "stock"])


def test_a_package_reads_back_to_the_same_cap_table(store):
    original = build(store)
    package = ocf.read_package(ocf.export_zip(store, original))
    assert sorted(package) == ["Manifest.ocf.json", "Stakeholders.ocf.json", "StockClasses.ocf.json", "StockLegends.ocf.json",
                               "StockPlans.ocf.json", "Transactions.ocf.json", "Valuations.ocf.json", "VestingTerms.ocf.json"]
    copy = service.create_company(store, "Fernhill Labs (copy)").id
    preview = ocf.preview(store, copy, package)
    assert preview["ok"], preview["problems"]
    assert store.get_stakeholders(copy) == []                                     # a preview saves nothing
    done = ocf.preview(store, copy, package, commit=True)
    assert done["imported"] and done["issuer"] == "Fernhill Labs" and done["ocf_version"] == "1.2.0"
    for on in ("2025-06-15", "2025-12-31", "2026-07-01", "2029-01-01"):
        assert snapshot(store, copy, on) == snapshot(store, original, on), on


def test_securities_split_the_ocf_way(store):
    company_id = build(store)
    txs = ocf.export_ocf(load_company(store, company_id), service.get_company(store, company_id))["Transactions.ocf.json"]["items"]
    by_type = {}
    for t in txs:
        by_type.setdefault(t["object_type"], []).append(t)
    # The fund's 1,000,000 preferred: 250,000 to the angel leaves a 750,000 balance security.
    first = by_type["TX_STOCK_TRANSFER"][0]
    balance = next(t for t in txs if t.get("security_id") == first["balance_security_id"])
    result = next(t for t in txs if t.get("security_id") == first["resulting_security_ids"][0])
    assert (first["quantity"], balance["quantity"], result["quantity"]) == ("250000", "750000", "250000")
    assert result["share_price"] == {"amount": "1.2", "currency": "USD"}
    # The exercise issues 12,000 common shares as its resulting security.
    exercise = by_type["TX_EQUITY_COMPENSATION_EXERCISE"][0]
    assert next(t for t in txs if t.get("security_id") == exercise["resulting_security_ids"][0])["quantity"] == "12000"
    assert {t["reason_text"] for t in by_type["TX_EQUITY_COMPENSATION_CANCELLATION"]} == {"left the company", "Expired"}
    safe = next(t for t in by_type["TX_CONVERTIBLE_ISSUANCE"] if t["convertible_type"] == "SAFE")
    mechanism = safe["conversion_triggers"][0]["conversion_right"]["conversion_mechanism"]
    assert (mechanism["conversion_discount"], mechanism["conversion_valuation_cap"]["amount"], mechanism["conversion_timing"]) == ("0.2", "8000000", "POST_MONEY")
    iso = next(t for t in by_type["TX_EQUITY_COMPENSATION_ISSUANCE"] if t["compensation_type"] == "OPTION_ISO")
    # Vesting from 2025-01-15: 12,000 at the cliff on 2026-01-15, then 1,000 a month to 2029-01-15.
    assert iso["vestings"][0] == {"date": "2026-01-15", "amount": "12000"} and iso["vestings"][-1]["date"] == "2029-01-15"
    assert "yoraito:vesting_start=2025-01-15" in iso["comments"]


@pytest.mark.skipif(not os.environ.get("OCF_SCHEMA_DIR"), reason="set OCF_SCHEMA_DIR to the OCF repo's schema folder (v1.2.0)")
def test_every_file_validates_against_the_ocf_schema(store):
    from jsonschema import Draft7Validator
    from referencing import Registry, Resource

    root = Path(os.environ["OCF_SCHEMA_DIR"])
    registry = Registry()
    schemas = {}
    for path in root.rglob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
        schemas[path.name] = schema
    by_type = {"OCF_MANIFEST_FILE": "OCFManifestFile.schema.json", "OCF_STAKEHOLDERS_FILE": "StakeholdersFile.schema.json",
               "OCF_STOCK_CLASSES_FILE": "StockClassesFile.schema.json", "OCF_STOCK_PLANS_FILE": "StockPlansFile.schema.json",
               "OCF_STOCK_LEGEND_TEMPLATES_FILE": "StockLegendTemplatesFile.schema.json", "OCF_VESTING_TERMS_FILE": "VestingTermsFile.schema.json",
               "OCF_VALUATIONS_FILE": "ValuationsFile.schema.json", "OCF_TRANSACTIONS_FILE": "TransactionsFile.schema.json"}
    company_id = build(store)
    files = ocf.export_ocf(load_company(store, company_id), service.get_company(store, company_id))
    errors = []
    for name, data in files.items():
        validator = Draft7Validator(schemas[by_type[data["file_type"]]], registry=registry)
        errors += [f"{name}: {e.json_path}: {e.message[:200]}" for e in validator.iter_errors(data)]
    assert errors == []


def test_web_and_cli(capsys, tmp_path, store):
    original = build(store)
    copy = service.create_company(store, "Copy Co").id
    store.close()
    client = TestClient(app)
    response = client.get(f"/api/companies/{original}/ocf.zip")
    assert response.status_code == 200 and "Fernhill-Labs-ocf-" in response.headers["content-disposition"]
    preview = client.post(f"/api/companies/{copy}/ocf-import", files={"file": ("cap.zip", response.content, "application/zip")}).json()
    assert preview["ok"] and not preview["imported"] and preview["added"]["stakeholder"] == 5
    path = tmp_path / "cap.ocf.zip"
    cli.main(["ocf", "export", original, str(path)])
    assert "Wrote" in capsys.readouterr().out and zipfile.is_zipfile(path)
    cli.main(["ocf", "import", copy, str(path), "--commit"])
    assert "Imported." in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["ocf", "import", copy, str(path)])          # again: every name is now a duplicate
    assert "already a stakeholder" in capsys.readouterr().out
