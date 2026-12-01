"""Writes and look-ups shared by the CLI, the web app and the MCP server.

Every write checks that what it refers to exists in the same company (a grant to a stakeholder of another company, or
to one that does not exist, used to be saved as given), and names are unique within a company, compared without case
or surrounding spaces. A refused write raises :class:`CapTableError` with a message a person can act on.
"""

from __future__ import annotations

import math
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from .models import (
    SAFE, Company, ConvertibleNote, EquityGrant, EquityPlan, FinancingRound, GrantStatus, GrantType, SAFEType, ShareClass,
    ShareClassType, Stakeholder, StakeholderType, StockIssuance, Transaction, TransactionKind, Valuation, VestingSchedule,
)
from .records import load_company, to_record, vesting_preset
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


def _is_date(value) -> bool:
    try:
        parse_date(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _choice(enum: type, value: str, label: str):
    try:
        return enum((value or "").strip().lower())
    except ValueError:
        raise CapTableError(f"{label} must be one of {', '.join(member.value for member in enum)}, not {value!r}") from None


def _positive(value: float | int, label: str, allow_zero: bool = False) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise CapTableError(f"{label} must be a number, not {value!r}")
    if value is None or value < 0 or (value == 0 and not allow_zero):
        raise CapTableError(f"{label} must be {'zero or more' if allow_zero else 'more than zero'}, not {value!r}")


# ---- look-ups -------------------------------------------------------------------------------------------------------

def _amount(value: float | int | None, label: str, allow_zero: bool = False) -> float | None:
    """A money amount (not a per-share price) to 4 decimal places, read as the Decimal it was written as
    (yoraito-core's money parsing). Stored as DOUBLE, which holds 4 decimal places exactly below $100 billion."""
    if value is None:
        return None
    from yoraito_core.money import parse_json_amount
    try:
        amount = parse_json_amount(value)
    except ValueError:
        raise CapTableError(f"{label} must be an amount, not {value!r}") from None
    if amount < 0 or (amount == 0 and not allow_zero):
        raise CapTableError(f"{label} must be {'zero or more' if allow_zero else 'more than zero'}, not {value!r}")
    if abs(amount) >= Decimal("1e11"):
        raise CapTableError(f"{label} {value!r} is too large to store exactly")
    return float(amount)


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


def get_plan(store: CapTableStore, company_id: str, plan_id: str) -> EquityPlan:
    row = next((row for row in store.get_plans(company_id) if row["id"] == plan_id), None)
    if row is None:
        raise CapTableError(f"no equity plan {plan_id!r} in company {company_id!r}; `yoraito-captable plan list {company_id}` shows them")
    return to_record(EquityPlan, row)


def get_round(store: CapTableStore, company_id: str, round_id: str) -> FinancingRound:
    row = next((row for row in store.get_rounds(company_id) if row["id"] == round_id), None)
    if row is None:
        raise CapTableError(f"no round {round_id!r} in company {company_id!r}; `yoraito-captable round list {company_id}` shows them")
    return to_record(FinancingRound, row)


def get_issuance(store: CapTableStore, issuance_id: str) -> StockIssuance:
    row = next((row for row in store.get_issuances() if row["id"] == issuance_id), None)
    if row is None:
        raise CapTableError(f"no stock issuance with id {issuance_id!r}")
    return to_record(StockIssuance, row)


def listing(store: CapTableStore, what: str, company_id: str | None = None) -> list[dict[str, Any]]:
    """Rows of one kind: companies, stakeholders, share-classes, grants, safes, notes, valuations, plans, rounds,
    issuances or transactions."""
    readers = {
        "companies": lambda: store.get_companies(),
        "stakeholders": lambda: store.get_stakeholders(company_id),
        "share-classes": lambda: store.get_share_classes(company_id),
        "grants": lambda: store.get_grants(company_id),
        "safes": lambda: store.get_safes(company_id),
        "notes": lambda: store.get_notes(company_id),
        "valuations": lambda: store.get_valuations(company_id),
        "plans": lambda: [{**row, **pool(store, company_id, row["id"])} for row in store.get_plans(company_id)],
        "rounds": lambda: store.get_rounds(company_id),
        "issuances": lambda: store.get_issuances(company_id),
        "transactions": lambda: store.get_transactions(company_id),
    }
    if what not in readers:
        raise CapTableError(f"cannot list {what!r}; choose one of {', '.join(readers)}")
    if what != "companies":
        if not company_id:
            raise CapTableError(f"listing {what} needs a company id")
        get_company(store, company_id)
    return readers[what]()


# ---- writes ---------------------------------------------------------------------------------------------------------

# The compliance checks (409A, the ISO $100,000 limit, Rule 701, Form 3921), the instruments (ISOs, NSOs) and the
# amounts (US dollars) are US rules. Other countries come when their rules and currency are mapped, not before:
# a company set to India would still be shown ISOs, the IRS and dollars.
SUPPORTED_JURISDICTIONS = {"US": "United States"}
_JURISDICTION_NAMES = {"US": "US", "USA": "US", "UNITED STATES": "US", "UNITED STATES OF AMERICA": "US"}
UNSUPPORTED_JURISDICTION = ("Only US companies are supported for now: the compliance checks (409A, ISO limits, Rule 701, "
                            "Form 3921) and the amounts in US dollars follow US rules.")


def supported_jurisdiction(jurisdiction: str) -> str:
    """The jurisdiction code for a supported country (``US``), or CapTableError."""
    code = _JURISDICTION_NAMES.get(" ".join((jurisdiction or "US").split()).upper())
    if code not in SUPPORTED_JURISDICTIONS:
        raise CapTableError(f"{UNSUPPORTED_JURISDICTION} {jurisdiction!r} is not one yet.")
    return code


def create_company(store: CapTableStore, name: str, incorporation_date: str = "", jurisdiction: str = "US") -> Company:
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a company needs a name")
    jurisdiction = supported_jurisdiction(jurisdiction)
    if any(_key(row["name"]) == _key(name) for row in store.get_companies()):
        raise CapTableError(f"a company named {name!r} already exists")
    company = Company(id=new_id(), name=name, incorporation_date=_date(incorporation_date, "incorporation date", default_today=False),
                      jurisdiction=jurisdiction, created_at=_now())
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


def _class_anti_dilution(value: str | None, class_type: ShareClassType) -> str:
    from .models import anti_dilution_key
    try:
        key = anti_dilution_key(value)
    except ValueError as error:
        raise CapTableError(str(error)) from None
    if key != "none" and class_type != ShareClassType.PREFERRED:
        raise CapTableError("anti-dilution is a term of preferred stock; this class is not preferred")
    return key


def add_share_class(store: CapTableStore, company_id: str, name: str, type: str = "common", par_value: float = 0.0001,
                    issue_price: float = 0.0, liquidation_pref: float = 1.0, conversion_ratio: float = 1.0,
                    authorized_shares: int = 0, anti_dilution: str = "none") -> ShareClass:
    """A share class. For preferred, ``anti_dilution`` is the series' price-based provision from its charter terms
    (none, broad_weighted_average, narrow_weighted_average or full_ratchet), tested against its issue price."""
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
    _positive(authorized_shares, "authorized shares", allow_zero=True)
    share_class = ShareClass(id=new_id(), company_id=company_id, name=name, type=_choice(ShareClassType, type, "share class type"),
                             par_value=par_value, issue_price=issue_price, liquidation_pref=liquidation_pref,
                             conversion_ratio=conversion_ratio, created_at=_now(), authorized_shares=int(authorized_shares or 0))
    share_class.anti_dilution = _class_anti_dilution(anti_dilution, share_class.type)
    store.save_share_class(share_class)
    return share_class


def issue_grant(store: CapTableStore, company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                grant_type: str = "iso", grant_date: str = "", exercise_price: float = 0.0, vesting: str = "4y1c",
                cliff_months: int = 12, vesting_months: int = 48, vesting_start: str = "",
                board_approval_date: str = "", expiration_date: str = "", plan_id: str = "") -> EquityGrant:
    get_company(store, company_id)
    get_stakeholder(store, company_id, stakeholder_id)
    get_share_class(store, company_id, share_class_id)
    _positive(quantity, "quantity")
    if plan_id:
        plan = get_plan(store, company_id, plan_id)
        available = pool(store, company_id, plan_id)["available"]
        if quantity > available:
            raise CapTableError(f"plan {plan.name!r} has {available:,} shares available and this grant needs {int(quantity):,}; "
                                "increase the plan's authorized shares first")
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
                        expiration_date=_date(expiration_date, "expiration date", default_today=False), created_at=_now(),
                        plan_id=plan_id or None)
    store.save_grant(grant)
    return grant


