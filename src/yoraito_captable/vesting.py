"""Vesting calculator for yoraito-captable."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .models import EquityGrant, VestingSchedule, VestingType, VestedShares


def calculate_vested(grant: EquityGrant, schedule: VestingSchedule | None, as_of_date: str) -> VestedShares:
    """Calculate vested shares for a grant as of a given date."""
    grant_date = _parse_date(grant.grant_date)
    as_of = _parse_date(as_of_date)
    vesting_start = _parse_date(grant.vesting_start) if grant.vesting_start else grant_date

    total = grant.quantity
    if total == 0:
        return VestedShares(grant_id=grant.id, as_of_date=as_of_date)

    if schedule is None:
        # No schedule means no vesting conditions: the grant is fully vested when issued.
        return VestedShares(grant_id=grant.id, as_of_date=as_of_date, vested=total)

    if as_of < vesting_start:
        return VestedShares(grant_id=grant.id, as_of_date=as_of_date, unvested=total, remaining=total)

    months_elapsed = _months_between(vesting_start, as_of)

    if schedule.type == VestingType.LINEAR:
        # Linear vesting over vesting_months
        vesting_months = 48  # default
        if schedule:
            vesting_months = schedule.vesting_months
        if vesting_months == 0:
            vested = total
        else:
            vested = min(total, int(total * months_elapsed / vesting_months))
    elif schedule.type == VestingType.CLIFF:
        cliff = schedule.cliff_months
        vesting_months = schedule.vesting_months
        if months_elapsed < cliff:
            vested = 0
        elif vesting_months == 0:
            vested = total
        else:
            vested = min(total, int(total * months_elapsed / vesting_months))
    elif schedule.type == VestingType.MILESTONE:
        # Milestone-based: check custom schedule
        vested = 0
        if schedule.custom_schedule:
            for milestone in schedule.custom_schedule:
                if months_elapsed >= milestone.get("month", 0):
                    vested = int(total * milestone.get("percentage", 0))
        vested = min(vested, total)
    elif schedule.type == VestingType.CUSTOM:
        vested = 0
        if schedule.custom_schedule:
            for milestone in schedule.custom_schedule:
                if months_elapsed >= milestone.get("month", 0):
                    vested = int(total * milestone.get("percentage", 0))
        vested = min(vested, total)
    else:
        vested = 0

    unvested = total - vested
    return VestedShares(
        grant_id=grant.id,
        as_of_date=as_of_date,
        vested=vested,
        unvested=unvested,
        remaining=unvested,
    )


def _parse_date(s: str) -> date:
    if not s:
        return date.today()
    if isinstance(s, date):
        return s
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return date.today()


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)
