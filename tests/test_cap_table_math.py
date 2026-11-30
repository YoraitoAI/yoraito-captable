"""Known answers for conversion, dilution, waterfalls and vesting dates. Each number can be checked by hand."""

import json

import pytest

from yoraito_captable import mcp_server as m
from yoraito_captable.dilution import DilutionScenario, Shareholder, calculate_dilution, waterfall_analysis
from yoraito_captable.models import (
    SAFE, ConvertibleNote, EquityGrant, GrantStatus, GrantType, SAFEType, Stakeholder, StakeholderType, Valuation,
    VestingSchedule, VestingType,
)
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.vesting import calculate_vested, months_completed, parse_date

PEOPLE = [Stakeholder(id=i, company_id="c", name=n, type=t) for i, n, t in [
    ("f", "Founder", StakeholderType.FOUNDER), ("a", "Angel", StakeholderType.INVESTOR),
    ("b", "Fund", StakeholderType.INVESTOR), ("e", "Employee", StakeholderType.EMPLOYEE)]]
FOUNDER = EquityGrant(id="g", company_id="c", stakeholder_id="f", share_class_id="common", grant_type=GrantType.RSA,
                      quantity=9_000_000, grant_date="2024-01-01")


def own(*, grants=(FOUNDER,), safes=(), notes=(), **options):
    result = calculate_ownership("c", PEOPLE, [], list(grants), {}, list(safes), list(notes), [], options.pop("as_of", "2026-01-01"), **options)
    return result, {row["name"]: row for row in result["stakeholders"]}


def test_post_money_safes_own_amount_over_cap():
    # $1M at a $10M post-money cap on 9M shares: 10% of the company, 1M shares (not $1M / the 409A price).
    result, rows = own(safes=[SAFE(id="s1", company_id="c", investor_id="a", amount=1_000_000, cap=10_000_000)],
                       include_convertibles=True)
    assert rows["Angel"]["as_converted"] == 1_000_000 and rows["Angel"]["percentage"] == 10.0
    assert result["total_fully_diluted"] == 10_000_000 and result["total_issued"] == 9_000_000
    # Two post-money SAFEs (10% and 10%) share one capitalization: 9M / 0.8 = 11.25M.
    _, rows = own(safes=[SAFE(id="s1", company_id="c", investor_id="a", amount=1_000_000, cap=10_000_000),
                         SAFE(id="s2", company_id="c", investor_id="b", amount=500_000, cap=5_000_000)],
                  include_convertibles=True)
    assert rows["Angel"]["as_converted"] == 1_125_000 and rows["Fund"]["as_converted"] == 1_125_000
    assert rows["Angel"]["percentage"] == 10.0 and rows["Founder"]["percentage"] == 80.0


def test_a_safe_is_not_a_share_until_it_converts():
    # By default (as on Carta and Pulley) the SAFE is worked out as converted but not counted: the founder holds
    # 100% of the fully diluted shares, and the SAFE's 1M shares are reported beside them.
    safe = SAFE(id="s1", company_id="c", investor_id="a", amount=1_000_000, cap=10_000_000)
    result, rows = own(safes=[safe])
    assert result["include_convertibles"] is False
    assert result["total_fully_diluted"] == 9_000_000 and rows["Founder"]["percentage"] == 100.0
    assert rows["Angel"]["as_converted"] == 1_000_000 and rows["Angel"]["shares"] == 0 and rows["Angel"]["holdings"] == {}
    assert result["convertibles_as_converted"] == 1_000_000 and result["total_with_convertibles"] == 10_000_000
    converted = next(c for c in result["classes"] if c["kind"] == "convertibles")
    assert (converted["fully_diluted"], converted["as_converted"], converted["raised"]) == (0, 1_000_000, 1_000_000)
    # Counted as converted (pro forma), the same SAFE is 10% and the totals agree.
    counted, rows = own(safes=[safe], include_convertibles=True)
    assert counted["total_fully_diluted"] == counted["total_with_convertibles"] == 10_000_000
    assert rows["Angel"]["holdings"] == {"SAFE": 1_000_000}


