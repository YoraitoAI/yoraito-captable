"""Typed records from the store, shared by the CLI, the web app and the MCP server.

DuckDB returns enum fields as plain strings and JSON columns as text. The calculators expect the dataclasses with
their enums (``Stakeholder.type.value``), so every caller loads a company through :func:`load_company` instead of
building dataclasses from raw rows itself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from typing import Any

from .models import (
    SAFE, ConvertibleNote, EquityGrant, GrantStatus, GrantType, NoteStatus, SAFEStatus, SAFEType, ShareClass,
    ShareClassType, Stakeholder, StakeholderType, Valuation, VestingSchedule, VestingType,
    EquityPlan, FinancingRound, StockIssuance, Transaction, TransactionKind,
)
from .storage import CapTableStore

_ENUMS: dict[type, dict[str, type]] = {
    Stakeholder: {"type": StakeholderType},
    ShareClass: {"type": ShareClassType},
    EquityGrant: {"grant_type": GrantType, "status": GrantStatus},
    SAFE: {"type": SAFEType, "status": SAFEStatus},
    ConvertibleNote: {"status": NoteStatus},
    VestingSchedule: {"type": VestingType},
    Transaction: {"kind": TransactionKind},
}


def to_record(cls: type, row: dict[str, Any]) -> Any:
    """Build ``cls`` from a database row: unknown columns dropped, enums and JSON decoded, NULL text as ""."""
    names = {f.name: f for f in fields(cls)}
    values: dict[str, Any] = {}
    for key, value in row.items():
        if key not in names:
            continue
        enum = _ENUMS.get(cls, {}).get(key)
        if enum is not None and value is not None and not isinstance(value, enum):
            value = enum(value)
        if key == "custom_schedule":
            value = json.loads(value) if isinstance(value, str) and value else (value or [])
        if key == "created_at" and value is not None:
            value = str(value)
        values[key] = value
    return cls(**values)


@dataclass
class CompanyRecords:
    stakeholders: list[Stakeholder] = field(default_factory=list)
    share_classes: list[ShareClass] = field(default_factory=list)
    grants: list[EquityGrant] = field(default_factory=list)
    safes: list[SAFE] = field(default_factory=list)
    notes: list[ConvertibleNote] = field(default_factory=list)
    valuations: list[Valuation] = field(default_factory=list)
    vesting_schedules: dict[str, VestingSchedule] = field(default_factory=dict)
    plans: list[EquityPlan] = field(default_factory=list)
    rounds: list[FinancingRound] = field(default_factory=list)
    issuances: list[StockIssuance] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)


def load_company(store: CapTableStore, company_id: str) -> CompanyRecords:
    """Everything the calculators need for one company, as typed records."""
    grants = [to_record(EquityGrant, row) for row in store.get_grants(company_id)]
    schedule_ids = {grant.vesting_schedule_id for grant in grants if grant.vesting_schedule_id}
    schedules = {row["id"]: to_record(VestingSchedule, row) for row in store.get_vesting_schedules(schedule_ids)}
    return CompanyRecords(
        stakeholders=[to_record(Stakeholder, row) for row in store.get_stakeholders(company_id)],
        share_classes=[to_record(ShareClass, row) for row in store.get_share_classes(company_id)],
        grants=grants,
        safes=[to_record(SAFE, row) for row in store.get_safes(company_id)],
        notes=[to_record(ConvertibleNote, row) for row in store.get_notes(company_id)],
        valuations=[to_record(Valuation, row) for row in store.get_valuations(company_id)],
        vesting_schedules=schedules,
        plans=[to_record(EquityPlan, row) for row in store.get_plans(company_id)],
        rounds=[to_record(FinancingRound, row) for row in store.get_rounds(company_id)],
        issuances=[to_record(StockIssuance, row) for row in store.get_issuances(company_id)],
        transactions=[to_record(Transaction, row) for row in store.get_transactions(company_id)],
    )


def ownership_of(records: CompanyRecords, company_id: str, as_of_date: str = "", fully_diluted: bool = True,
                 round_price_per_share: float | None = None, include_unallocated_pool: bool = False,
                 include_convertibles: bool = False) -> dict:
    """Ownership from everything recorded for a company: grants, issuances, transactions, plans, SAFEs and notes.
    SAFEs and notes count in the shares only with ``include_convertibles`` (see ownership.py)."""
    from .ownership import calculate_ownership

    return calculate_ownership(company_id, records.stakeholders, records.share_classes, records.grants,
                               records.vesting_schedules, records.safes, records.notes, records.valuations,
                               as_of_date, fully_diluted, round_price_per_share, issuances=records.issuances,
                               transactions=records.transactions, plans=records.plans,
                               include_unallocated_pool=include_unallocated_pool,
                               include_convertibles=include_convertibles)


def vesting_preset(name: str, cliff_months: int = 12, vesting_months: int = 48) -> VestingSchedule | None:
    """A schedule for a preset name, or None for no vesting (the grant is fully vested when issued).

    ``4y1c``: monthly over ``vesting_months`` after a ``cliff_months`` cliff (defaults 48 and 12).
    ``4y``: monthly over ``vesting_months``, no cliff. ``immediate`` and ``none``: no schedule.
    """
    import uuid

    preset = (name or "").strip().lower()
    if preset in ("immediate", "none"):
        return None
    if preset == "4y1c":
        return VestingSchedule(id=str(uuid.uuid4())[:8], type=VestingType.CLIFF, cliff_months=cliff_months, vesting_months=vesting_months)
    if preset == "4y":
        return VestingSchedule(id=str(uuid.uuid4())[:8], type=VestingType.LINEAR, cliff_months=0, vesting_months=vesting_months)
    raise ValueError(f"unknown vesting preset {name!r}; use 4y1c, 4y, immediate or none")


def scenario_holders(records: CompanyRecords, as_of_date: str = "") -> tuple[list, int]:
    """Each stakeholder's fully diluted shares (options, unvested RSUs, SAFEs and notes as converted) for a priced
    round, and the fully diluted total."""
    from .dilution import Shareholder
    from .ownership import calculate_ownership

    # A priced round converts the SAFEs and notes, so here they count.
    result = calculate_ownership("", records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                                 records.safes, records.notes, [], as_of_date, True, issuances=records.issuances,
                                 transactions=records.transactions, plans=records.plans, include_convertibles=True)
    holders = [Shareholder(row["name"], row["shares"], row["type"]) for row in result["stakeholders"] if row["shares"]]
    return holders, result["total_fully_diluted"]


def waterfall_holders(records: CompanyRecords, as_of_date: str = "") -> list:
    from .ownership import exit_holders

    return exit_holders(records.stakeholders, records.share_classes, records.grants, records.vesting_schedules,
                        records.safes, records.notes, as_of_date, issuances=records.issuances,
                        transactions=records.transactions)
