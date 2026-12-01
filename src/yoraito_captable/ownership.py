"""Ownership calculation for yoraito-captable.

Two share counts:

* **Issued**: shares actually outstanding. Restricted stock (RSA), exercised options, and RSUs that have vested
  (settled).
* **Fully diluted**: issued, plus every outstanding option and SAR, unvested RSUs, and SAFEs and convertible notes
  as converted. Preferred stock counts as converted to common: shares x the class's ``conversion_ratio``.

SAFEs and notes convert at their own terms, never at the 409A price (the 409A prices common stock for option grants
and is far below any round price, so converting at it overstates the investor many times over):

* post-money SAFE with a cap: it owns amount / cap of the company after all such SAFEs convert;
* pre-money SAFE or note with a cap: price = cap / fully diluted shares before the convertibles;
* with a priced round (``round_price_per_share``): the lower of the cap price and the round price less the discount;
* no cap and no round price: it cannot convert yet; it is listed in ``convertibles`` with no shares.

A note converts its principal plus simple interest from its issue date to the as-of date.

As of a date: grants and stock issued after it are left out, and only the transactions on or before it count.

* **exercise** turns options into issued shares;
* **cancel** and **expire** remove what is left of a grant (vesting stops there), or cancel issued shares;
* **repurchase** removes issued shares (restricted stock or an issuance);
* **transfer** moves issued shares to another stakeholder.

An equity plan's pool: granted from the plan, less what was cancelled, expired or repurchased (which returns to the
pool), against the authorized shares. ``include_unallocated_pool`` adds what is left to the fully diluted total.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from .models import (
    SAFE, ConvertibleNote, EquityGrant, EquityPlan, GrantStatus, GrantType, NoteStatus, SAFEStatus, SAFEType, ShareClass,
    ShareClassType, Stakeholder, StockIssuance, Transaction, TransactionKind, Valuation,
)
from .vesting import calculate_vested, parse_date

OPTIONS = (GrantType.ISO, GrantType.NSO, GrantType.SAR)
UNITS = (GrantType.RSU,)


def _on_or_before(value: str, as_of: date) -> bool:
    """True when ``value`` is empty (no date recorded) or not after ``as_of``."""
    return not value or parse_date(value) <= as_of


def positions(grants: list[EquityGrant], issuances: list[StockIssuance], transactions: list[Transaction],
              as_of: date) -> tuple[dict[str, dict[str, int]], dict[str, dict[str, int]]]:
    """What the transactions up to ``as_of`` did.

    Returns ``(moves, holdings)``: ``moves[grant_id]`` has the exercised, cancelled (cancel and expire) and
    repurchased quantities of each grant; ``holdings[issuance_id]`` maps each stakeholder to the shares of that
    issuance they hold. Issuances after ``as_of`` are left out."""
    moves = {g.id: {"exercised": 0, "cancelled": 0, "repurchased": 0} for g in grants}
    by_id = {i.id: i for i in issuances}
    holdings = {i.id: {i.stakeholder_id: i.quantity} for i in issuances if _on_or_before(i.issue_date, as_of)}
    ordered = sorted((t for t in transactions if _on_or_before(t.date, as_of)), key=lambda t: (t.date or "", t.created_at or ""))
    for t in ordered:
        if t.security_id in moves:
            move = moves[t.security_id]
            if t.kind == TransactionKind.EXERCISE:
                move["exercised"] += t.quantity
            elif t.kind in (TransactionKind.CANCEL, TransactionKind.EXPIRE):
                move["cancelled"] += t.quantity
            elif t.kind == TransactionKind.REPURCHASE:
                move["repurchased"] += t.quantity
        elif t.security_id in holdings:
            held = holdings[t.security_id]
            source = t.from_stakeholder_id or by_id[t.security_id].stakeholder_id
            held[source] = held.get(source, 0) - t.quantity
            if t.kind == TransactionKind.TRANSFER and t.to_stakeholder_id:
                held[t.to_stakeholder_id] = held.get(t.to_stakeholder_id, 0) + t.quantity
    return moves, holdings


def pool_usage(plans: list[EquityPlan], grants: list[EquityGrant], moves: dict[str, dict[str, int]], as_of: date) -> list[dict]:
    """Each plan's authorized shares, what is granted and outstanding, exercised, returned, and available."""
    out = []
    for plan in plans:
        drawn = [g for g in grants if g.plan_id == plan.id and _on_or_before(g.grant_date, as_of)
                 and g.status != GrantStatus.CANCELLED]
        granted = sum(g.quantity for g in drawn)
        returned = sum(moves.get(g.id, {}).get("cancelled", 0) + moves.get(g.id, {}).get("repurchased", 0) for g in drawn)
        exercised = sum(moves.get(g.id, {}).get("exercised", 0) for g in drawn)
        used = granted - returned
        out.append({"plan_id": plan.id, "name": plan.name, "authorized": plan.authorized_shares, "granted": granted,
                    "exercised": exercised, "returned": returned, "outstanding": used - exercised,
                    "available": plan.authorized_shares - used})
    return out


