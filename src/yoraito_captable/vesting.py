"""Vesting calculator for yoraito-captable."""

from __future__ import annotations

import calendar
from datetime import date, datetime

from .models import EquityGrant, VestingSchedule, VestingType, VestedShares


def calculate_vested(grant: EquityGrant, schedule: VestingSchedule | None, as_of_date: str) -> VestedShares:
    """Vested shares of a grant on ``as_of_date`` (YYYY-MM-DD; empty means today).

    Months are whole months completed: a schedule starting 31 Jan completes a month on 28 (or 29) Feb, and a 12-month
    cliff from 31 Jan 2025 is reached on 31 Jan 2026, not on 1 Jan 2026.
    """
    as_of = parse_date(as_of_date) if as_of_date else date.today()
    total = grant.quantity
    if total == 0:
        return VestedShares(grant_id=grant.id, as_of_date=as_of.isoformat())
    if schedule is None:
        # No schedule means no vesting conditions: the grant is fully vested when issued.
        return VestedShares(grant_id=grant.id, as_of_date=as_of.isoformat(), vested=total)

    vesting_start = parse_date(grant.vesting_start or grant.grant_date)
    if as_of < vesting_start:
        return VestedShares(grant_id=grant.id, as_of_date=as_of.isoformat(), unvested=total, remaining=total)
    months_elapsed = months_completed(vesting_start, as_of)

    if schedule.type in (VestingType.LINEAR, VestingType.CLIFF):
        cliff = schedule.cliff_months if schedule.type == VestingType.CLIFF else 0
        if months_elapsed < cliff:
            vested = 0
        elif schedule.vesting_months <= 0:
            vested = total
        else:
            vested = min(total, total * months_elapsed // schedule.vesting_months)
    elif schedule.type in (VestingType.MILESTONE, VestingType.CUSTOM):
        # Cumulative fractions (0.25 = a quarter vested) reached by month; the latest milestone passed counts.
        reached = [step for step in schedule.custom_schedule or [] if months_elapsed >= int(step.get("month", 0))]
        fraction = max((float(step.get("percentage", 0)) for step in reached), default=0.0)
        if not 0 <= fraction <= 1:
            raise ValueError(f"grant {grant.id}: a vesting step's percentage is a fraction between 0 and 1, not {fraction}")
        vested = min(total, int(total * fraction))
    else:
        vested = 0

    unvested = total - vested
    return VestedShares(grant_id=grant.id, as_of_date=as_of.isoformat(), vested=vested, unvested=unvested, remaining=unvested)


def parse_date(value: str | date) -> date:
    """A date written YYYY-MM-DD. Anything else is refused: "03/04/2025" is 3 April in India and 4 March in the US,
    and guessing (or falling back to today, as this used to) gives a wrong vesting count with no error."""
    if isinstance(value, date):
        return value
    text = (value or "").strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise ValueError(f"not a date: {value!r}; write dates as YYYY-MM-DD") from None


def months_completed(start: date, end: date) -> int:
    """Whole months from ``start`` to ``end``. A month is complete on the same day of a later month, or on that
    month's last day when it is shorter (31 Jan to 28 Feb is one month)."""
    months = (end.year - start.year) * 12 + (end.month - start.month)
    last_day = calendar.monthrange(end.year, end.month)[1]
    if end.day < min(start.day, last_day):
        months -= 1
    return max(months, 0)


def add_months(start: date, months: int) -> date:
    """The date ``months`` whole months after ``start``, on the same day or the month's last day when it is shorter:
    the day :func:`months_completed` counts that month as complete."""
    total = start.month - 1 + months
    year, month = start.year + total // 12, total % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def describe_schedule(schedule: VestingSchedule | None) -> str:
    """The schedule in words: "4 years monthly, 1-year cliff", "Vested when granted"."""
    if schedule is None:
        return "Vested when granted"

    def span(months: int) -> str:
        if months % 12 == 0:
            years = months // 12
            return f"{years} year" + ("s" if years != 1 else "")
        return f"{months} month" + ("s" if months != 1 else "")

    if schedule.type in (VestingType.LINEAR, VestingType.CLIFF):
        if schedule.vesting_months <= 0:
            return "Vested when granted"
        cliff = schedule.cliff_months if schedule.type == VestingType.CLIFF else 0
        text = f"{span(schedule.vesting_months)} monthly"
        return text + (f", {span(cliff).replace(' ', '-').rstrip('s')} cliff" if cliff else ", no cliff")
    steps = len(schedule.custom_schedule or [])
    return f"Milestones ({steps} step{'s' if steps != 1 else ''})"


def vesting_dates(grant: EquityGrant, schedule: VestingSchedule | None, as_of_date: str) -> dict:
    """When a grant's cliff is, when it next vests after ``as_of_date`` and when it is fully vested (ISO dates, empty
    when there is none: no schedule, no cliff, or nothing left to vest)."""
    if schedule is None:
        return {"cliff_date": "", "next_vest_date": "", "fully_vested_date": ""}
    as_of = parse_date(as_of_date) if as_of_date else date.today()
    start = parse_date(grant.vesting_start or grant.grant_date)
    elapsed = months_completed(start, as_of) if as_of >= start else -1
    if schedule.type in (VestingType.LINEAR, VestingType.CLIFF):
        cliff = schedule.cliff_months if schedule.type == VestingType.CLIFF else 0
        total = max(schedule.vesting_months, 0)
        steps = [m for m in range(max(cliff, 1), total + 1)] if total else []
        cliff_date = add_months(start, cliff).isoformat() if cliff else ""
    else:
        steps = sorted({int(step.get("month", 0)) for step in schedule.custom_schedule or []})
        cliff_date = ""
        total = steps[-1] if steps else 0
    upcoming = [m for m in steps if m > elapsed]
    return {"cliff_date": cliff_date,
            "next_vest_date": add_months(start, upcoming[0]).isoformat() if upcoming else "",
            "fully_vested_date": add_months(start, total).isoformat() if steps else ""}


# Kept for callers of the old private names.
_parse_date = parse_date
_months_between = months_completed