def add_safe(store: CapTableStore, company_id: str, investor_id: str, amount: float, cap: float | None = None,
             discount: float | None = None, safe_date: str = "", type: str = "post_money") -> SAFE:
    get_company(store, company_id)
    get_stakeholder(store, company_id, investor_id)
    amount = _amount(amount, "SAFE amount")
    if cap is not None and cap <= 0:
        cap = None
    cap = _amount(cap, "valuation cap")
    if discount is not None:
        _positive(discount, "discount", allow_zero=True)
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
    principal = _amount(principal, "principal")
    _positive(interest_rate, "interest rate", allow_zero=True)
    cap = _amount(cap, "conversion cap") if cap and cap > 0 else None
    if discount is not None:
        _positive(discount, "discount", allow_zero=True)
    if discount is not None and not 0 <= discount < 1:
        raise CapTableError(f"discount is a fraction between 0 and 1 (0.2 for 20%), not {discount!r}")
    note = ConvertibleNote(id=new_id(), company_id=company_id, investor_id=investor_id, principal=principal,
                           interest_rate=interest_rate, issue_date=_date(issue_date, "issue date"),
                           maturity_date=_date(maturity_date, "maturity date", default_today=False),
                           conversion_cap=cap if cap and cap > 0 else None, conversion_discount=discount or None, created_at=_now())
    store.save_note(note)
    return note