def dec(value: float | int | Decimal | None) -> Decimal:
    """A stored number as the Decimal it was written as: ``repr`` of a float is the shortest text that reads back as
    the same float, so 0.1 becomes Decimal("0.1"), not 0.1000000000000000055."""
    if value is None:
        return Decimal(0)
    if isinstance(value, Decimal):
        return value
    return Decimal(repr(value)) if isinstance(value, float) else Decimal(value)


def _note_amount(note: ConvertibleNote, as_of: date) -> tuple[Decimal, str | None]:
    if not note.interest_rate:
        return dec(note.principal), None
    if not note.issue_date:
        return dec(note.principal), "has no issue date, so no interest was accrued"
    days = max((as_of - parse_date(note.issue_date)).days, 0)
    return (dec(note.principal) * (1 + dec(note.interest_rate) * days / 365)).quantize(Decimal("0.0001")), None


def note_amount(note: ConvertibleNote, as_of: date) -> tuple[float, str | None]:
    """Principal plus simple interest to ``as_of`` (computed in Decimal, to 4 decimal places), and a remark when
    interest could not be accrued."""
    amount, remark = _note_amount(note, as_of)
    return float(amount), remark


def convert(safes: list[SAFE], notes: list[ConvertibleNote], base_shares: int, as_of: date,
            round_price: float | None = None) -> list[dict]:
    """As-converted shares of each outstanding SAFE and note, given the fully diluted shares without them.

    Prices and shares are worked out in Decimal and rounded down to whole shares only at the end, so a $100,000 SAFE
    at a 20% discount to a $0.10 round gets 1,250,000 shares (in float, 100000 / (0.1 x 0.8) is 1,249,999.99...)."""
    out: list[dict] = []
    exact: dict[int, Decimal] = {}  # id(entry) -> the amount in Decimal
    pre: list[dict] = []
    post: list[dict] = []
    for safe in safes:
        if safe.status != SAFEStatus.OUTSTANDING:
            continue
        entry = {"kind": "safe", "id": safe.id, "investor_id": safe.investor_id, "amount": safe.amount,
                 "cap": safe.cap, "discount": safe.discount, "post_money": safe.type == SAFEType.POST_MONEY}
        exact[id(entry)] = dec(safe.amount)
        (post if entry["post_money"] and safe.cap else pre).append(entry)
    for note in notes:
        if note.status != NoteStatus.OUTSTANDING:
            continue
        amount, remark = _note_amount(note, as_of)
        entry = {"kind": "note", "id": note.id, "investor_id": note.investor_id, "amount": float(amount), "cap": note.conversion_cap,
                 "discount": note.conversion_discount, "post_money": False, **({"remark": remark} if remark else {})}
        exact[id(entry)] = amount
        pre.append(entry)

    def price_for(entry: dict, cap_price: Decimal | None) -> Decimal | None:
        prices = [price for price in (cap_price,) if price]
        if round_price:
            prices.append(dec(round_price) * (1 - dec(entry["discount"] or 0)))
        return min(prices) if prices else None

    def shares_at(entry: dict, price: Decimal) -> int:
        entry["conversion_price"] = float(price)
        return int(exact[id(entry)] / price)  # whole shares, rounded down

    # Pre-money SAFEs and notes: the cap is divided by the shares before any convertible.
    pre_shares = 0
    for entry in pre:
        cap_price = dec(entry["cap"]) / base_shares if entry["cap"] and base_shares else None
        price = price_for(entry, cap_price)
        if price:
            entry["shares"] = shares_at(entry, price)
            pre_shares += entry["shares"]
        else:
            entry["shares"] = 0
            entry["remark"] = "has no cap and no round price, so it does not convert yet"
        out.append(entry)
    # Post-money SAFEs own amount / cap of the capitalization that includes them all.
    owned = sum((exact[id(entry)] / dec(entry["cap"]) for entry in post), Decimal(0))
    if owned >= 1:
        raise ValueError("the post-money SAFEs would own 100% or more of the company; check their amounts and caps")
    capitalization = (base_shares + pre_shares) / (1 - owned) if post else Decimal(0)
    for entry in post:
        cap_price = dec(entry["cap"]) / capitalization if capitalization else None
        price = price_for(entry, cap_price)
        entry["conversion_price"] = float(price) if price else None
        entry["shares"] = shares_at(entry, price) if price else 0
        out.append(entry)
    for entry in out:
        entry["basis"], entry["basis_text"] = _basis(entry, base_shares, round_price)
    return out


