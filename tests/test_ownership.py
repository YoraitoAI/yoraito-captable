"""Tests for yoraito-captable ownership calculation."""

import sys
from pathlib import Path

sys.path.insert(0, "src")

from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant, GrantType, StakeholderType, ShareClassType
from yoraito_captable.ownership import calculate_ownership


def test_basic_ownership():
    stakeholders = [
        Stakeholder(id="s1", company_id="c1", name="Founder A", type=StakeholderType.FOUNDER),
        Stakeholder(id="s2", company_id="c1", name="Founder B", type=StakeholderType.FOUNDER),
    ]
    share_classes = [
        ShareClass(id="sc1", company_id="c1", name="Common", type=ShareClassType.COMMON),
    ]
    grants = [
        EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1", grant_type=GrantType.RSA, quantity=6000, grant_date="2026-01-01", vesting_start="2026-01-01", status="active"),
        EquityGrant(id="g2", company_id="c1", stakeholder_id="s2", share_class_id="sc1", grant_type=GrantType.RSA, quantity=4000, grant_date="2026-01-01", vesting_start="2026-01-01", status="active"),
    ]
    result = calculate_ownership("c1", stakeholders, share_classes, grants, {}, [], [], [], "2026-06-01", True)
    assert result["total_issued"] == 10000
    assert len(result["stakeholders"]) == 2
    assert result["stakeholders"][0]["name"] == "Founder A"
    assert result["stakeholders"][0]["percentage"] == 60.0
    assert result["stakeholders"][1]["percentage"] == 40.0


def test_no_grants():
    stakeholders = [Stakeholder(id="s1", company_id="c1", name="Founder", type=StakeholderType.FOUNDER)]
    result = calculate_ownership("c1", stakeholders, [], [], {}, [], [], [], "2026-06-01", True)
    assert result["total_issued"] == 0
    assert result["stakeholders"][0]["percentage"] == 0.0


def test_options_fully_diluted():
    stakeholders = [
        Stakeholder(id="s1", company_id="c1", name="Founder", type=StakeholderType.FOUNDER),
        Stakeholder(id="s2", company_id="c1", name="Employee", type=StakeholderType.EMPLOYEE),
    ]
    share_classes = [ShareClass(id="sc1", company_id="c1", name="Common", type=ShareClassType.COMMON)]
    grants = [
        EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1", grant_type=GrantType.RSA, quantity=9000, grant_date="2026-01-01", vesting_start="2026-01-01", status="active"),
        EquityGrant(id="g2", company_id="c1", stakeholder_id="s2", share_class_id="sc1", grant_type=GrantType.ISO, quantity=1000, grant_date="2026-01-01", vesting_start="2026-01-01", status="active"),
    ]
    # Fully diluted: options counted. Issued shares never include unexercised options.
    result_fd = calculate_ownership("c1", stakeholders, share_classes, grants, {}, [], [], [], "2026-06-01", True)
    assert (result_fd["total_issued"], result_fd["total_fully_diluted"], result_fd["total"]) == (9000, 10000, 10000)
    # Not fully diluted: percentages of issued shares; options not counted
    result_nd = calculate_ownership("c1", stakeholders, share_classes, grants, {}, [], [], [], "2026-06-01", False)
    assert (result_nd["total_issued"], result_nd["total"]) == (9000, 9000)
