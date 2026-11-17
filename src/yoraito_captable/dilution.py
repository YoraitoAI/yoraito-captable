"""Dilution modeling for yoraito-captable."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Shareholder:
    name: str
    shares: int
    type: str = "common"  # common, preferred, option


@dataclass
class DilutionScenario:
    """A dilution scenario (e.g., new funding round)."""
    name: str
    pre_money_valuation: float = 0.0
    investment_amount: float = 0.0
    new_option_pool_pct: float = 0.0  # new option pool as % of post-money
    existing_shares: int = 0
    existing_option_pool: int = 0


@dataclass
class DilutionResult:
    """Result of a dilution calculation."""
    scenario_name: str
    pre_money_valuation: float = 0.0
    investment_amount: float = 0.0
    post_money_valuation: float = 0.0
    price_per_share: float = 0.0
    new_shares_issued: int = 0
    new_option_pool_shares: int = 0
    total_shares_post: int = 0
    ownership_before: dict = field(default_factory=dict)  # name -> pct
    ownership_after: dict = field(default_factory=dict)   # name -> pct
    dilution_impact: dict = field(default_factory=dict)   # name -> pct change


def calculate_dilution(scenario: DilutionScenario, shareholders: list[Shareholder]) -> DilutionResult:
    """Calculate ownership dilution for a funding scenario."""
    result = DilutionResult(scenario_name=scenario.name)

    total_existing = scenario.existing_shares + scenario.existing_option_pool
    if total_existing == 0:
        return result

    result.pre_money_valuation = scenario.pre_money_valuation
    result.investment_amount = scenario.investment_amount
    result.post_money_valuation = scenario.pre_money_valuation + scenario.investment_amount

    if result.post_money_valuation == 0:
        return result

    result.price_per_share = result.pre_money_valuation / total_existing

    if result.price_per_share == 0:
        return result

    result.new_shares_issued = int(scenario.investment_amount / result.price_per_share)

    # New option pool
    if scenario.new_option_pool_pct > 0:
        result.new_option_pool_shares = int(
            (scenario.new_option_pool_pct / 100) * (total_existing + result.new_shares_issued) / (1 - scenario.new_option_pool_pct / 100)
        )

    result.total_shares_post = total_existing + result.new_shares_issued + result.new_option_pool_shares

    # Ownership before
    for sh in shareholders:
        result.ownership_before[sh.name] = round(sh.shares / total_existing * 100, 2)

    # Ownership after
    for sh in shareholders:
        result.ownership_after[sh.name] = round(sh.shares / result.total_shares_post * 100, 2)
        result.dilution_impact[sh.name] = round(result.ownership_after[sh.name] - result.ownership_before[sh.name], 2)

    # Investor ownership
    result.ownership_after["New Investor"] = round(result.new_shares_issued / result.total_shares_post * 100, 2)
    result.ownership_before["New Investor"] = 0.0

    # Option pool
    if result.new_option_pool_shares > 0:
        result.ownership_after["Option Pool (new)"] = round(result.new_option_pool_shares / result.total_shares_post * 100, 2)

    return result


def waterfall_analysis(
    exit_price: float,
    shareholders: list[Shareholder],
    share_classes: list[dict],
    liquidation_prefs: dict[str, float] | None = None,
) -> dict:
    """Calculate proceeds distribution in an exit scenario.

    Args:
        exit_price: Total exit price
        shareholders: List of shareholders with shares
        share_classes: List of share class definitions
        liquidation_prefs: Dict of share_class -> liquidation preference multiple

    Returns:
        Dict with proceeds per shareholder and per share class.
    """
    liquidation_prefs = liquidation_prefs or {}

    # Calculate total shares
    total_shares = sum(sh.shares for sh in shareholders)
    if total_shares == 0:
        return {"total_proceeds": exit_price, "distribution": []}

    # Simple pro-rata distribution (no preferences for now)
    distribution = []
    for sh in shareholders:
        pct = sh.shares / total_shares
        proceeds = exit_price * pct
        distribution.append({
            "name": sh.name,
            "type": sh.type,
            "shares": sh.shares,
            "percentage": round(pct * 100, 2),
            "proceeds": round(proceeds, 2),
        })

    return {
        "total_proceeds": exit_price,
        "total_shares": total_shares,
        "distribution": distribution,
    }