def _money_text(value: float) -> str:
    return f"${value / 1_000_000:g}M" if value >= 1_000_000 and value % 10_000 == 0 else f"${value:,.0f}"


def _basis(entry: dict, base_shares: int, round_price: float | None) -> tuple[str, str]:
    """How sure a SAFE's or note's as-converted shares are, in a word and in a sentence. A SAFE is a contract for
    future shares, so before a priced round its shares are worked out from its terms:

    * ``fixed``: a post-money SAFE with a cap owns amount / cap of the company; the percentage is fixed, the share
      count is today's capitalization and moves with it;
    * ``estimate``: a pre-money cap divides by the shares before the round, which the round itself changes (its
      pool, the other SAFEs), so the count is an estimate;
    * ``round``: converted at a modelled round price;
    * ``not_counted``: no cap and no round price, so nothing to convert at yet.
    """
    kind = "SAFE" if entry["kind"] == "safe" else "Note"
    if not entry.get("shares"):
        terms = f"a {entry['discount']:.0%} discount" if entry.get("discount") else "no cap or discount"
        return "not_counted", (f"{kind} with {terms} and no cap: it converts at the next priced round's price"
                               + (" less the discount" if entry.get("discount") else "")
                               + ", so it is not counted in fully diluted yet.")
    if round_price and entry.get("conversion_price") is not None:
        at_round = round_price * (1 - (entry.get("discount") or 0))
        if abs(entry["conversion_price"] - at_round) < 1e-9:
            return "round", f"{kind} converted at the modelled round: ${entry['conversion_price']:.4f} a share."
    if entry.get("post_money"):
        share = entry["amount"] / entry["cap"]
        return "fixed", (f"Post-money SAFE: {share:.2%} of the company at the {_money_text(entry['cap'])} cap. The "
                         "percentage is fixed; the share count is today's and moves with the capitalization.")
    return "estimate", (f"Pre-money {'SAFE' if entry['kind'] == 'safe' else 'note'}: estimated at the "
                        f"{_money_text(entry['cap'])} cap over today's {base_shares:,} shares. The final count depends "
                        "on the round (its pool and the other SAFEs).")


