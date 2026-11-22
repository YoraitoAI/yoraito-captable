"""Compliance and anomaly checks done by code, so the findings are facts about the cap table, not a model's opinion.

The AI features (ai.py) may add notes on top of these; they never replace them.
"""

from __future__ import annotations

from datetime import date, timedelta

from .models import GrantStatus, GrantType, SAFEStatus, StakeholderType
from .ownership import OPTIONS, calculate_ownership
from .records import CompanyRecords
from .vesting import parse_date

STALE_409A = timedelta(days=365)


def _finding(code: str, severity: str, message: str, **refs) -> dict:
    return {"code": code, "severity": severity, "message": message, **{k: v for k, v in refs.items() if v is not None}}


def _day(value: str) -> date | None:
    try:
        return parse_date(value) if value else None
    except ValueError:
        return None


def compliance_findings(records: CompanyRecords, as_of: date | None = None) -> list[dict]:
    """409A and approval checks: option grants without a 409A on or before their date, priced below the 409A,
    granted on a 409A more than a year old, ISOs to people who cannot hold them, grants without a board approval
    date, and a latest 409A more than a year old."""
    as_of = as_of or date.today()
    names = {s.id: s for s in records.stakeholders}
    valuations = sorted(((_day(v.date), v) for v in records.valuations if _day(v.date)), key=lambda pair: pair[0])
    findings: list[dict] = []
    for grant in records.grants:
        holder = names.get(grant.stakeholder_id)
        who = holder.name if holder else grant.stakeholder_id
        granted = _day(grant.grant_date)
        if grant.status == GrantStatus.ACTIVE and not grant.board_approval_date:
            findings.append(_finding("no-board-approval", "warning", f"Grant {grant.id} to {who} has no board approval date.", grant_id=grant.id))
        if grant.grant_type not in OPTIONS or grant.status != GrantStatus.ACTIVE or granted is None:
            continue
        if grant.grant_type == GrantType.ISO and holder and holder.type not in (StakeholderType.EMPLOYEE, StakeholderType.FOUNDER):
            findings.append(_finding("iso-non-employee", "error", f"Grant {grant.id} is an ISO to {who}, {'an' if holder.type.value[0] in 'aeiou' else 'a'} {holder.type.value}; ISOs are for employees only.", grant_id=grant.id))
        before = [(day, v) for day, v in valuations if day <= granted]
        if not before:
            findings.append(_finding("no-409a", "error", f"Option grant {grant.id} to {who} on {granted} has no 409A valuation on or before that date.", grant_id=grant.id))
            continue
        day, valuation = before[-1]
        if granted - day > STALE_409A:
            findings.append(_finding("stale-409a", "error", f"Option grant {grant.id} to {who} on {granted} relies on a 409A from {day}, more than a year earlier.", grant_id=grant.id))
        if grant.exercise_price < valuation.fmv_per_share:
            findings.append(_finding("below-fmv", "error", f"Option grant {grant.id} to {who} has an exercise price of {grant.exercise_price:g}, below the 409A value of {valuation.fmv_per_share:g} on {day}.", grant_id=grant.id))
    if valuations and as_of - valuations[-1][0] > STALE_409A:
        findings.append(_finding("409a-expired", "warning", f"The latest 409A is from {valuations[-1][0]}, more than a year before {as_of}; new option grants need a new one."))
    return findings


def anomaly_findings(records: CompanyRecords, as_of: date | None = None) -> list[dict]:
    """Patterns worth a look: a single grant over 10% of the fully diluted shares, option grants past their
    expiration date still marked active, SAFEs with neither cap nor discount, the same grant entered twice, a plan
    that granted more than it authorizes, and a holder with more than half the company."""
    as_of = as_of or date.today()
    names = {s.id: s.name for s in records.stakeholders}
    ownership = calculate_ownership("", records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                                    records.safes, records.notes, [], as_of.isoformat(), True, issuances=records.issuances,
                                    transactions=records.transactions, plans=records.plans)
    total = ownership["total_fully_diluted"]
    findings: list[dict] = []
    seen: dict[tuple, str] = {}
    for grant in records.grants:
        who = names.get(grant.stakeholder_id, grant.stakeholder_id)
        if total and grant.quantity / total > 0.10 and grant.grant_type in (*OPTIONS, GrantType.RSU):
            findings.append(_finding("large-grant", "info", f"Grant {grant.id} to {who} is {grant.quantity / total:.1%} of the fully diluted shares.", grant_id=grant.id))
        expires = _day(grant.expiration_date)
        if grant.status == GrantStatus.ACTIVE and expires and expires < as_of:
            findings.append(_finding("expired-active", "warning", f"Grant {grant.id} to {who} expired on {expires} but is still active.", grant_id=grant.id))
        key = (grant.stakeholder_id, grant.grant_type, grant.quantity, grant.grant_date)
        if key in seen:
            findings.append(_finding("duplicate-grant", "warning", f"Grants {seen[key]} and {grant.id} to {who} have the same type, quantity and date.", grant_id=grant.id))
        seen.setdefault(key, grant.id)
    for safe in records.safes:
        if safe.status == SAFEStatus.OUTSTANDING and not safe.cap and not safe.discount:
            findings.append(_finding("safe-no-terms", "warning", f"SAFE {safe.id} from {names.get(safe.investor_id, safe.investor_id)} has neither a cap nor a discount.", safe_id=safe.id))
    for pool in ownership["pools"]:
        if pool["available"] < 0:
            findings.append(_finding("pool-over-granted", "warning", f"Plan {pool['name']} has granted {-pool['available']:,} shares more than its {pool['authorized']:,} authorized.", plan_id=pool["plan_id"]))
    for row in ownership["stakeholders"]:
        if row["percentage"] > 50:
            findings.append(_finding("concentration", "info", f"{row['name']} holds {row['percentage']}% of the fully diluted shares.", stakeholder_id=row["id"]))
    return findings