def add_valuation(store: CapTableStore, company_id: str, fmv_per_share: float, valuation_date: str = "",
                  provider: str = "", methodology: str = "", shares_valued: int = 0, equity_value: float = 0.0) -> Valuation:
    """A 409A. ``shares_valued`` (the fully diluted shares the report divided by) and ``equity_value`` (the value it
    concluded for all the company's equity) are optional; with them a change in FMV can be told apart into the
    company's value moving and the number of shares changing."""
    get_company(store, company_id)
    _positive(fmv_per_share, "fair market value per share")
    _positive(shares_valued or 0, "shares valued", allow_zero=True)
    _positive(equity_value or 0, "equity value", allow_zero=True)
    valuation = Valuation(id=new_id(), company_id=company_id, date=_date(valuation_date, "valuation date"),
                          fmv_per_share=fmv_per_share, provider=(provider or "").strip(), methodology=(methodology or "").strip(),
                          created_at=_now(), shares_valued=int(shares_valued or 0), equity_value=float(equity_value or 0))
    store.save_valuation(valuation)
    return valuation


def save_scenario(store: CapTableStore, company_id: str, name: str, investment: float, pre_money: float,
                  pool_percent: float = 0.0, exit_value: float = 0.0, description: str = ""):
    """A named round to come back to: its inputs only; the result is worked out again from the live cap table."""
    from .models import Scenario
    get_company(store, company_id)
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a scenario needs a name")
    _positive(investment, "investment")
    _positive(pre_money, "pre-money valuation")
    _positive(pool_percent, "pool percentage", allow_zero=True)
    _positive(exit_value, "exit value", allow_zero=True)
    existing = next((row for row in store.get_scenarios(company_id) if _key(row["name"]) == _key(name)), None)
    scenario = Scenario(id=existing["id"] if existing else new_id(), company_id=company_id, name=name, description=description,
                        parameters={"investment": investment, "pre_money": pre_money, "pool_percent": pool_percent,
                                    "exit_value": exit_value}, created_at=_now())
    store.save_scenario(scenario)
    return scenario


# ---- plans, rounds, stock issuances ----------------------------------------------------------------------------------

def add_plan(store: CapTableStore, company_id: str, name: str, authorized_shares: int, share_class_id: str = "",
             board_approval_date: str = "") -> EquityPlan:
    """An equity plan with its authorized pool; grants drawn from it (``plan_id``) cannot exceed what is left."""
    get_company(store, company_id)
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("an equity plan needs a name")
    if any(_key(row["name"]) == _key(name) for row in store.get_plans(company_id)):
        raise CapTableError(f"an equity plan named {name!r} already exists in this company")
    _positive(authorized_shares, "authorized shares")
    if share_class_id:
        get_share_class(store, company_id, share_class_id)
    plan = EquityPlan(id=new_id(), company_id=company_id, name=name, authorized_shares=int(authorized_shares),
                      share_class_id=share_class_id or "",
                      board_approval_date=_date(board_approval_date, "board approval date", default_today=False), created_at=_now())
    store.save_plan(plan)
    return plan


def pool(store: CapTableStore, company_id: str, plan_id: str, as_of: str = "") -> dict:
    """A plan's authorized, granted, exercised, returned and available shares."""
    from .ownership import pool_usage, positions
    plan = get_plan(store, company_id, plan_id)
    records = load_company(store, company_id)
    when = parse_date(as_of) if as_of else date.max
    moves, _ = positions(records.grants, records.issuances, records.transactions, when)
    return pool_usage([plan], records.grants, moves, when)[0]