def test_the_409a_price_is_never_a_conversion_price():
    safe = SAFE(id="s1", company_id="c", investor_id="a", amount=1_000_000, cap=10_000_000)
    with_409a = calculate_ownership("c", PEOPLE, [], [FOUNDER], {}, [safe], [], [Valuation(id="v", company_id="c", date="2025-06-01", fmv_per_share=0.10)], "2026-01-01")
    without = calculate_ownership("c", PEOPLE, [], [FOUNDER], {}, [safe], [], [], "2026-01-01")
    assert with_409a == without


def test_pre_money_caps_discounts_and_round_prices():
    pre = SAFE(id="s1", company_id="c", investor_id="a", amount=1_000_000, cap=9_000_000, type=SAFEType.PRE_MONEY)
    _, rows = own(safes=[pre])
    assert rows["Angel"]["as_converted"] == 1_000_000  # $9M / 9M shares = $1
    discount_only = SAFE(id="s2", company_id="c", investor_id="b", amount=1_000_000, discount=0.2)
    result, rows = own(safes=[discount_only])
    assert rows["Fund"]["as_converted"] == 0
    assert result["convertibles"][0]["remark"] == "has no cap and no round price, so it does not convert yet"
    _, rows = own(safes=[discount_only], round_price_per_share=2.0)
    assert rows["Fund"]["as_converted"] == 625_000  # $2 less 20% = $1.60
    _, rows = own(safes=[pre], round_price_per_share=2.0)
    assert rows["Angel"]["as_converted"] == 1_000_000  # the $1 cap price beats $2


def test_notes_convert_principal_plus_simple_interest():
    note = ConvertibleNote(id="n", company_id="c", investor_id="a", principal=100_000, interest_rate=0.10,
                           issue_date="2025-01-01", conversion_cap=9_000_000)
    _, rows = own(notes=[note])
    assert rows["Angel"]["as_converted"] == 110_000  # 365 days at 10% on $100,000, at $1 a share
    result, _ = own(notes=[ConvertibleNote(id="n", company_id="c", investor_id="a", principal=100_000, interest_rate=0.10, conversion_cap=9_000_000)])
    assert result["convertibles"][0]["remark"] == "has no issue date, so no interest was accrued"


def test_exercised_options_and_rsus():
    exercised = EquityGrant(id="x", company_id="c", stakeholder_id="e", share_class_id="common", grant_type=GrantType.ISO,
                            quantity=1_000_000, grant_date="2024-01-01", status=GrantStatus.EXERCISED)
    result, rows = own(grants=[FOUNDER, exercised])
    assert rows["Employee"]["issued"] == 1_000_000 and result["total_issued"] == 10_000_000
    schedule = VestingSchedule(id="v", type=VestingType.LINEAR, cliff_months=0, vesting_months=48)
    units = EquityGrant(id="u", company_id="c", stakeholder_id="e", share_class_id="common", grant_type=GrantType.RSU,
                        quantity=4_800, grant_date="2025-01-01", vesting_schedule_id="v")
    result = calculate_ownership("c", PEOPLE, [], [FOUNDER, units], {"v": schedule}, [], [], [], "2026-01-01")
    employee = next(row for row in result["stakeholders"] if row["name"] == "Employee")
    assert (employee["issued"], employee["unvested_units"], employee["shares"]) == (1_200, 3_600, 4_800)
    assert result["total_issued"] == 9_001_200 and result["total_fully_diluted"] == 9_004_800


def test_new_pool_comes_out_of_the_pre_money():
    result = calculate_dilution(DilutionScenario(name="A", pre_money_valuation=8e6, investment_amount=2e6, new_option_pool_pct=10, existing_shares=8_000_000),
                                [Shareholder("Founder", 8_000_000)])
    assert result.ownership_after["New Investor"] == 20.0 and result.ownership_after["Option Pool (new)"] == 10.0
    assert result.ownership_after["Founder"] == 70.0
    assert result.new_shares_issued * result.price_per_share == pytest.approx(2e6, rel=1e-6)
    plain = calculate_dilution(DilutionScenario(name="A", pre_money_valuation=8e6, investment_amount=2e6, existing_shares=8_000_000), [Shareholder("Founder", 8_000_000)])
    assert (plain.price_per_share, plain.new_shares_issued, plain.ownership_after["New Investor"]) == (1.0, 2_000_000, 20.0)


