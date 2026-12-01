"""Data models for yoraito-captable."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional


class StakeholderType(str, Enum):
    FOUNDER = "founder"
    INVESTOR = "investor"
    EMPLOYEE = "employee"
    ADVISOR = "advisor"
    BOARD = "board"


class ShareClassType(str, Enum):
    COMMON = "common"
    PREFERRED = "preferred"
    OPTION = "option"
    WARRANT = "warrant"
    RSU = "rsu"
    RSA = "rsa"


class GrantType(str, Enum):
    ISO = "iso"           # Incentive Stock Option
    NSO = "nso"           # Non-Qualified Stock Option
    RSU = "rsu"           # Restricted Stock Unit
    RSA = "rsa"           # Restricted Stock Award
    SAR = "sar"           # Stock Appreciation Right
    CBU = "cbu"           # Cash-Based Unit


class GrantStatus(str, Enum):
    ACTIVE = "active"
    EXERCISED = "exercised"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class VestingType(str, Enum):
    CLIFF = "cliff"       # cliff then linear
    LINEAR = "linear"     # no cliff
    MILESTONE = "milestone"  # milestone-based
    CUSTOM = "custom"     # custom schedule


class SAFEType(str, Enum):
    PRE_MONEY = "pre_money"
    POST_MONEY = "post_money"


class SAFEStatus(str, Enum):
    OUTSTANDING = "outstanding"
    CONVERTED = "converted"
    CANCELLED = "cancelled"


class NoteStatus(str, Enum):
    OUTSTANDING = "outstanding"
    CONVERTED = "converted"
    REPAID = "repaid"


class TransactionKind(str, Enum):
    EXERCISE = "exercise"        # options become shares at the exercise price
    CANCEL = "cancel"            # grant or issued shares cancelled; plan shares return to the pool
    EXPIRE = "expire"            # unexercised options lapse; plan shares return to the pool
    REPURCHASE = "repurchase"    # the company buys back issued shares
    TRANSFER = "transfer"        # issued shares move to another stakeholder


@dataclass
class Company:
    id: str
    name: str
    incorporation_date: str = ""
    jurisdiction: str = "US"
    created_at: str = ""


ANTI_DILUTION = {
    "none": "None",
    "broad_weighted_average": "Broad-based weighted average",
    "narrow_weighted_average": "Narrow-based weighted average",
    "full_ratchet": "Full ratchet",
}


def anti_dilution_key(value: str | None) -> str:
    """The ANTI_DILUTION key for a provision as written ("Broad-based weighted average", "full ratchet",
    "weighted_average"), or ValueError."""
    key = (value or "none").strip().lower().replace("-based", "").replace("-", "_").replace(" ", "_")
    key = {"weighted_average": "broad_weighted_average", "broad": "broad_weighted_average", "narrow": "narrow_weighted_average",
           "broad_weighted_average": "broad_weighted_average", "narrow_weighted_average": "narrow_weighted_average",
           "full_ratchet": "full_ratchet", "ratchet": "full_ratchet", "none": "none", "": "none"}.get(key, key)
    if key not in ANTI_DILUTION:
        raise ValueError(f"anti-dilution is one of {', '.join(ANTI_DILUTION)}, not {value!r}")
    return key


@dataclass
class HolderTerms:
    """What protects one stakeholder from dilution, from their investment or side-letter terms. Without terms (or all
    defaults) a holder dilutes like everyone else, pro rata to what they hold.

    * ``pro_rata``: may buy their percentage of a new round, keeping their stake (they pay the round price).
    * ``anti_dilution``: in a down round (a round priced below what they paid for their preferred), their preferred
      converts into more common: full ratchet, or broad- or narrow-based weighted average.
    * ``fixed_percentage``: kept at this percentage of the fully diluted shares by top-up shares, until the company
      has raised ``fixed_until_raised`` in all (0: no limit). Accelerator and some early deals.
    * ``lock_up_until``: may not sell before this date (YYYY-MM-DD). Shown, not used in the calculation.
    """
    id: str                        # the stakeholder's id: one set of terms each
    company_id: str
    stakeholder_id: str
    pro_rata: bool = False
    anti_dilution: str = "none"
    fixed_percentage: float = 0.0
    fixed_until_raised: float = 0.0
    lock_up_until: str = ""
    note: str = ""                 # where the terms come from, e.g. "Series Seed SPA, s.4"
    created_at: str = ""

    @property
    def protected(self) -> bool:
        return self.pro_rata or self.anti_dilution != "none" or self.fixed_percentage > 0


@dataclass
class Stakeholder:
    id: str
    company_id: str
    name: str
    email: str = ""
    type: StakeholderType = StakeholderType.EMPLOYEE
    entity_id: str | None = None  # for investors that are entities
    created_at: str = ""


@dataclass
class ShareClass:
    id: str
    company_id: str
    name: str
    type: ShareClassType = ShareClassType.COMMON
    par_value: float = 0.0001
    liquidation_pref: float = 1.0  # multiple (1x, 2x, etc.)
    issue_price: float = 0.0       # original issue price per share; preference = shares x issue_price x liquidation_pref
    conversion_ratio: float = 1.0
    dividend_rate: float = 0.0
    voting_rights: bool = True
    # The series' price-based anti-dilution provision (its charter terms): none, broad_weighted_average,
    # narrow_weighted_average or full_ratchet (see ANTI_DILUTION). Preferred only. "weighted_average", the value
    # this field used to document, reads as broad-based, the usual one.
    anti_dilution: str = "none"
    created_at: str = ""
    authorized_shares: int = 0     # shares the charter authorizes for the class; 0 when not recorded


@dataclass
class VestingSchedule:
    id: str
    type: VestingType = VestingType.CLIFF
    cliff_months: int = 12
    vesting_months: int = 48
    milestone_description: str = ""
    custom_schedule: list[dict] = field(default_factory=list)  # [{month: int, percentage: float}]


@dataclass
class EquityGrant:
    id: str
    company_id: str
    stakeholder_id: str
    share_class_id: str
    grant_type: GrantType = GrantType.ISO
    quantity: int = 0
    grant_date: str = ""
    exercise_price: float = 0.0
    vesting_schedule_id: str | None = None
    vesting_start: str = ""
    status: GrantStatus = GrantStatus.ACTIVE
    expiration_date: str = ""
    source_document: str = ""
    board_approval_date: str = ""
    election_83b: bool = False
    created_at: str = ""
    plan_id: str | None = None     # the equity plan (option pool) the grant is drawn from
    accepted_date: str = ""        # when the holder accepted (signed) the grant
    board_consent_document: str = ""   # stored file names in the cap table's documents folder
    agreement_document: str = ""


@dataclass
class SAFE:
    id: str
    company_id: str
    investor_id: str
    amount: float = 0.0
    cap: float | None = None
    discount: float | None = None
    date: str = ""
    type: SAFEType = SAFEType.POST_MONEY
    mfn: bool = False
    status: SAFEStatus = SAFEStatus.OUTSTANDING
    source_document: str = ""
    created_at: str = ""


@dataclass
class ConvertibleNote:
    id: str
    company_id: str
    investor_id: str
    principal: float = 0.0
    interest_rate: float = 0.0     # simple annual interest, 0.08 for 8%
    issue_date: str = ""           # interest accrues from this date (YYYY-MM-DD)
    maturity_date: str = ""
    conversion_cap: float | None = None
    conversion_discount: float | None = None
    status: NoteStatus = NoteStatus.OUTSTANDING
    source_document: str = ""
    created_at: str = ""


@dataclass
class EquityPlan:
    """An equity incentive plan: the option pool grants are drawn from."""
    id: str
    company_id: str
    name: str
    authorized_shares: int = 0
    share_class_id: str = ""       # the class issued when options are exercised (usually Common)
    board_approval_date: str = ""
    created_at: str = ""


@dataclass
class FinancingRound:
    """A priced round that groups the stock issued in it."""
    id: str
    company_id: str
    name: str
    close_date: str = ""
    price_per_share: float = 0.0
    pre_money: float = 0.0
    share_class_id: str = ""
    created_at: str = ""


@dataclass
class StockIssuance:
    """Shares issued outright (founder stock, a round's preferred), with the price paid and the certificate."""
    id: str
    company_id: str
    stakeholder_id: str
    share_class_id: str
    quantity: int = 0
    price_per_share: float = 0.0
    issue_date: str = ""
    certificate: str = ""
    round_id: str = ""
    board_approval_date: str = ""
    created_at: str = ""


@dataclass
class Transaction:
    """A change to a grant or an issuance on a date: exercise, cancel, expire, repurchase or transfer.

    ``security_id`` is a grant id (exercise, cancel, expire, repurchase of restricted stock) or an issuance id
    (cancel, repurchase, transfer). Transfers and repurchases of an issuance take the shares from
    ``from_stakeholder_id`` (the original holder when empty)."""
    id: str
    company_id: str
    kind: TransactionKind
    security_id: str
    quantity: int = 0
    date: str = ""
    price_per_share: float = 0.0
    from_stakeholder_id: str = ""
    to_stakeholder_id: str = ""
    note: str = ""
    created_at: str = ""


@dataclass
class Valuation:
    id: str
    company_id: str
    date: str = ""
    fmv_per_share: float = 0.0
    provider: str = ""
    methodology: str = ""
    type: str = "409a"  # 409a, fair_market, etc.
    created_at: str = ""
    # What the report valued, so a change in the price per share can be told apart: the company's value moving, or
    # the number of shares. 0 when not recorded.
    shares_valued: int = 0       # fully diluted shares the report divided by
    equity_value: float = 0.0    # the value of all the company's equity the report concluded


@dataclass
class Scenario:
    id: str
    company_id: str
    name: str
    description: str = ""
    parameters: dict = field(default_factory=dict)
    results: dict = field(default_factory=dict)
    created_at: str = ""


@dataclass
class VestedShares:
    """Calculated vested shares for a grant at a given date."""
    grant_id: str
    as_of_date: str
    vested: int = 0
    unvested: int = 0
    exercised: int = 0
    remaining: int = 0


@dataclass
class OwnershipSummary:
    """Ownership summary at a given point in time."""
    company_id: str
    as_of_date: str
    total_shares: int = 0
    fully_diluted_shares: int = 0
    stakeholders: list[dict] = field(default_factory=list)  # [{name, type, shares, percentage, fully_diluted_pct}]
