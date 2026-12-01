"""SAFEs and notes are contracts for future shares. Their as-converted shares are counted in fully diluted (the
review kept this), and each one says how sure its shares are: fixed (post-money cap), an estimate (pre-money cap),
at a modelled round, or not counted (no cap and no round price). The numbers themselves do not change."""

from yoraito_captable.models import SAFE, ConvertibleNote, EquityGrant, GrantType, SAFEType, Stakeholder, StakeholderType
from yoraito_captable.ownership import calculate_ownership

PEOPLE = [Stakeholder(id=i, company_id="c", name=n, type=t) for i, n, t in [
    ("f", "Founder", StakeholderType.FOUNDER), ("a", "Angel", StakeholderType.INVESTOR),
    ("b", "Fund", StakeholderType.INVESTOR), ("d", "Lender", StakeholderType.INVESTOR)]]
FOUNDER = EquityGrant(id="g", company_id="c", stakeholder_id="f", share_class_id="common", grant_type=GrantType.RSA,
                      quantity=9_000_000, grant_date="2024-01-01")
POST = SAFE(id="post", company_id="c", investor_id="a", amount=1_000_000, cap=10_000_000, type=SAFEType.POST_MONEY)
PRE = SAFE(id="pre", company_id="c", investor_id="b", amount=500_000, cap=9_000_000, type=SAFEType.PRE_MONEY)
UNCAPPED = SAFE(id="open", company_id="c", investor_id="b", amount=250_000, discount=0.2, type=SAFEType.POST_MONEY)
NOTE = ConvertibleNote(id="n", company_id="c", investor_id="d", principal=100_000, interest_rate=0.0, issue_date="2025-01-01",
                       maturity_date="2027-01-01", conversion_cap=4_500_000)


def own(safes, notes=(), **options):
    result = calculate_ownership("c", PEOPLE, [], [FOUNDER], {}, list(safes), list(notes), [], "2026-01-01", **options)
    return result, {e["id"]: e for e in result["convertibles"]}


def test_each_safe_and_note_says_how_sure_its_shares_are():
    result, by_id = own([POST, PRE, UNCAPPED], [NOTE])
    assert by_id["post"]["basis"] == "fixed" and "10.00% of the company at the $10M cap" in by_id["post"]["basis_text"]
    assert by_id["pre"]["basis"] == "estimate" and "$9M cap over today's 9,000,000 shares" in by_id["pre"]["basis_text"]
    assert by_id["n"]["basis"] == "estimate" and by_id["n"]["basis_text"].startswith("Pre-money note")
    assert by_id["open"]["basis"] == "not_counted" and by_id["open"]["shares"] == 0
    assert "20% discount" in by_id["open"]["basis_text"] and "not counted in fully diluted yet" in by_id["open"]["basis_text"]
    summary = result["convertible_basis"]
    assert summary["fixed_shares"] == by_id["post"]["shares"]
    assert summary["estimated_shares"] == by_id["pre"]["shares"] + by_id["n"]["shares"]
    assert (summary["not_counted"], summary["not_counted_amount"]) == (1, 250_000)


def test_at_a_modelled_round_the_round_price_is_the_basis_when_it_wins():
    # A $0.50 round less 20% is $0.40: below the uncapped SAFE's nothing, so it converts there.
    _, by_id = own([POST, UNCAPPED], round_price_per_share=0.5)
    assert by_id["open"]["basis"] == "round" and by_id["open"]["shares"] == 625_000
    # The post-money cap price (about $0.89) is above the round's $0.50 with no discount: the round sets it.
    assert by_id["post"]["basis"] == "round"
    # A round above the cap price leaves the cap in charge.
    _, by_id = own([POST], round_price_per_share=5.0)
    assert by_id["post"]["basis"] == "fixed"


def test_the_numbers_do_not_change():
    result, by_id = own([POST, PRE, UNCAPPED], [NOTE])
    counted = sum(e["shares"] for e in result["convertibles"])
    assert result["total_fully_diluted"] == 9_000_000 + counted
    assert by_id["post"]["shares"] > 0 and by_id["pre"]["shares"] == int(500_000 / (9_000_000 / 9_000_000))