def calculate_ownership(
    company_id: str,
    stakeholders: list[Stakeholder],
    share_classes: list[ShareClass],
    grants: list[EquityGrant],
    vesting_schedules: dict[str, Any] | None = None,
    safes: list[SAFE] | None = None,
    notes: list[ConvertibleNote] | None = None,
    valuations: list[Valuation] | None = None,
    as_of_date: str = "",
    fully_diluted: bool = True,
    round_price_per_share: float | None = None,
    *,
    issuances: list[StockIssuance] | None = None,
    transactions: list[Transaction] | None = None,
    plans: list[EquityPlan] | None = None,
    include_unallocated_pool: bool = False,
) -> dict:
    """Ownership on ``as_of_date`` (YYYY-MM-DD; empty means today), on a fully diluted or issued basis.

    ``valuations`` is accepted for compatibility and not used: a 409A value is not a conversion price.
    """
    vesting_schedules = vesting_schedules or {}
    issuances = issuances or []
    as_of = parse_date(as_of_date) if as_of_date else date.today()
    ratios = {c.id: c.conversion_ratio for c in share_classes if c.type == ShareClassType.PREFERRED and c.conversion_ratio not in (None, 1, 1.0)}
    holders = {s.id: {"issued": 0, "options": 0, "units": 0, "convertible": 0, "vested": 0, "conversion": 0, "holdings": {}}
               for s in stakeholders}
    grants = [g for g in grants if _on_or_before(g.grant_date, as_of)]
    moves, holdings = positions(grants, issuances, transactions or [], as_of)
    class_by_id = {c.id: c for c in share_classes}
    plan_by_id = {p.id: p for p in (plans or [])}
    buckets: dict[tuple[str, str], dict] = {}

    def bucket(kind: str, key: str, name: str, type_: str = "") -> dict:
        return buckets.setdefault((kind, key), {"kind": kind, "id": key, "name": name, "type": type_, "authorized": 0,
                                                 "outstanding": 0, "fully_diluted": 0, "raised": 0.0})

    def stock(holder: dict, share_class_id: str, quantity: int, conversion: int = 0) -> None:
        cls = class_by_id.get(share_class_id)
        entry = bucket("stock", share_class_id, cls.name if cls else "Class not recorded", cls.type.value if cls else "")
        entry["authorized"] = cls.authorized_shares if cls else 0
        entry["outstanding"] += quantity
        entry["fully_diluted"] += quantity + conversion
        label = cls.name if cls else "Shares"
        holder["holdings"][label] = holder["holdings"].get(label, 0) + quantity

    def awards(holder: dict, plan_id: str | None, quantity: int, label: str) -> None:
        plan = plan_by_id.get(plan_id or "")
        entry = bucket("awards", plan.id if plan else "", f"Options and awards: {plan.name}" if plan else "Options and awards outside a plan")
        entry["fully_diluted"] += quantity
        if quantity:
            holder["holdings"][label] = holder["holdings"].get(label, 0) + quantity

    first_common = next((c.id for c in share_classes if c.type == ShareClassType.COMMON), None)

    def exercise_class(grant: EquityGrant) -> str:
        """The class of the shares an exercised option or a settled RSU becomes: the plan's class, else the grant's own
        class when it is stock, else the first common class."""
        plan = plan_by_id.get(grant.plan_id or "")
        if plan and plan.share_class_id:
            return plan.share_class_id
        own = class_by_id.get(grant.share_class_id)
        if own is not None and own.type in (ShareClassType.COMMON, ShareClassType.PREFERRED) or first_common is None:
            return grant.share_class_id
        return first_common

    for grant in grants:
        holder = holders.get(grant.stakeholder_id)
        if holder is None or grant.status in (GrantStatus.CANCELLED, GrantStatus.EXPIRED):
            continue
        if grant.grant_type == GrantType.CBU:
            continue  # cash-based units are not equity
        if grant.status == GrantStatus.EXERCISED:
            holder["issued"] += grant.quantity  # exercised options are outstanding shares
            holder["vested"] += grant.quantity
            stock(holder, exercise_class(grant), grant.quantity)
            continue
        move = moves[grant.id]
        kept = grant.quantity - move["cancelled"] - move["repurchased"]  # vesting stops at what was cancelled
        schedule = vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        vested = min(calculate_vested(grant, schedule, as_of.isoformat()).vested, max(kept, 0))
        if grant.grant_type == GrantType.RSA:
            holder["issued"] += kept
            holder["vested"] += vested
            conversion = round(kept * ratios[grant.share_class_id]) - kept if grant.share_class_id in ratios else 0
            # Fully diluted counts preferred as the common it converts into.
            holder["conversion"] += conversion
            stock(holder, grant.share_class_id, kept, conversion)
        elif grant.grant_type in OPTIONS:
            holder["options"] += kept - move["exercised"]
            holder["issued"] += move["exercised"]  # exercised options are outstanding shares
            holder["vested"] += vested
            awards(holder, grant.plan_id, kept - move["exercised"], "SAR" if grant.grant_type == GrantType.SAR else "Options")
            if move["exercised"]:
                stock(holder, exercise_class(grant), move["exercised"])
        elif grant.grant_type in UNITS:
            holder["issued"] += vested          # settled when they vest
            holder["units"] += kept - vested
            holder["vested"] += vested
            awards(holder, grant.plan_id, kept - vested, "RSUs")
            if vested:
                stock(holder, exercise_class(grant), vested)

    issuance_by_id = {i.id: i for i in issuances}
    for issuance_id, held in holdings.items():
        share_class_id = issuance_by_id[issuance_id].share_class_id
        for stakeholder_id, quantity in held.items():
            holder = holders.get(stakeholder_id)
            if holder is None or quantity <= 0:
                continue
            holder["issued"] += quantity
            holder["vested"] += quantity  # stock issued outright is not subject to vesting
            conversion = round(quantity * ratios[share_class_id]) - quantity if share_class_id in ratios else 0
            holder["conversion"] += conversion
            stock(holder, share_class_id, quantity, conversion)
    for issuance in issuances:
        if issuance.id in holdings and issuance.stakeholder_id in holders:
            cls = class_by_id.get(issuance.share_class_id)
            bucket("stock", issuance.share_class_id, cls.name if cls else "Class not recorded",
                   cls.type.value if cls else "")["raised"] += issuance.quantity * issuance.price_per_share

    pools = pool_usage(plans or [], grants, moves, as_of)
    unallocated = sum(max(pool["available"], 0) for pool in pools) if include_unallocated_pool else 0
    base = sum(h["issued"] + h["conversion"] + h["options"] + h["units"] for h in holders.values()) + unallocated
    convertibles = convert(safes or [], notes or [], base, as_of, round_price_per_share)
    for entry in convertibles:
        if entry["investor_id"] in holders:
            holders[entry["investor_id"]]["convertible"] += entry["shares"]
            converted = bucket("convertibles", "", "SAFEs and notes (as converted)")
            converted["fully_diluted"] += entry["shares"]
            converted["raised"] += next((s.amount for s in safes or [] if s.id == entry["id"]), None) or \
                next((n.principal for n in notes or [] if n.id == entry["id"]), 0.0)
            label = entry["kind"].upper() if entry["kind"] == "safe" else "Note"
            held = holders[entry["investor_id"]]["holdings"]
            held[label] = held.get(label, 0) + entry["shares"]
    for pool in pools:
        if include_unallocated_pool and pool["available"] > 0:
            bucket("pool", pool["plan_id"], f"Available in {pool['name']}")["fully_diluted"] += pool["available"]

    def shares(h: dict) -> int:
        return h["issued"] + (h["conversion"] + h["options"] + h["units"] + h["convertible"] if fully_diluted else 0)

    total_issued = sum(h["issued"] for h in holders.values())
    total_fully_diluted = sum(h["issued"] + h["conversion"] + h["options"] + h["units"] + h["convertible"] for h in holders.values()) + unallocated
    total = total_fully_diluted if fully_diluted else total_issued
    rows = []
    for s in stakeholders:
        h = holders[s.id]
        held = shares(h)
        rows.append({
            "id": s.id, "name": s.name, "type": s.type.value,
            "issued": h["issued"], "options": h["options"], "unvested_units": h["units"], "as_converted": h["convertible"],
            "preferred_conversion": h["conversion"],
            "shares": held, "vested": h["vested"],
            "percentage": round(held / total * 100, 2) if total else 0.0,
            "vested_percentage": round(h["vested"] / total * 100, 2) if total else 0.0,
            "holdings": h["holdings"],
        })
    if include_unallocated_pool and fully_diluted:
        for pool in pools:
            available = max(pool["available"], 0)
            if available:
                rows.append({"id": f"pool:{pool['plan_id']}", "name": f"Available pool ({pool['name']})", "type": "pool",
                             "issued": 0, "options": 0, "unvested_units": 0, "as_converted": 0, "preferred_conversion": 0,
                             "shares": available, "vested": 0,
                             "percentage": round(available / total * 100, 2) if total else 0.0, "vested_percentage": 0.0})
    rows.sort(key=lambda row: row["shares"], reverse=True)
    return {
        "company_id": company_id,
        "as_of_date": as_of.isoformat(),
        "fully_diluted": fully_diluted,
        "total_issued": total_issued,
        "total_fully_diluted": total_fully_diluted,
        "total": total,
        "total_vested": sum(h["vested"] for h in holders.values()),
        "stakeholders": rows,
        "convertibles": convertibles,
        "convertible_basis": {
            "fixed_shares": sum(e["shares"] for e in convertibles if e.get("basis") == "fixed"),
            "estimated_shares": sum(e["shares"] for e in convertibles if e.get("basis") == "estimate"),
            "round_shares": sum(e["shares"] for e in convertibles if e.get("basis") == "round"),
            "not_counted": sum(1 for e in convertibles if e.get("basis") == "not_counted"),
            "not_counted_amount": round(sum(e["amount"] for e in convertibles if e.get("basis") == "not_counted"), 2),
        },
        "pools": pools,
        "include_unallocated_pool": include_unallocated_pool,
        "classes": _class_rows(buckets, total_issued, total_fully_diluted),
    }


