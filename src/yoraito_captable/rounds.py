"""Model a priced round on the live cap table, and the exit waterfall before or after it.

The round price is circular: the pre-money shares include the SAFEs and notes converting at a price that depends on
the round price, and the pool top-up needed for the pool to be ``pool_percent`` of the post-money shares. The model
iterates to the fixed point:

    pre-money shares = fully diluted today (options, units, preferred as converted) + the available pool
                       + the pool top-up + SAFEs and notes converted at this price
    price            = pre-money valuation / pre-money shares
    new money shares = investment / price (rounded down)
    pool top-up      = pool_percent x post-money shares - the available pool (never below 0)

SAFEs and notes convert at the lower of their cap price and the round price less their discount (``ownership.convert``).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from .dilution import Shareholder, waterfall_analysis
from .ownership import convert, dec, exit_holders
from .records import CompanyRecords, ownership_of


def model_round(records: CompanyRecords, investment: float, pre_money: float, pool_percent: float = 0.0,
                as_of: str = "", investor: str = "New investor") -> dict[str, Any]:
    if investment <= 0 or pre_money <= 0:
        raise ValueError("investment and pre-money valuation must be more than zero")
    if not 0 <= pool_percent < 100:
        raise ValueError("the pool is a percentage of the post-money shares, from 0 to under 100")
    as_of = as_of or date.today().isoformat()
    # The round converts the SAFEs and notes, so they are counted here and taken out just below.
    today = ownership_of(records, "", as_of, True, None, False, include_convertibles=True)
    convertibles_today = sum(row["as_converted"] for row in today["stakeholders"])
    existing = today["total_fully_diluted"] - convertibles_today            # without SAFEs and notes
    available = sum(max(p["available"], 0) for p in today["pools"])
    pool = dec(pool_percent) / 100
    top_up = 0
    price = dec(pre_money) / (existing + available)
    for _ in range(200):
        converted = convert(records.safes, records.notes, existing + available + top_up, date.fromisoformat(as_of), float(price))
        conversion_shares = sum(e["shares"] for e in converted)
        pre_shares = existing + available + top_up + conversion_shares
        new_price = dec(pre_money) / pre_shares
        new_money = int(dec(investment) / new_price)
        post_shares = pre_shares + new_money
        new_top_up = max(0, int(pool * post_shares) - available)
        if new_top_up == top_up and abs(new_price - price) < Decimal("1e-12"):
            price = new_price
            break
        price, top_up = new_price, new_top_up
    else:
        raise ValueError("the round did not settle; check the pool percentage and the SAFE caps")
    converted = convert(records.safes, records.notes, existing + available + top_up, date.fromisoformat(as_of), float(price))
    names = {s.id: s.name for s in records.stakeholders}
    conversion_by_holder: dict[str, int] = {}
    for entry in converted:
        conversion_by_holder[entry["investor_id"]] = conversion_by_holder.get(entry["investor_id"], 0) + entry["shares"]
    pre_shares = existing + available + top_up + sum(conversion_by_holder.values())
    new_money = int(dec(investment) / price)
    post = pre_shares + new_money

    rows = []
    for row in today["stakeholders"]:
        before = row["shares"]
        after = before - row["as_converted"] + conversion_by_holder.get(row["id"], 0)
        rows.append({"id": row["id"], "name": row["name"], "type": row["type"], "shares_today": before,
                     "percentage_today": row["percentage"], "shares_after": after,
                     "percentage_after": round(after / post * 100, 2), "converted": conversion_by_holder.get(row["id"], 0)})
    rows.append({"id": "pool", "name": "Option pool (available)", "type": "pool", "shares_today": available,
                 "percentage_today": round(available / (today["total_fully_diluted"] + available) * 100, 2) if available else 0.0,
                 "shares_after": available + top_up, "percentage_after": round((available + top_up) / post * 100, 2), "converted": 0})
    rows.append({"id": "investor", "name": investor, "type": "investor", "shares_today": 0, "percentage_today": 0.0,
                 "shares_after": new_money, "percentage_after": round(new_money / post * 100, 2), "converted": 0})
    rows.sort(key=lambda r: -r["shares_after"])
    return {
        "as_of_date": as_of, "investment": investment, "pre_money": pre_money, "post_money": pre_money + investment,
        "pool_percent": pool_percent, "price_per_share": float(round(price, 6)), "new_money_shares": new_money,
        "pool_top_up": top_up, "pool_after": available + top_up, "pre_money_shares": pre_shares, "post_money_shares": post,
        "fully_diluted_today": today["total_fully_diluted"],
        "conversions": [{"kind": e["kind"], "id": e["id"], "investor": names.get(e["investor_id"], e["investor_id"]),
                         "amount": e["amount"], "conversion_price": e.get("conversion_price"), "shares": e["shares"]} for e in converted],
        "holders": rows,
    }


def waterfall(records: CompanyRecords, exit_value: float, as_of: str = "", round_model: dict | None = None) -> dict:
    """Proceeds of an exit today, or after a modelled round: the new investor holds preferred with a 1x preference of
    the investment, and SAFEs and notes hold the shares they convert into in that round, with a 1x preference of
    their amount."""
    if exit_value < 0:
        raise ValueError("the exit value cannot be negative")
    if round_model is None:
        holders = exit_holders(records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                               records.safes, records.notes, as_of, issuances=records.issuances, transactions=records.transactions)
    else:
        holders = exit_holders(records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                               [], [], as_of, issuances=records.issuances, transactions=records.transactions)
        for entry in round_model["conversions"]:
            if entry["shares"]:
                holders.append(Shareholder(f"{entry['investor']} ({entry['kind'].upper()})", entry["shares"], "preferred",
                                           preference=entry["amount"]))
        holders.append(Shareholder("New investor", round_model["new_money_shares"], "preferred", preference=round_model["investment"]))
    result = waterfall_analysis(exit_value, holders)
    for row in result["distribution"]:
        row["per_share"] = round(row["proceeds"] / row["shares"], 4) if row["shares"] else 0.0
    return result
