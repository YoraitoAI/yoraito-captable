"""Tests for yoraito-captable dilution modeling."""

import sys
from pathlib import Path

sys.path.insert(0, "src")

from yoraito_captable.dilution import calculate_dilution, waterfall_analysis, DilutionScenario
from yoraito_captable.dilution import Shareholder as DilShareholder


def test_basic_dilution():
    shareholders = [
        DilShareholder(name="Founder", shares=9000, type="common"),
        DilShareholder(name="Employee", shares=1000, type="common"),
    ]
    scenario = DilutionScenario(name="Series A", pre_money_valuation=10_000_000, investment_amount=2_500_000, existing_shares=10000)
    result = calculate_dilution(scenario, shareholders)
    assert result.post_money_valuation == 12_500_000
    assert result.new_shares_issued > 0
    assert "Founder" in result.ownership_before
    assert result.ownership_before["Founder"] == 90.0
    assert result.ownership_after["Founder"] < 90.0  # diluted


def test_no_investment():
    shareholders = [DilShareholder(name="Founder", shares=10000, type="common")]
    scenario = DilutionScenario(name="No-op", pre_money_valuation=10_000_000, investment_amount=0, existing_shares=10000)
    result = calculate_dilution(scenario, shareholders)
    assert result.new_shares_issued == 0
    assert result.ownership_after["Founder"] == 100.0


def test_waterfall():
    shareholders = [
        DilShareholder(name="Founder", shares=6000, type="common"),
        DilShareholder(name="Investor", shares=4000, type="preferred"),
    ]
    result = waterfall_analysis(1_000_000, shareholders, [])
    assert result["total_proceeds"] == 1_000_000
    assert len(result["distribution"]) == 2
    assert result["distribution"][0]["proceeds"] == 600000.0
    assert result["distribution"][1]["proceeds"] == 400000.0


def test_waterfall_zero_shares():
    result = waterfall_analysis(1_000_000, [], [])
    assert result["total_proceeds"] == 1_000_000
    assert result["distribution"] == []