def add_round(store: CapTableStore, company_id: str, name: str, close_date: str = "", price_per_share: float = 0.0,
              pre_money: float = 0.0, share_class_id: str = "") -> FinancingRound:
    get_company(store, company_id)
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError("a round needs a name")
    if any(_key(row["name"]) == _key(name) for row in store.get_rounds(company_id)):
        raise CapTableError(f"a round named {name!r} already exists in this company")
    _positive(price_per_share, "price per share", allow_zero=True)
    pre_money = _amount(pre_money, "pre-money valuation", allow_zero=True)
    if share_class_id:
        get_share_class(store, company_id, share_class_id)
    round_ = FinancingRound(id=new_id(), company_id=company_id, name=name, close_date=_date(close_date, "close date"),
                            price_per_share=price_per_share, pre_money=pre_money, share_class_id=share_class_id or "",
                            created_at=_now())
    store.save_round(round_)
    return round_


def issue_shares(store: CapTableStore, company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                 price_per_share: float = 0.0, issue_date: str = "", certificate: str = "", round_id: str = "",
                 board_approval_date: str = "") -> StockIssuance:
    """Stock issued outright (founder stock, a round's preferred), with the price paid and the certificate number.
    In a round, the price defaults to the round's price."""
    get_company(store, company_id)
    get_stakeholder(store, company_id, stakeholder_id)
    share_class = get_share_class(store, company_id, share_class_id)
    if share_class.type in (ShareClassType.OPTION, ShareClassType.WARRANT, ShareClassType.RSU):
        raise CapTableError(f"{share_class.name!r} is a {share_class.type.value} class; issue stock in a common or preferred "
                            "class, or use `grant issue` for options and units")
    _positive(quantity, "quantity")
    _positive(price_per_share, "price per share", allow_zero=True)
    round_ = get_round(store, company_id, round_id) if round_id else None
    certificate = (certificate or "").strip()
    if certificate and any(_key(row["certificate"] or "") == _key(certificate) for row in store.get_issuances(company_id)):
        raise CapTableError(f"certificate {certificate!r} is already used in this company")
    issued = _date(issue_date, "issue date") if issue_date or not round_ else round_.close_date
    issuance = StockIssuance(id=new_id(), company_id=company_id, stakeholder_id=stakeholder_id, share_class_id=share_class_id,
                             quantity=int(quantity), price_per_share=price_per_share or (round_.price_per_share if round_ else 0.0),
                             issue_date=issued, certificate=certificate, round_id=round_id or "",
                             board_approval_date=_date(board_approval_date, "board approval date", default_today=False),
                             created_at=_now())
    store.save_issuance(issuance)
    return issuance


# ---- transactions -----------------------------------------------------------------------------------------------------

def _security(store: CapTableStore, security_id: str) -> tuple[str, Any]:
    row = next((row for row in store.get_grants() if row["id"] == security_id), None)
    if row is not None:
        return "grant", to_record(EquityGrant, row)
    row = next((row for row in store.get_issuances() if row["id"] == security_id), None)
    if row is not None:
        return "issuance", to_record(StockIssuance, row)
    raise CapTableError(f"no grant or stock issuance with id {security_id!r}")


def _state(store: CapTableStore, company_id: str, when: date):
    from .ownership import positions
    records = load_company(store, company_id)
    return records, positions(records.grants, records.issuances, records.transactions, when)


def _vested(store: CapTableStore, grant: EquityGrant, on: str) -> int:
    from .vesting import calculate_vested
    rows = store.get_vesting_schedules([grant.vesting_schedule_id]) if grant.vesting_schedule_id else []
    schedule = to_record(VestingSchedule, rows[0]) if rows else None
    return calculate_vested(grant, schedule, on).vested


def _record(store: CapTableStore, company_id: str, kind: TransactionKind, security_id: str, quantity: int, on: str,
            price: float = 0.0, source: str = "", to: str = "", note: str = "") -> Transaction:
    transaction = Transaction(id=new_id(), company_id=company_id, kind=kind, security_id=security_id, quantity=int(quantity),
                              date=on, price_per_share=price, from_stakeholder_id=source, to_stakeholder_id=to,
                              note=(note or "").strip(), created_at=_now())
    store.save_transaction(transaction)
    return transaction


def _check_not_before(on: str, start: str, what: str) -> None:
    if start and on < start:
        raise CapTableError(f"the date {on} is before the {what} ({start})")