def test_waterfall_pays_preferences_and_converts_when_that_pays_more():
    holders = [Shareholder("Founder", 8_000_000, "common"), Shareholder("Series A", 2_000_000, "preferred", preference=5_000_000)]
    paid = lambda exit_price: {row["name"]: row["proceeds"] for row in waterfall_analysis(exit_price, holders)["distribution"]}
    assert paid(4e6) == {"Founder": 0.0, "Series A": 4_000_000.0}          # under the preference: all to Series A
    assert paid(20e6) == {"Founder": 15_000_000.0, "Series A": 5_000_000.0}  # 20% as converted is $4M < $5M
    assert paid(50e6) == {"Founder": 40_000_000.0, "Series A": 10_000_000.0}  # converting pays $10M
    # Options take the common price less their exercise price: 8M p + 1M (p - 1) = 18M, so p = 19/9.
    options = waterfall_analysis(18e6, [Shareholder("Founder", 8_000_000), Shareholder("Pool", 1_000_000, "option", exercise_price=1.0)])
    rows = {row["name"]: row["proceeds"] for row in options["distribution"]}
    assert rows["Pool"] == pytest.approx(1_000_000 * (19 / 9 - 1), abs=0.05) and rows["Founder"] + rows["Pool"] == pytest.approx(18e6, abs=0.1)


def test_waterfall_from_a_stored_cap_table():
    company = json.loads(m.captable_create_company("Exit Co"))["id"]
    founder = json.loads(m.captable_add_stakeholder(company, "Founder", "founder"))["id"]
    fund = json.loads(m.captable_add_stakeholder(company, "Fund", "investor"))["id"]
    common = json.loads(m.captable_add_share_class(company, "Common"))["id"]
    series_a = json.loads(m.captable_add_share_class(company, "Series A", "preferred", issue_price=2.5, liquidation_pref=1.0))["id"]
    m.captable_issue_grant(company, founder, common, 8_000_000, "rsa", "2024-01-01", vesting="none")
    m.captable_issue_grant(company, fund, series_a, 2_000_000, "rsa", "2025-01-01", vesting="none")
    rows = {row["name"]: row["proceeds"] for row in json.loads(m.captable_waterfall(company, 20e6))["distribution"]}
    assert rows == {"Founder": 15_000_000.0, "Fund": 5_000_000.0}
    note = json.loads(m.captable_add_note(company, fund, 100_000, 0.1, "2025-01-01", cap=10_000_000))
    assert note["issue_date"] == "2025-01-01"
    ownership = json.loads(m.captable_ownership(company, "2026-01-01"))
    assert ownership["convertibles"][0]["shares"] == 110_000  # $10M / 10M shares = $1


def test_vesting_counts_whole_months_and_refuses_ambiguous_dates():
    schedule = VestingSchedule(id="v", type=VestingType.CLIFF, cliff_months=12, vesting_months=48)
    grant = EquityGrant(id="g", company_id="c", stakeholder_id="e", share_class_id="x", quantity=4800, grant_date="2025-01-31")
    assert calculate_vested(grant, schedule, "2026-01-01").vested == 0      # the cliff is 31 Jan 2026
    assert calculate_vested(grant, schedule, "2026-01-30").vested == 0
    assert calculate_vested(grant, schedule, "2026-01-31").vested == 1200
    assert months_completed(parse_date("2025-01-31"), parse_date("2025-02-28")) == 1
    assert months_completed(parse_date("2025-01-31"), parse_date("2025-02-27")) == 0
    for bad in ("03/04/2025", "next friday", "2025-02-30"):
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            calculate_vested(grant, schedule, bad)
    steps = VestingSchedule(id="m", type=VestingType.MILESTONE, custom_schedule=[{"month": 12, "percentage": 0.5}, {"month": 6, "percentage": 0.25}])
    assert calculate_vested(grant, steps, "2026-02-01").vested == 2400  # the latest milestone reached, in any order
