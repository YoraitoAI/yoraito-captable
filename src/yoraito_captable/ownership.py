"""Ownership calculation for yoraito-captable."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import (
    Company, Stakeholder, ShareClass, EquityGrant, SAFE, ConvertibleNote,
    Valuation, GrantStatus, SAFEStatus, NoteStatus, GrantType,
)
from .vesting import calculate_vested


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
) -> dict:
    """Calculate ownership percentages.

    Returns dict with:
    - total_issued: total issued shares
    - total_fully_diluted: fully diluted share count
    - stakeholders: list of {id, name, type, shares, vested, percentage, fully_diluted_pct}
    """
    vesting_schedules = vesting_schedules or {}
    safes = safes or []
    notes = notes or []
    valuations = valuations or []

    # Count issued shares by stakeholder
    stakeholder_shares: dict[str, int] = {s.id: 0 for s in stakeholders}
    stakeholder_vested: dict[str, int] = {s.id: 0 for s in stakeholders}

    # Equity grants
    for grant in grants:
        if grant.status != GrantStatus.ACTIVE:
            continue
        if grant.stakeholder_id not in stakeholder_shares:
            continue
        schedule = vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        vested_info = calculate_vested(grant, schedule, as_of_date) if as_of_date else None

        if grant.grant_type in (GrantType.RSA,):
            # RSAs are issued shares (not options)
            stakeholder_shares[grant.stakeholder_id] += grant.quantity
            if vested_info:
                stakeholder_vested[grant.stakeholder_id] += vested_info.vested
            else:
                stakeholder_vested[grant.stakeholder_id] += grant.quantity
        elif grant.grant_type in (GrantType.ISO, GrantType.NSO, GrantType.SAR):
            # Options: not issued until exercised, but count for fully diluted
            if fully_diluted:
                stakeholder_shares[grant.stakeholder_id] += grant.quantity
            if vested_info and fully_diluted:
                stakeholder_vested[grant.stakeholder_id] += vested_info.vested
            elif fully_diluted:
                stakeholder_vested[grant.stakeholder_id] += grant.quantity
        elif grant.grant_type in (GrantType.RSU, GrantType.CBU):
            # RSUs: not issued until vested
            if fully_diluted and vested_info:
                stakeholder_shares[grant.stakeholder_id] += vested_info.vested
                stakeholder_vested[grant.stakeholder_id] += vested_info.vested

    # SAFEs (convert to shares if valuation exists)
    latest_val = max(valuations, key=lambda v: v.date) if valuations else None
    if latest_val and safes:
        for safe in safes:
            if safe.status != SAFEStatus.OUTSTANDING:
                continue
            if safe.investor_id not in stakeholder_shares:
                continue
            # Simple conversion: amount / FMV per share
            if latest_val.fmv_per_share > 0:
                shares = int(safe.amount / latest_val.fmv_per_share)
                stakeholder_shares[safe.investor_id] += shares
                stakeholder_vested[safe.investor_id] += shares

    # Convertible notes
    if latest_val and notes:
        for note in notes:
            if note.status != NoteStatus.OUTSTANDING:
                continue
            if note.investor_id not in stakeholder_shares:
                continue
            # Principal + accrued interest
            if latest_val.fmv_per_share > 0:
                shares = int(note.principal / latest_val.fmv_per_share)
                stakeholder_shares[note.investor_id] += shares
                stakeholder_vested[note.investor_id] += shares

    total_issued = sum(stakeholder_shares.values())
    total_vested = sum(stakeholder_vested.values())

    # Build stakeholder list
    sh_list = []
    for s in stakeholders:
        shares = stakeholder_shares.get(s.id, 0)
        vested = stakeholder_vested.get(s.id, 0)
        pct = (shares / total_issued * 100) if total_issued > 0 else 0.0
        vested_pct = (vested / total_issued * 100) if total_issued > 0 else 0.0
        sh_list.append({
            "id": s.id,
            "name": s.name,
            "type": s.type.value,
            "shares": shares,
            "vested": vested,
            "percentage": round(pct, 2),
            "vested_percentage": round(vested_pct, 2),
        })

    # Sort by shares descending
    sh_list.sort(key=lambda x: x["shares"], reverse=True)

    return {
        "company_id": company_id,
        "as_of_date": as_of_date,
        "total_issued": total_issued,
        "total_vested": total_vested,
        "fully_diluted": fully_diluted,
        "stakeholders": sh_list,
    }