def _left_on(store, company_id, grant: EquityGrant, on: str) -> tuple[dict, dict]:
    """A grant's exercised, cancelled and repurchased quantities on ``on`` and with every recorded transaction (a
    new transaction must fit both, so a back-dated one cannot undo a later one)."""
    _, (at_date, _) = _state(store, company_id, parse_date(on))
    _, (latest, _) = _state(store, company_id, date.max)
    return at_date[grant.id], latest[grant.id]


def exercise(store: CapTableStore, grant_id: str, quantity: int, on: str = "", note: str = "") -> Transaction:
    """Exercise vested options: they become issued shares at the grant's exercise price."""
    kind, grant = _security(store, grant_id)
    if kind != "grant" or grant.grant_type not in (GrantType.ISO, GrantType.NSO):
        raise CapTableError("only ISO and NSO option grants can be exercised")
    if grant.status != GrantStatus.ACTIVE:
        raise CapTableError(f"grant {grant.id} is {grant.status.value}, not active")
    _positive(quantity, "quantity")
    on = _date(on, "exercise date")
    _check_not_before(on, grant.grant_date, "grant date")
    if grant.expiration_date and on > grant.expiration_date:
        raise CapTableError(f"grant {grant.id} expired on {grant.expiration_date}")
    at_date, latest = _left_on(store, grant.company_id, grant, on)
    vested = min(_vested(store, grant, on), grant.quantity - at_date["cancelled"])
    exercisable = min(vested - at_date["exercised"], grant.quantity - latest["cancelled"] - latest["exercised"])
    if quantity > exercisable:
        raise CapTableError(f"{max(exercisable, 0):,} options of grant {grant.id} can be exercised on {on} "
                            f"({vested:,} vested, {at_date['exercised']:,} already exercised); asked for {int(quantity):,}")
    return _record(store, grant.company_id, TransactionKind.EXERCISE, grant.id, quantity, on, grant.exercise_price, note=note)


def cancel(store: CapTableStore, security_id: str, quantity: int = 0, on: str = "", note: str = "",
           expire: bool = False, from_stakeholder_id: str = "") -> Transaction:
    """Cancel what is left of a grant (quantity 0 means all of it), or cancel issued shares. Plan shares return to
    the pool. ``expire`` records unexercised options lapsing instead of a cancellation."""
    kind, security = _security(store, security_id)
    on = _date(on, "cancellation date")
    if kind == "grant":
        grant = security
        if grant.status != GrantStatus.ACTIVE:
            raise CapTableError(f"grant {grant.id} is {grant.status.value}, not active")
        _check_not_before(on, grant.grant_date, "grant date")
        at_date, latest = _left_on(store, grant.company_id, grant, on)
        left = min(grant.quantity - sum(at_date.values()), grant.quantity - sum(latest.values()))
        quantity = quantity or left
        _positive(quantity, "quantity")
        if quantity > left:
            raise CapTableError(f"grant {grant.id} has {max(left, 0):,} left to cancel; asked for {int(quantity):,}")
        if expire and grant.grant_type not in (GrantType.ISO, GrantType.NSO, GrantType.SAR):
            raise CapTableError("only options and SARs expire; cancel other grants instead")
        return _record(store, grant.company_id, TransactionKind.EXPIRE if expire else TransactionKind.CANCEL, grant.id,
                       quantity, on, note=note)
    if expire:
        raise CapTableError("issued shares do not expire; cancel or repurchase them")
    return _move_shares(store, security, TransactionKind.CANCEL, quantity, on, 0.0, from_stakeholder_id, "", note)


def repurchase(store: CapTableStore, security_id: str, quantity: int, price_per_share: float = 0.0, on: str = "",
               from_stakeholder_id: str = "", note: str = "") -> Transaction:
    """The company buys back issued shares: restricted stock (an RSA grant) or shares of a stock issuance."""
    kind, security = _security(store, security_id)
    _positive(quantity, "quantity")
    _positive(price_per_share, "price per share", allow_zero=True)
    on = _date(on, "repurchase date")
    if kind == "grant":
        grant = security
        if grant.grant_type != GrantType.RSA:
            raise CapTableError("only restricted stock (RSA) grants can be repurchased; cancel options and units instead")
        _check_not_before(on, grant.grant_date, "grant date")
        at_date, latest = _left_on(store, grant.company_id, grant, on)
        held = min(grant.quantity - at_date["cancelled"] - at_date["repurchased"],
                   grant.quantity - latest["cancelled"] - latest["repurchased"])
        if quantity > held:
            raise CapTableError(f"grant {grant.id} has {max(held, 0):,} shares to repurchase; asked for {int(quantity):,}")
        return _record(store, grant.company_id, TransactionKind.REPURCHASE, grant.id, quantity, on, price_per_share, note=note)
    return _move_shares(store, security, TransactionKind.REPURCHASE, quantity, on, price_per_share, from_stakeholder_id, "", note)