def _class_rows(buckets: dict, total_issued: int, total_fully_diluted: int) -> list[dict]:
    """The cap table by class: stock classes (outstanding and as converted), options and awards per plan, the
    available pool when counted, and SAFEs and notes as converted. Fully diluted sums to the total."""
    order = {"stock": 0, "awards": 1, "pool": 2, "convertibles": 3}
    rows = []
    for entry in sorted(buckets.values(), key=lambda e: (order[e["kind"]], -e["fully_diluted"])):
        if not entry["fully_diluted"] and not entry["outstanding"]:
            continue
        rows.append({**entry, "raised": round(entry["raised"], 2),
                     "outstanding_percentage": round(entry["outstanding"] / total_issued * 100, 2) if total_issued else 0.0,
                     "fully_diluted_percentage": round(entry["fully_diluted"] / total_fully_diluted * 100, 2) if total_fully_diluted else 0.0})
    return rows


def exit_holders(stakeholders: list[Stakeholder], share_classes: list[ShareClass], grants: list[EquityGrant],
                 vesting_schedules: dict[str, Any] | None = None, safes: list[SAFE] | None = None,
                 notes: list[ConvertibleNote] | None = None, as_of_date: str = "", *,
                 issuances: list[StockIssuance] | None = None, transactions: list[Transaction] | None = None) -> list:
    """The holders of an exit waterfall: preferred stock with its preference (shares x issue price x multiple),
    common stock (restricted stock, exercised options, vested RSUs), outstanding options with their exercise price,
    and SAFEs and notes as preferred holders of their as-converted shares with a 1x preference of their amount."""
    from .dilution import Shareholder

    classes = {c.id: c for c in share_classes}
    names = {s.id: s.name for s in stakeholders}
    as_of = parse_date(as_of_date) if as_of_date else date.today()
    common: dict[str, int] = {}
    preferred: dict[str, tuple[int, float]] = {}
    options: dict[tuple[str, float], int] = {}
    issuances = issuances or []
    grants = [g for g in grants if _on_or_before(g.grant_date, as_of)]
    moves, holdings = positions(grants, issuances, transactions or [], as_of)

    def add_stock(stakeholder_id: str, cls: ShareClass | None, quantity: int, price: float = 0.0) -> None:
        if cls is not None and cls.type == ShareClassType.PREFERRED:
            # The preference is on the shares held; converting gives shares x conversion_ratio of common.
            held, pref = preferred.get(stakeholder_id, (0, 0.0))
            converted = round(quantity * (cls.conversion_ratio or 1.0))
            preferred[stakeholder_id] = (held + converted, pref + quantity * (cls.issue_price or price) * cls.liquidation_pref)
        else:
            common[stakeholder_id] = common.get(stakeholder_id, 0) + quantity

    for grant in grants:
        if grant.stakeholder_id not in names or grant.status in (GrantStatus.CANCELLED, GrantStatus.EXPIRED) or grant.grant_type == GrantType.CBU:
            continue
        cls = classes.get(grant.share_class_id)
        move = moves[grant.id]
        kept = grant.quantity - move["cancelled"] - move["repurchased"]
        if grant.grant_type in OPTIONS and grant.status != GrantStatus.EXERCISED:
            key = (grant.stakeholder_id, grant.exercise_price)
            options[key] = options.get(key, 0) + kept - move["exercised"]
            if move["exercised"]:
                common[grant.stakeholder_id] = common.get(grant.stakeholder_id, 0) + move["exercised"]
            continue
        quantity = grant.quantity if grant.status == GrantStatus.EXERCISED else kept
        if grant.grant_type in UNITS and grant.status != GrantStatus.EXERCISED:
            schedule = (vesting_schedules or {}).get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
            quantity = min(calculate_vested(grant, schedule, as_of.isoformat()).vested, kept)
        add_stock(grant.stakeholder_id, cls, quantity)
    issuance_by_id = {i.id: i for i in issuances}
    for issuance_id, held in holdings.items():
        issuance = issuance_by_id[issuance_id]
        for stakeholder_id, quantity in held.items():
            if stakeholder_id in names and quantity > 0:
                add_stock(stakeholder_id, classes.get(issuance.share_class_id), quantity, issuance.price_per_share)
    holders = [Shareholder(names[sid], shares, "common") for sid, shares in common.items() if shares]
    holders += [Shareholder(names[sid], shares, "preferred", preference=pref) for sid, (shares, pref) in preferred.items() if shares]
    holders += [Shareholder(f"{names[sid]} (options at {price:g})", shares, "option", exercise_price=price) for (sid, price), shares in options.items() if shares]
    base = sum(h.shares for h in holders)
    for entry in convert(safes or [], notes or [], base, as_of):
        if entry["shares"] and entry["investor_id"] in names:
            holders.append(Shareholder(f"{names[entry['investor_id']]} ({entry['kind'].upper()})", entry["shares"], "preferred", preference=entry["amount"]))
    return holders
