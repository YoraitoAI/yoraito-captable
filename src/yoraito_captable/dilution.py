"""Dilution modeling and exit waterfalls for yoraito-captable."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal


@dataclass
class Shareholder:
    name: str
    shares: int
    type: str = "common"  # common, preferred, option
    preference: float = 0.0      # preferred: what it takes before common (shares x issue price x multiple)
    exercise_price: float = 0.0  # option: paid per share on exercise


@dataclass
class DilutionScenario:
    """A priced round."""
    name: str
    pre_money_valuation: float = 0.0
    investment_amount: float = 0.0
    new_option_pool_pct: float = 0.0  # the pool's size after the round, as % of post-money fully diluted shares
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
    """Ownership before and after a priced round.

    The new option pool is created before the money comes in (in the pre-money), as term sheets usually ask: it
    dilutes the existing holders, not the new investor, who gets exactly investment / post-money. With E existing
    shares, pool fraction p and investor fraction i = investment / post-money, the post-round total is E / (1 - p - i).
    """
    result = DilutionResult(scenario_name=scenario.name)
    existing = scenario.existing_shares + scenario.existing_option_pool
    if existing <= 0 or scenario.pre_money_valuation <= 0:
        return result
    pool = scenario.new_option_pool_pct / 100
    post_money = scenario.pre_money_valuation + scenario.investment_amount
    investor = scenario.investment_amount / post_money
    if pool < 0 or pool + investor >= 1:
        raise ValueError("the new pool and the investor together would own 100% or more")
    total = existing / (1 - pool - investor)
    result.pre_money_valuation = scenario.pre_money_valuation
    result.investment_amount = scenario.investment_amount
    result.post_money_valuation = post_money
    result.new_option_pool_shares = round(total * pool)
    result.new_shares_issued = round(total * investor)
    result.total_shares_post = existing + result.new_option_pool_shares + result.new_shares_issued
    result.price_per_share = scenario.pre_money_valuation / (existing + result.new_option_pool_shares)

    for holder in shareholders:
        result.ownership_before[holder.name] = round(holder.shares / existing * 100, 2)
        result.ownership_after[holder.name] = round(holder.shares / result.total_shares_post * 100, 2)
        result.dilution_impact[holder.name] = round(result.ownership_after[holder.name] - result.ownership_before[holder.name], 2)
    result.ownership_before["New Investor"] = 0.0
    result.ownership_after["New Investor"] = round(result.new_shares_issued / result.total_shares_post * 100, 2)
    if result.new_option_pool_shares:
        result.ownership_after["Option Pool (new)"] = round(result.new_option_pool_shares / result.total_shares_post * 100, 2)
    return result


def _common_price(remaining: float, common: list[Shareholder], options: list[Shareholder]) -> float:
    """The price per common share at which common stock and in-the-money options (paying their exercise price
    out of their proceeds) share ``remaining`` exactly."""
    def paid(price: float) -> float:
        return (sum(h.shares for h in common) * price
                + sum(h.shares * max(0.0, price - h.exercise_price) for h in options))
    low, high = 0.0, max(remaining, 1.0)
    while paid(high) < remaining:
        high *= 2
    for _ in range(200):
        middle = (low + high) / 2
        if paid(middle) < remaining:
            low = middle
        else:
            high = middle
    return high


def _to_cents(amounts: list[float]) -> list[Decimal]:
    """Round payouts to whole cents so they add up to the total paid out, also rounded to the cent: each gets its
    amount rounded down, and the cents left go one each to the largest remainders (ties to the earlier holder)."""
    exact = [Decimal(repr(float(a))) for a in amounts]
    floors = [a.quantize(Decimal("0.01"), rounding=ROUND_FLOOR) for a in exact]
    left = int((sum(exact, Decimal(0)).quantize(Decimal("0.01")) - sum(floors, Decimal(0))) * 100)
    for i in sorted(range(len(exact)), key=lambda i: (-(exact[i] - floors[i]), i))[:max(left, 0)]:
        floors[i] += Decimal("0.01")
    return floors


def waterfall_analysis(
    exit_price: float,
    shareholders: list[Shareholder],
    share_classes: list[dict] | None = None,
    liquidation_prefs: dict[str, float] | None = None,
) -> dict:
    """Proceeds of an exit with non-participating liquidation preferences, paid pari passu.

    Each preferred holder takes its preference first, or converts to common when that pays more. Options are paid the
    common price less their exercise price, and only when that is positive. ``liquidation_prefs`` (type -> multiple)
    scales the preferences of holders of that type, for callers that keep the multiple separately.
    """
    liquidation_prefs = liquidation_prefs or {}
    holders = [Shareholder(h.name, h.shares, h.type, h.preference * liquidation_prefs.get(h.type, 1.0), h.exercise_price) for h in shareholders]
    preferred = [h for h in holders if h.type == "preferred" and h.preference > 0]
    position = {id(h): i for i, h in enumerate(preferred)}  # by identity: two holders may hold the same numbers
    converting: set[int] = set()
    while True:
        claims = [h for i, h in enumerate(preferred) if i not in converting]
        claimed = sum(h.preference for h in claims)
        proceeds = {id(h): 0.0 for h in holders}
        if exit_price <= claimed:
            for h in claims:
                proceeds[id(h)] = exit_price * h.preference / claimed if claimed else 0.0
            price = 0.0
        else:
            for h in claims:
                proceeds[id(h)] = h.preference
            common = [h for h in holders if h.type != "option" and (id(h) not in position or position[id(h)] in converting)]
            options = [h for h in holders if h.type == "option"]
            price = _common_price(exit_price - claimed, common, options) if (common or options) else 0.0
            for h in common:
                proceeds[id(h)] = h.shares * price
            for h in options:
                proceeds[id(h)] = h.shares * max(0.0, price - h.exercise_price)
        better = [i for i, h in enumerate(preferred) if i not in converting and h.shares * price > h.preference]
        if not better:
            break
        converting.update(better)

    cents = _to_cents([proceeds[id(h)] for h in holders])
    total_shares = sum(h.shares for h in holders)
    distribution = [{
        "name": h.name, "type": h.type, "shares": h.shares,
        "percentage": round(h.shares / total_shares * 100, 2) if total_shares else 0.0,
        "preference": round(h.preference, 2),
        "converted": id(h) in position and position[id(h)] in converting,
        "proceeds": float(cents[i]),
    } for i, h in enumerate(holders)]
    return {"total_proceeds": exit_price, "total_shares": total_shares, "price_per_common_share": round(price, 6), "distribution": distribution}