def transfer(store: CapTableStore, issuance_id: str, to_stakeholder_id: str, quantity: int, on: str = "",
             price_per_share: float = 0.0, from_stakeholder_id: str = "", note: str = "") -> Transaction:
    """Move issued shares of a stock issuance to another stakeholder of the same company."""
    kind, issuance = _security(store, issuance_id)
    if kind != "issuance":
        raise CapTableError("only issued stock can be transferred; grants stay with the person they were granted to")
    get_stakeholder(store, issuance.company_id, to_stakeholder_id)
    _positive(quantity, "quantity")
    _positive(price_per_share, "price per share", allow_zero=True)
    return _move_shares(store, issuance, TransactionKind.TRANSFER, quantity, _date(on, "transfer date"), price_per_share,
                        from_stakeholder_id, to_stakeholder_id, note)


def _move_shares(store: CapTableStore, issuance: StockIssuance, kind: TransactionKind, quantity: int, on: str, price: float,
                 from_stakeholder_id: str, to_stakeholder_id: str, note: str) -> Transaction:
    source = from_stakeholder_id or issuance.stakeholder_id
    get_stakeholder(store, issuance.company_id, source)
    if to_stakeholder_id and to_stakeholder_id == source:
        raise CapTableError("a transfer needs a different stakeholder to receive the shares")
    _check_not_before(on, issuance.issue_date, "issue date")
    _, (_, at_date) = _state(store, issuance.company_id, parse_date(on))
    _, (_, latest) = _state(store, issuance.company_id, date.max)
    held = min(at_date.get(issuance.id, {}).get(source, 0), latest.get(issuance.id, {}).get(source, 0))
    quantity = quantity or held
    _positive(quantity, "quantity")
    if quantity > held:
        raise CapTableError(f"stakeholder {source} holds {max(held, 0):,} shares of issuance {issuance.id} on {on}; "
                            f"asked for {int(quantity):,}")
    return _record(store, issuance.company_id, kind, issuance.id, quantity, on, price, source, to_stakeholder_id, note)


# ---- corrections: edit and delete -------------------------------------------------------------------------------------
# A mistake is fixed in place, through the same checks as an add, and the change log keeps the record as it was
# saved each time. Issued securities are not edited: a wrong grant or issuance with nothing recorded against it can be
# deleted (it was entered by mistake); anything else is corrected with a transaction (cancel, repurchase, transfer).

KINDS = {
    "stakeholders": ("stakeholders", "stakeholder", Stakeholder),
    "share-classes": ("share_classes", "share_class", ShareClass),
    "plans": ("equity_plans", "plan", EquityPlan),
    "rounds": ("financing_rounds", "round", FinancingRound),
    "valuations": ("valuations", "valuation", Valuation),
    "grants": ("equity_grants", "grant", EquityGrant),
    "issuances": ("stock_issuances", "issuance", StockIssuance),
    "safes": ("safes", "safe", SAFE),
    "notes": ("convertible_notes", "note", ConvertibleNote),
}


def get_record(store: CapTableStore, what: str, record_id: str, company_id: str | None = None):
    if what not in KINDS:
        raise CapTableError(f"cannot change {what!r}; choose one of {', '.join(KINDS)}")
    table, label, cls = KINDS[what]
    rows = store.conn.execute(f"SELECT * FROM {table} WHERE id = ?", [record_id]).fetchall()
    cols = [d[0] for d in store.conn.description]
    if not rows or (company_id and dict(zip(cols, rows[0])).get("company_id") != company_id):
        raise CapTableError(f"no {label.replace('_', ' ')} {record_id!r}" + (f" in company {company_id!r}" if company_id else ""))
    return to_record(cls, dict(zip(cols, rows[0])))


def _unique(store: CapTableStore, rows: list[dict], name: str, record_id: str, label: str) -> str:
    name = " ".join((name or "").split())
    if not name:
        raise CapTableError(f"a {label} needs a name")
    if any(_key(row["name"]) == _key(name) and row["id"] != record_id for row in rows):
        raise CapTableError(f"a {label} named {name!r} already exists in this company")
    return name


