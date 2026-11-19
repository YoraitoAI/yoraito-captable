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


# Kept for callers of the old private names.
_parse_date = parse_date
_months_between = months_completed
