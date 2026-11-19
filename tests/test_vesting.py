"""Tests for yoraito-captable vesting."""

import sys
from pathlib import Path
from datetime import date, timedelta

sys.path.insert(0, "src")

from yoraito_captable.models import EquityGrant, VestingSchedule, VestingType, GrantType
from yoraito_captable.vesting import calculate_vested


def test_linear_vesting():
    grant = EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                        quantity=4800, grant_date="2026-01-01", vesting_start="2026-01-01")
    schedule = VestingSchedule(id="v1", type=VestingType.LINEAR, vesting_months=48)
    result = calculate_vested(grant, schedule, "2026-07-01")  # 6 months
    assert result.vested == 600  # 4800 * 6/48
    assert result.unvested == 4200


def test_cliff_vesting_before_cliff():
    grant = EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                        quantity=4800, grant_date="2026-01-01", vesting_start="2026-01-01")
    schedule = VestingSchedule(id="v1", type=VestingType.CLIFF, cliff_months=12, vesting_months=48)
    result = calculate_vested(grant, schedule, "2026-06-01")  # 5 months, before cliff
    assert result.vested == 0
    assert result.unvested == 4800


def test_cliff_vesting_after_cliff():
    grant = EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                        quantity=4800, grant_date="2026-01-01", vesting_start="2026-01-01")
    schedule = VestingSchedule(id="v1", type=VestingType.CLIFF, cliff_months=12, vesting_months=48)
    result = calculate_vested(grant, schedule, "2027-01-01")  # 12 months, at cliff
    assert result.vested >= 1200  # 4800 * 12/48 = 1200
    assert result.unvested <= 3600


def test_no_vesting_schedule():
    grant = EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                        quantity=1000, grant_date="2026-01-01", vesting_start="2026-01-01")
    result = calculate_vested(grant, None, "2026-06-01")
    # No schedule means no vesting conditions (CLI/MCP "immediate" or "none"): fully vested.
    assert result.vested == 1000 and result.unvested == 0


def test_zero_quantity():
    grant = EquityGrant(id="g1", company_id="c1", stakeholder_id="s1", share_class_id="sc1",
                        quantity=0, grant_date="2026-01-01", vesting_start="2026-01-01")
    schedule = VestingSchedule(id="v1", type=VestingType.LINEAR, vesting_months=48)
    result = calculate_vested(grant, schedule, "2026-06-01")
    assert result.vested == 0
    assert result.unvested == 0