def update_stakeholder(store: CapTableStore, stakeholder_id: str, name: str | None = None, type: str | None = None,
                       email: str | None = None, company_id: str | None = None) -> Stakeholder:
    s = get_record(store, "stakeholders", stakeholder_id, company_id)
    if name is not None:
        s.name = _unique(store, store.get_stakeholders(s.company_id), name, s.id, "stakeholder")
    if type is not None:
        s.type = _choice(StakeholderType, type, "stakeholder type")
    if email is not None:
        s.email = email.strip()
    store.save_stakeholder(s)
    return s


def update_share_class(store: CapTableStore, share_class_id: str, name: str | None = None, authorized_shares: int | None = None,
                       issue_price: float | None = None, liquidation_pref: float | None = None,
                       conversion_ratio: float | None = None, par_value: float | None = None,
                       company_id: str | None = None, anti_dilution: str | None = None) -> ShareClass:
    c = get_record(store, "share-classes", share_class_id, company_id)
    if anti_dilution is not None:
        c.anti_dilution = _class_anti_dilution(anti_dilution, c.type)
    if name is not None:
        c.name = _unique(store, store.get_share_classes(c.company_id), name, c.id, "share class")
    if authorized_shares is not None:
        _positive(authorized_shares, "authorized shares", allow_zero=True)
        issued = sum(r["quantity"] for r in store.get_issuances(c.company_id) if r["share_class_id"] == c.id)
        if authorized_shares and issued > authorized_shares:
            raise CapTableError(f"{issued:,} shares of {c.name} are issued, more than {int(authorized_shares):,}")
        c.authorized_shares = int(authorized_shares)
    for field, value, label, zero in (("issue_price", issue_price, "issue price", True), ("liquidation_pref", liquidation_pref,
                                      "liquidation preference", True), ("conversion_ratio", conversion_ratio, "conversion ratio", False),
                                      ("par_value", par_value, "par value", True)):
        if value is not None:
            _positive(value, label, allow_zero=zero)
            setattr(c, field, value)
    store.save_share_class(c)
    return c


def update_plan(store: CapTableStore, plan_id: str, name: str | None = None, authorized_shares: int | None = None,
                board_approval_date: str | None = None, company_id: str | None = None) -> EquityPlan:
    """Rename a plan, or change its authorized shares (an increase is a pool top-up); it cannot go below what is used."""
    p = get_record(store, "plans", plan_id, company_id)
    if name is not None:
        p.name = _unique(store, store.get_plans(p.company_id), name, p.id, "equity plan")
    if authorized_shares is not None:
        _positive(authorized_shares, "authorized shares")
        used = p.authorized_shares - pool(store, p.company_id, p.id)["available"]
        if authorized_shares < used:
            raise CapTableError(f"{used:,} shares of {p.name} are granted and not returned; it cannot authorize fewer")
        p.authorized_shares = int(authorized_shares)
    if board_approval_date is not None:
        p.board_approval_date = _date(board_approval_date, "board approval date", default_today=False)
    store.save_plan(p)
    return p


def update_round(store: CapTableStore, round_id: str, name: str | None = None, close_date: str | None = None,
                 price_per_share: float | None = None, pre_money: float | None = None, company_id: str | None = None) -> FinancingRound:
    r = get_record(store, "rounds", round_id, company_id)
    if name is not None:
        r.name = _unique(store, store.get_rounds(r.company_id), name, r.id, "round")
    if close_date is not None:
        r.close_date = _date(close_date, "close date")
    if price_per_share is not None:
        _positive(price_per_share, "price per share", allow_zero=True)
        r.price_per_share = price_per_share
    if pre_money is not None:
        r.pre_money = _amount(pre_money, "pre-money valuation", allow_zero=True)
    store.save_round(r)
    return r


def update_valuation(store: CapTableStore, valuation_id: str, fmv_per_share: float | None = None, valuation_date: str | None = None,
                     provider: str | None = None, methodology: str | None = None, company_id: str | None = None,
                     shares_valued: int | None = None, equity_value: float | None = None) -> Valuation:
    v = get_record(store, "valuations", valuation_id, company_id)
    if shares_valued is not None:
        _positive(shares_valued, "shares valued", allow_zero=True)
        v.shares_valued = int(shares_valued)
    if equity_value is not None:
        _positive(equity_value, "equity value", allow_zero=True)
        v.equity_value = float(equity_value)
    if fmv_per_share is not None:
        _positive(fmv_per_share, "fair market value per share")
        v.fmv_per_share = fmv_per_share
    if valuation_date is not None:
        v.date = _date(valuation_date, "valuation date")
    if provider is not None:
        v.provider = provider.strip()
    if methodology is not None:
        v.methodology = methodology.strip()
    store.save_valuation(v)
    return v


