"""Tests for yoraito-captable storage."""

import sys
from pathlib import Path

sys.path.insert(0, "src")

from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, StakeholderType, ShareClassType


def test_save_and_get_company(tmp_path):
    store = CapTableStore(str(tmp_path / "test.duckdb"))
    company = Company(id="c1", name="Acme Inc", jurisdiction="US")
    store.save_company(company)
    companies = store.get_companies()
    assert len(companies) == 1
    assert companies[0]["name"] == "Acme Inc"
    store.close()


def test_save_and_get_stakeholder(tmp_path):
    store = CapTableStore(str(tmp_path / "test.duckdb"))
    company = Company(id="c1", name="Acme Inc")
    store.save_company(company)
    sh = Stakeholder(id="s1", company_id="c1", name="Founder", type=StakeholderType.FOUNDER)
    store.save_stakeholder(sh)
    stakeholders = store.get_stakeholders("c1")
    assert len(stakeholders) == 1
    assert stakeholders[0]["name"] == "Founder"
    store.close()


def test_save_and_get_share_class(tmp_path):
    store = CapTableStore(str(tmp_path / "test.duckdb"))
    company = Company(id="c1", name="Acme Inc")
    store.save_company(company)
    sc = ShareClass(id="sc1", company_id="c1", name="Common", type=ShareClassType.COMMON, par_value=0.0001)
    store.save_share_class(sc)
    classes = store.get_share_classes("c1")
    assert len(classes) == 1
    assert classes[0]["name"] == "Common"
    store.close()


def test_query(tmp_path):
    store = CapTableStore(str(tmp_path / "test.duckdb"))
    company = Company(id="c1", name="Acme Inc")
    store.save_company(company)
    result = store.query("SELECT name FROM companies")
    assert result[0]["name"] == "Acme Inc"
    store.close()
