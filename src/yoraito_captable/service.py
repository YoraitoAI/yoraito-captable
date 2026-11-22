"""Writes and look-ups shared by the CLI, the web app and the MCP server.

Every write checks that what it refers to exists in the same company (a grant to a stakeholder of another company, or
to one that does not exist, used to be saved as given), and names are unique within a company, compared without case
or surrounding spaces. A refused write raises :class:`CapTableError` with a message a person can act on.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from .models import (
    SAFE, Company, ConvertibleNote, EquityGrant, GrantType, SAFEType, ShareClass, ShareClassType, Stakeholder,
    StakeholderType, Valuation,
)
from .records import to_record, vesting_preset
from .storage import CapTableStore
from .vesting import parse_date


class CapTableError(ValueError):
    """A write that was refused, with the reason."""


def new_id() -> str:
    return str(uuid.uuid4())[:8]


def _now() -> str:
    return datetime.now().isoformat()


def _key(name: str) -> str:
    return " ".join((name or "").split()).casefold()


def _date(value: str, label: str, default_today: bool = True) -> str:
    if not value:
        return date.today().isoformat() if default_today else ""
    try:
        return parse_date(value).isoformat()
    except ValueError:
        raise CapTableError(f"{label} {value!r} is not a date; write dates as YYYY-MM-DD") from None


def _choice(enum: type, value: str, label: str):
    try:
        return enum((value or "").strip().lower())
    except ValueError:
        raise CapTableError(f"{label} must be one of {', '.join(member.value for member in enum)}, not {value!r}") from None


def _positive(value: float | int, label: str, allow_zero: bool = False) -> None:
    if value is None or value < 0 or (value == 0 and not allow_zero):
        raise CapTableError(f"{label} must be {'zero or more' if allow_zero else 'more than zero'}, not {value!r}")


# ---- look-ups -------------------------------------------------------------------------------------------------------

def get_company(store: CapTableStore, company_id: str) -> Company:
    row = next((row for row in store.get_companies() if row["id"] == company_id), None)
    if row is None:
        raise CapTableError(f"no company with id {company_id!r}; `yoraito-captable company list` shows them")
    return to_record(Company, row)


def get_stakeholder(store: CapTableStore, company_id: str, stakeholder_id: str) -> Stakeholder:
    row = next((row for row in store.get_stakeholders(company_id) if row["id"] == stakeholder_id), None)
    if row is None:
        raise CapTableError(f"no stakeholder {stakeholder_id!r} in company {company_id!r}; `yoraito-captable stakeholder list {company_id}` shows them")
    return to_record(Stakeholder, row)


def get_share_class(store: CapTableStore, company_id: str, share_class_id: str) -> ShareClass:
    row = next((row for row in store.get_share_classes(company_id) if row["id"] == share_class_id), None)
    if row is None:
        raise CapTableError(f"no share class {share_class_id!r} in company {company_id!r}; `yoraito-captable share-class list {company_id}` shows them")
    return to_record(ShareClass, row)


def get_grant(store: CapTableStore, grant_id: str) -> EquityGrant:
    row = next((row for row in store.get_grants() if row["id"] == grant_id), None)
    if row is None:
        raise CapTableError(f"no grant with id {grant_id!r}")
    return to_record(EquityGrant, row)


def listing(store: CapTableStore, what: str, company_id: str | None = None) -> list[dict[str, Any]]:
    """Rows of one kind: companies, stakeholders, share-classes, grants, safes, notes or valuations."""
    readers = {
        "companies": lambda: store.get_companies(),
        "stakeholders": lambda: store.get_stakeholders(company_id),
        "share-classes": lambda: store.get_share_classes(company_id),
        "grants": lambda: store.get_grants(company_id),
        "safes": lambda: store.get_safes(company_id),
        "notes": lambda: store.get_notes(company_id),
        "valuations": lambda: store.get_valuations(company_id),
    }
    if what not in readers:
        raise CapTableError(f"cannot list {what!r}; choose one of {', '.join(readers)}")
    if what != "companies":
        if not company_id:
            raise CapTableError(f"listing {what} needs a company id")
        get_company(store, company_id)
    return readers[what]()


# ---- writes ---------------------------------------------------------------------------------------------------------

def create_company(store: CapTableStore, name: str, incorporation_date: str = "", jurisdiction: str = "US") -> Company:
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a company needs a name")
    if any(_key(row["name"]) == _key(name) for row in store.get_companies()):
        raise CapTableError(f"a company named {name!r} already exists")
    company = Company(id=new_id(), name=name, incorporation_date=_date(incorporation_date, "incorporation date", default_today=False),
                      jurisdiction=(jurisdiction or "US").strip(), created_at=_now())
    store.save_company(company)
    return company


def add_stakeholder(store: CapTableStore, company_id: str, name: str, type: str = "employee", email: str = "") -> Stakeholder:
    get_company(store, company_id)
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a stakeholder needs a name")
    if any(_key(row["name"]) == _key(name) for row in store.get_stakeholders(company_id)):
        raise CapTableError(f"{name!r} is already a stakeholder of this company")
    stakeholder = Stakeholder(id=new_id(), company_id=company_id, name=name, email=(email or "").strip(),
                              type=_choice(StakeholderType, type, "stakeholder type"), created_at=_now())
    store.save_stakeholder(stakeholder)
    return stakeholder


def add_share_class(store: CapTableStore, company_id: str, name: str, type: str = "common", par_value: float = 0.0001,
                    issue_price: float = 0.0, liquidation_pref: float = 1.0, conversion_ratio: float = 1.0) -> ShareClass:
    get_company(store, company_id)
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a share class needs a name")
    if any(_key(row["name"]) == _key(name) for row in store.get_share_classes(company_id)):
        raise CapTableError(f"a share class named {name!r} already exists in this company")
    _positive(par_value, "par value", allow_zero=True)
    _positive(issue_price, "issue price", allow_zero=True)
    _positive(liquidation_pref, "liquidation preference", allow_zero=True)
    _positive(conversion_ratio, "conversion ratio")
    share_class = ShareClass(id=new_id(), company_id=company_id, name=name, type=_choice(ShareClassType, type, "share class type"),
                             par_value=par_value, issue_price=issue_price, liquidation_pref=liquidation_pref,
                             conversion_ratio=conversion_ratio, created_at=_now())
    store.save_share_class(share_class)
    return share_class


def issue_grant(store: CapTableStore, company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                grant_type: str = "iso", grant_date: str = "", exercise_price: float = 0.0, vesting: str = "4y1c",
                cliff_months: int = 12, vesting_months: int = 48, vesting_start: str = "",
                board_approval_date: str = "", expiration_date: str = "") -> EquityGrant:
    get_company(store, company_id)
    get_stakeholder(store, company_id, stakeholder_id)
    get_share_class(store, company_id, share_class_id)
    _positive(quantity, "quantity")
    _positive(exercise_price, "exercise price", allow_zero=True)
    kind = _choice(GrantType, grant_type, "grant type")
    issued = _date(grant_date, "grant date")
    try:
        schedule = vesting_preset(vesting, cliff_months, vesting_months)
    except ValueError as error:
        raise CapTableError(str(error)) from None
    if schedule is not None:
        store.save_vesting_schedule(schedule)
    grant = EquityGrant(id=new_id(), company_id=company_id, stakeholder_id=stakeholder_id, share_class_id=share_class_id,
                        grant_type=kind, quantity=int(quantity), grant_date=issued, exercise_price=exercise_price,
                        vesting_schedule_id=schedule.id if schedule else None,
                        vesting_start=_date(vesting_start, "vesting start", default_today=False) or issued,
                        board_approval_date=_date(board_approval_date, "board approval date", default_today=False),
                        expiration_date=_date(expiration_date, "expiration date", default_today=False), created_at=_now())
    store.save_grant(grant)
    return grant


def add_safe(store: CapTableStore, company_id: str, investor_id: str, amount: float, cap: float | None = None,
             discount: float | None = None, safe_date: str = "", type: str = "post_money") -> SAFE:
    get_company(store, company_id)
    get_stakeholder(store, company_id, investor_id)
    _positive(amount, "SAFE amount")
    if cap is not None and cap <= 0:
        cap = None
    if discount is not None and not 0 <= discount < 1:
        raise CapTableError(f"discount is a fraction between 0 and 1 (0.2 for 20%), not {discount!r}")
    safe = SAFE(id=new_id(), company_id=company_id, investor_id=investor_id, amount=amount, cap=cap, discount=discount or None,
                date=_date(safe_date, "SAFE date"), type=_choice(SAFEType, type, "SAFE type"), created_at=_now())
    store.save_safe(safe)
    return safe


def add_note(store: CapTableStore, company_id: str, investor_id: str, principal: float, interest_rate: float = 0.0,
             issue_date: str = "", maturity_date: str = "", cap: float | None = None, discount: float | None = None) -> ConvertibleNote:
    get_company(store, company_id)
    get_stakeholder(store, company_id, investor_id)
    _positive(principal, "principal")
    _positive(interest_rate, "interest rate", allow_zero=True)
    if discount is not None and not 0 <= discount < 1:
        raise CapTableError(f"discount is a fraction between 0 and 1 (0.2 for 20%), not {discount!r}")
    note = ConvertibleNote(id=new_id(), company_id=company_id, investor_id=investor_id, principal=principal,
                           interest_rate=interest_rate, issue_date=_date(issue_date, "issue date"),
                           maturity_date=_date(maturity_date, "maturity date", default_today=False),
                           conversion_cap=cap if cap and cap > 0 else None, conversion_discount=discount or None, created_at=_now())
    store.save_note(note)
    return note


def add_valuation(store: CapTableStore, company_id: str, fmv_per_share: float, valuation_date: str = "",
                  provider: str = "", methodology: str = "") -> Valuation:
    get_company(store, company_id)
    _positive(fmv_per_share, "fair market value per share")
    valuation = Valuation(id=new_id(), company_id=company_id, date=_date(valuation_date, "valuation date"),
                          fmv_per_share=fmv_per_share, provider=(provider or "").strip(), methodology=(methodology or "").strip(),
                          created_at=_now())
    store.save_valuation(valuation)
    return valuation
