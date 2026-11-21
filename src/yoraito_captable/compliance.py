"""US equity compliance trackers, computed from the cap table. These are checks to act on, not legal advice.

* **ISO $100,000 limit** (IRC 422(d)): the fair market value at grant of ISOs that first become exercisable for one
  person in a calendar year, above $100,000, is treated as NSOs. Grants are counted in the order they were granted,
  FMV is the latest 409A on or before the grant date, and shares that were cancelled before vesting never became
  exercisable.
* **Rule 701** (17 CFR 230.701): in any 12 months, compensatory securities sold may not exceed the greatest of
  $1,000,000, 15% of total assets, or 15% of the outstanding securities of the class; above $10,000,000 the company
  must give holders financial statements and risk disclosure. Options count at grant, at exercise price x shares;
  RSUs and restricted stock at the 409A FMV x shares (or the price paid, when higher).
* **Form 3921**: one record per ISO exercise in a calendar year, with the grant date, exercise date, exercise price,
  FMV per share on the exercise date and the shares transferred. Due to employees by 31 January of the next year.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from decimal import Decimal

from .models import GrantStatus, GrantType, TransactionKind
from .ocf import _add_months
from .ownership import dec
from .records import CompanyRecords
from .views import valuation_status
from .vesting import calculate_vested, parse_date

ISO_LIMIT = 100_000
RULE_701_FLOOR = 1_000_000
RULE_701_DISCLOSURE = 10_000_000


def _fmv_on(records: CompanyRecords, on: str) -> float | None:
    dated = sorted((v for v in records.valuations if v.date and v.date <= on), key=lambda v: v.date)
    return dated[-1].fmv_per_share if dated else None


def vesting_events(grant, schedule) -> list[tuple[date, int]]:
    """Each date on which shares of the grant vest (become exercisable) and how many. No schedule: all at grant."""
    start = parse_date(grant.vesting_start or grant.grant_date)
    if schedule is None:
        return [(parse_date(grant.grant_date), grant.quantity)]
    events, before = [], 0
    for month in range(1, (schedule.vesting_months or 0) + 1):
        on = _add_months(start, month)
        vested = calculate_vested(grant, schedule, on.isoformat()).vested
        if vested > before:
            events.append((on, vested - before))
            before = vested
    return events


def iso_limit(records: CompanyRecords) -> list[dict]:
    """Per person and calendar year: the FMV of ISOs first exercisable that year, and the part over $100,000, by grant."""
    names = {s.id: s.name for s in records.stakeholders}
    ended: dict[str, str] = {}
    for t in records.transactions:
        if t.kind in (TransactionKind.CANCEL, TransactionKind.EXPIRE) and t.security_id not in ended:
            ended[t.security_id] = t.date
    exercisable: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for grant in sorted(records.grants, key=lambda g: (g.grant_date, g.created_at or "")):
        if grant.grant_type != GrantType.ISO or grant.status == GrantStatus.CANCELLED:
            continue
        fmv = _fmv_on(records, grant.grant_date)
        schedule = records.vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        for on, shares in vesting_events(grant, schedule):
            if grant.id in ended and on.isoformat() > ended[grant.id]:
                continue  # cancelled before it vested: never exercisable
            exercisable[(grant.stakeholder_id, on.year)].append({"grant_id": grant.id, "grant_date": grant.grant_date, "shares": shares,
                                                                 "fmv_at_grant": fmv})
    out = []
    for (holder, year), parts in sorted(exercisable.items(), key=lambda kv: (names.get(kv[0][0], ""), kv[0][1])):
        room = Decimal(ISO_LIMIT)  # Decimal: in float, 100000 // 0.4 is 249,999
        by_grant: dict[str, dict] = {}
        for part in parts:
            entry = by_grant.setdefault(part["grant_id"], {"grant_id": part["grant_id"], "grant_date": part["grant_date"], "shares": 0,
                                                           "value": Decimal(0), "excess_shares": 0, "excess_value": Decimal(0),
                                                           "fmv_at_grant": part["fmv_at_grant"]})
            entry["shares"] += part["shares"]
            if part["fmv_at_grant"] is None:
                continue
            fmv = dec(part["fmv_at_grant"])
            entry["value"] += part["shares"] * fmv
            within = min(part["shares"], int(room // fmv) if fmv else part["shares"])
            room -= within * fmv
            entry["excess_shares"] += part["shares"] - within
            entry["excess_value"] += (part["shares"] - within) * fmv
        grants = list(by_grant.values())
        total = float(round(sum((g["value"] for g in grants), Decimal(0)), 2))
        out.append({"stakeholder_id": holder, "name": names.get(holder, holder), "year": year, "value": total,
                    "excess_value": float(round(sum((g["excess_value"] for g in grants), Decimal(0)), 2)),
                    "excess_shares": sum(g["excess_shares"] for g in grants), "over": total > ISO_LIMIT,
                    "missing_fmv": any(g["fmv_at_grant"] is None for g in grants),
                    "grants": [{**g, "value": float(round(g["value"], 2)), "excess_value": float(round(g["excess_value"], 2))} for g in grants]})
    return out


def rule_701(records: CompanyRecords, as_of: date) -> dict:
    """The largest 12-month total of compensatory securities sold, against the Rule 701 limits."""
    sales = []
    holders = {s.id: s for s in records.stakeholders}
    for grant in records.grants:
        if grant.grant_type == GrantType.CBU or not grant.grant_date or grant.grant_date > as_of.isoformat():
            continue
        holder = holders.get(grant.stakeholder_id)
        if holder is not None and holder.type.value == "investor":
            continue  # not compensatory
        fmv = _fmv_on(records, grant.grant_date) or 0.0
        price = grant.exercise_price if grant.grant_type in (GrantType.ISO, GrantType.NSO, GrantType.SAR) else max(fmv, grant.exercise_price)
        sales.append((parse_date(grant.grant_date), grant.quantity, grant.quantity * price, grant.id))
    sales.sort()
    best = {"amount": 0.0, "shares": 0, "start": None, "end": None, "grants": 0}
    for i, (end, _, _, _) in enumerate(sales):
        window = [s for s in sales[: i + 1] if s[0] > end - timedelta(days=365)]
        amount = sum(s[2] for s in window)
        if amount > best["amount"]:
            best = {"amount": round(amount, 2), "shares": sum(s[1] for s in window), "start": window[0][0].isoformat(),
                    "end": end.isoformat(), "grants": len(window)}
    common_outstanding = 0
    from .records import ownership_of
    cap = ownership_of(records, "", as_of.isoformat())
    common_outstanding = sum(c["outstanding"] for c in cap["classes"] if c["kind"] == "stock" and c["type"] == "common")
    fifteen = int(common_outstanding * 0.15)
    if best["amount"] <= RULE_701_FLOOR:
        status, message = "ok", "Within the $1,000,000 floor."
    elif best["shares"] <= fifteen:
        status, message = "ok", "Over $1,000,000 but within 15% of the outstanding common shares."
    else:
        status, message = "check", ("Over $1,000,000 and 15% of the outstanding common shares; it is within Rule 701 only "
                                    "if it is under 15% of total assets. Check the latest balance sheet.")
    disclosure = best["amount"] > RULE_701_DISCLOSURE
    return {"largest_12_months": best, "common_outstanding": common_outstanding, "fifteen_percent_shares": fifteen,
            "status": status, "message": message, "disclosure_required": disclosure,
            "disclosure_message": ("Over $10,000,000 in 12 months: holders must receive financial statements and risk "
                                   "disclosure before they buy (exercise).") if disclosure else ""}


def form_3921(records: CompanyRecords, year: int) -> list[dict]:
    """One row per ISO exercise in ``year``, with the boxes of Form 3921."""
    grants = {g.id: g for g in records.grants}
    people = {s.id: s for s in records.stakeholders}
    rows = []
    for t in sorted(records.transactions, key=lambda t: t.date):
        grant = grants.get(t.security_id)
        if t.kind != TransactionKind.EXERCISE or grant is None or grant.grant_type != GrantType.ISO or not t.date.startswith(str(year)):
            continue
        person = people.get(grant.stakeholder_id)
        fmv = _fmv_on(records, t.date)
        rows.append({"employee": person.name if person else grant.stakeholder_id, "email": person.email if person else "",
                     "grant_id": grant.id, "box1_grant_date": grant.grant_date, "box2_exercise_date": t.date,
                     "box3_exercise_price": grant.exercise_price, "box4_fmv_on_exercise": fmv, "box5_shares": t.quantity,
                     "spread": round(((fmv or 0) - grant.exercise_price) * t.quantity, 2) if fmv is not None else None,
                     "missing_fmv": fmv is None})
    return rows


def tracker(records: CompanyRecords, as_of: date) -> dict[str, Any]:
    iso = iso_limit(records)
    last_year = as_of.year - 1
    return {"as_of_date": as_of.isoformat(), "valuation": valuation_status(records, as_of), "iso_limit": iso,
            "iso_over": [row for row in iso if row["over"]], "rule_701": rule_701(records, as_of),
            "form_3921": {"year": last_year, "rows": form_3921(records, last_year),
                          "due": f"{as_of.year}-01-31 to employees; {as_of.year}-02-28 to the IRS on paper, {as_of.year}-03-31 electronically"}}


def form_3921_xlsx(records: CompanyRecords, company_name: str, year: int) -> bytes:
    from .views import _sheet, _xlsx
    rows = [["Employee", "Email", "Grant", "Box 1 Date granted", "Box 2 Date exercised", "Box 3 Exercise price per share",
             "Box 4 FMV per share on exercise date", "Box 5 Shares transferred", "Spread"]]
    for r in form_3921(records, year):
        rows.append([r["employee"], r["email"], r["grant_id"], r["box1_grant_date"], r["box2_exercise_date"], r["box3_exercise_price"],
                     r["box4_fmv_on_exercise"] if r["box4_fmv_on_exercise"] is not None else "no 409A on or before this date",
                     r["box5_shares"], r["spread"]])
    rows += [[], [f"{company_name}: ISO exercises in {year}. FMV is the latest 409A on or before the exercise date."]]
    return _xlsx([(f"Form 3921 {year}", _sheet(rows, [24, 28, 12, 16, 16, 18, 22, 16, 14]))])
