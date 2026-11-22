"""Money in Decimal where float error changes the answer (review item 21)."""

import pytest

from yoraito_captable import service
from yoraito_captable.dilution import Shareholder, waterfall_analysis
from yoraito_captable.models import SAFE, ConvertibleNote, EquityGrant, GrantType, SAFEType, Stakeholder, StakeholderType
from yoraito_captable.ownership import calculate_ownership, note_amount
from yoraito_captable.storage import CapTableStore
from datetime import date

PEOPLE = [Stakeholder(id="f", company_id="c", name="Founder", type=StakeholderType.FOUNDER),
          Stakeholder(id="i", company_id="c", name="Investor", type=StakeholderType.INVESTOR)]
FOUNDER = EquityGrant(id="g", company_id="c", stakeholder_id="f", share_class_id="", grant_type=GrantType.RSA,
                      quantity=10_000_000, grant_date="2025-01-01")


def test_a_discounted_safe_gets_every_share():
    # $100,000 at 20% off a $0.10 round: 100,000 / 0.08 = 1,250,000. In float the division gives 1,249,999.99...
    safe = SAFE(id="s", company_id="c", investor_id="i", amount=100_000, discount=0.2, type=SAFEType.PRE_MONEY, date="2025-06-01")
    result = calculate_ownership("c", PEOPLE, [], [FOUNDER], {}, [safe], [], [], "2026-01-01", round_price_per_share=0.1)
    entry = result["convertibles"][0]
    assert entry["shares"] == 1_250_000 and entry["conversion_price"] == 0.08


def test_note_interest_is_exact():
    # 8% simple interest for 365 days on $100,000 is $8,000.
    note = ConvertibleNote(id="n", company_id="c", investor_id="i", principal=100_000, interest_rate=0.08, issue_date="2025-01-01")
    assert note_amount(note, date(2026, 1, 1)) == (108_000.0, None)
    # 7% for 1,096 days (2024 is a leap year) on $0.10 is $0.1210191...; the amount is kept to 4 places, $0.1210.
    small = ConvertibleNote(id="m", company_id="c", investor_id="i", principal=0.1, interest_rate=0.07, issue_date="2023-01-01")
    assert note_amount(small, date(2026, 1, 1))[0] == 0.121


def test_waterfall_payouts_add_up_to_the_exit_to_the_cent():
    # Three equal holders of a $100 exit: $33.34, $33.33, $33.33 (each rounded on its own would pay out $99.99).
    holders = [Shareholder("A", 1), Shareholder("B", 1), Shareholder("C", 1)]
    paid = [row["proceeds"] for row in waterfall_analysis(100.0, holders)["distribution"]]
    assert paid == [33.34, 33.33, 33.33] and round(sum(paid), 2) == 100.0


def test_amounts_are_checked_and_kept_to_four_places():
    store = CapTableStore(source="test")
    try:
        company = service.create_company(store, "Ledger Co")
        investor = service.add_stakeholder(store, company.id, "Fund", "investor")
        with pytest.raises(service.CapTableError, match="SAFE amount must be an amount"):
            service.add_safe(store, company.id, investor.id, float("nan"))
        with pytest.raises(service.CapTableError, match="must be a number"):
            service.add_valuation(store, company.id, float("inf"))
        with pytest.raises(service.CapTableError, match="too large"):
            service.add_safe(store, company.id, investor.id, 2e11)
        safe = service.add_safe(store, company.id, investor.id, 1234.56789, cap=5_000_000.004)
        assert (safe.amount, safe.cap) == (1234.5679, 5_000_000.004)
    finally:
        store.close()