UPDATES = {"stakeholders": update_stakeholder, "share-classes": update_share_class, "plans": update_plan,
           "rounds": update_round, "valuations": update_valuation}


def _used_by(store: CapTableStore, what: str, record) -> str | None:
    """Why a record cannot be deleted, or None when nothing refers to it."""
    c = record.company_id
    txs = store.get_transactions(c)
    if what == "stakeholders":
        held = [kind for kind, rows, key in (("grants", store.get_grants(c), "stakeholder_id"), ("stock", store.get_issuances(c), "stakeholder_id"),
                                             ("SAFEs", store.get_safes(c), "investor_id"), ("notes", store.get_notes(c), "investor_id"))
                if any(r[key] == record.id for r in rows)]
        if any(record.id in (t["from_stakeholder_id"], t["to_stakeholder_id"]) for t in txs):
            held.append("transfers")
        return f"{record.name} has {', '.join(held)}; delete or cancel those first" if held else None
    if what == "share-classes":
        used = [kind for kind, rows in (("grants", store.get_grants(c)), ("stock", store.get_issuances(c)), ("plans", store.get_plans(c)),
                                        ("rounds", store.get_rounds(c))) if any(r.get("share_class_id") == record.id for r in rows)]
        return f"{record.name} is used by {', '.join(used)}" if used else None
    if what == "plans":
        return f"{record.name} has grants drawn from it" if any(r.get("plan_id") == record.id for r in store.get_grants(c)) else None
    if what == "rounds":
        return f"{record.name} has stock issued in it" if any(r.get("round_id") == record.id for r in store.get_issuances(c)) else None
    if what in ("grants", "issuances"):
        if any(t["security_id"] == record.id for t in txs):
            return "it has transactions recorded against it; record a cancellation or repurchase instead of deleting it"
    return None


def set_holder_terms(store: CapTableStore, company_id: str, stakeholder_id: str, pro_rata: bool | None = None,
                     anti_dilution: str | None = None, fixed_percentage: float | None = None,
                     fixed_until_raised: float | None = None, lock_up_until: str | None = None, note: str | None = None):
    """Set what protects a stakeholder from dilution (see models.HolderTerms). Fields left out keep their value."""
    from .models import ANTI_DILUTION, HolderTerms
    person = get_record(store, "stakeholders", stakeholder_id, company_id)
    current = next((row for row in store.get_holder_terms(person.company_id) if row["stakeholder_id"] == person.id), None)
    from .records import to_record
    terms = to_record(HolderTerms, current) if current else HolderTerms(id=person.id, company_id=person.company_id,
                                                                          stakeholder_id=person.id, created_at=_now())
    if pro_rata is not None:
        terms.pro_rata = pro_rata if isinstance(pro_rata, bool) else str(pro_rata).strip().lower() in ("1", "true", "yes", "on")
    if anti_dilution is not None:
        from .models import anti_dilution_key
        try:
            terms.anti_dilution = anti_dilution_key(anti_dilution)
        except ValueError as error:
            raise CapTableError(str(error)) from None
    if fixed_percentage is not None:
        if fixed_percentage < 0 or fixed_percentage >= 100:
            raise CapTableError(f"the fixed percentage is from 0 to under 100, not {fixed_percentage!r}")
        terms.fixed_percentage = float(fixed_percentage)
    if fixed_until_raised is not None:
        _positive(fixed_until_raised, "raised before the fixed percentage ends", allow_zero=True)
        terms.fixed_until_raised = float(fixed_until_raised)
    if lock_up_until is not None:
        terms.lock_up_until = _date(lock_up_until, "lock-up date", default_today=False) if lock_up_until.strip() else ""
    if note is not None:
        terms.note = note.strip()
    store.save_holder_terms(terms)
    return terms


def delete_record(store: CapTableStore, what: str, record_id: str, company_id: str | None = None):
    """Delete a record entered by mistake. Refused when anything refers to it, with what that is."""
    record = get_record(store, what, record_id, company_id)
    reason = _used_by(store, what, record)
    if reason:
        raise CapTableError(f"cannot delete: {reason}")
    table, label, _ = KINDS[what]
    store.delete(table, record.id, label, record.company_id, record)
    if what == "stakeholders":  # their terms go with them
        store.conn.execute("DELETE FROM holder_terms WHERE stakeholder_id = ?", [record.id])
    if what == "grants" and record.vesting_schedule_id:
        store.conn.execute("DELETE FROM vesting_schedules WHERE id = ?", [record.vesting_schedule_id])
    return record
