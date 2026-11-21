"""MCP server for yoraito-captable."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant, SAFE, Valuation, StakeholderType, ShareClassType, GrantType, SAFEType
from yoraito_captable.vesting import calculate_vested
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.dilution import calculate_dilution, DilutionScenario, waterfall_analysis

mcp = MCPServer("yoraito-captable")

# Writes change the cap table; AI clients use these hints to ask the user before calling one.
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)


@mcp.tool(annotations=WRITE)
def captable_create_company(name: str, incorporation_date: str = "", jurisdiction: str = "US") -> str:
    """Create a new company in the cap table."""
    store = CapTableStore(source="mcp")
    company = Company(id=str(uuid.uuid4())[:8], name=name, incorporation_date=incorporation_date,
                      jurisdiction=jurisdiction)
    store.save_company(company)
    store.close()
    return json.dumps({"id": company.id, "name": company.name}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_add_stakeholder(company_id: str, name: str, type: str = "employee", email: str = "") -> str:
    """Add a stakeholder (founder, investor, employee, advisor, board)."""
    store = CapTableStore(source="mcp")
    sh = Stakeholder(id=str(uuid.uuid4())[:8], company_id=company_id, name=name,
                     type=StakeholderType(type), email=email)
    store.save_stakeholder(sh)
    store.close()
    return json.dumps({"id": sh.id, "name": sh.name, "type": sh.type.value}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_add_share_class(company_id: str, name: str, type: str = "common", par_value: float = 0.0001,
                             issue_price: float = 0.0, liquidation_pref: float = 1.0) -> str:
    """Add a share class (common, preferred, option, warrant, rsu, rsa). For preferred stock give the original
    issue_price per share and the liquidation_pref multiple; the exit waterfall pays shares x issue_price x multiple."""
    store = CapTableStore(source="mcp")
    sc = ShareClass(id=str(uuid.uuid4())[:8], company_id=company_id, name=name,
                    type=ShareClassType(type), par_value=par_value, issue_price=issue_price,
                    liquidation_pref=liquidation_pref)
    store.save_share_class(sc)
    store.close()
    return json.dumps({"id": sc.id, "name": sc.name, "type": sc.type.value}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_issue_grant(company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                         grant_type: str = "iso", grant_date: str = "", exercise_price: float = 0.0,
                         vesting: str = "4y1c", cliff_months: int = 12, vesting_months: int = 48,
                         vesting_start: str = "") -> str:
    """Issue an equity grant. vesting: "4y1c" (monthly over vesting_months after a cliff_months cliff),
    "4y" (monthly over vesting_months, no cliff), or "immediate"/"none" (fully vested when issued)."""
    from datetime import date as _date
    from yoraito_captable.records import vesting_preset
    schedule = vesting_preset(vesting, cliff_months, vesting_months)
    issued = grant_date or _date.today().isoformat()
    store = CapTableStore(source="mcp")
    try:
        if schedule is not None:
            store.save_vesting_schedule(schedule)
        grant = EquityGrant(id=str(uuid.uuid4())[:8], company_id=company_id, stakeholder_id=stakeholder_id,
                            share_class_id=share_class_id, grant_type=GrantType(grant_type),
                            quantity=quantity, grant_date=issued, exercise_price=exercise_price,
                            vesting_schedule_id=schedule.id if schedule else None,
                            vesting_start=vesting_start or issued)
        store.save_grant(grant)
    finally:
        store.close()
    return json.dumps({"id": grant.id, "quantity": grant.quantity, "type": grant.grant_type.value,
                       "vesting_schedule_id": grant.vesting_schedule_id}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_add_safe(company_id: str, investor_id: str, amount: float, cap: float = 0.0,
                      discount: float = 0.0, date: str = "", type: str = "post_money") -> str:
    """Record a SAFE investment."""
    store = CapTableStore(source="mcp")
    safe = SAFE(id=str(uuid.uuid4())[:8], company_id=company_id, investor_id=investor_id,
                amount=amount, cap=cap if cap > 0 else None, discount=discount if discount > 0 else None,
                date=date or __import__("datetime").date.today().isoformat(), type=SAFEType(type))
    store.save_safe(safe)
    store.close()
    return json.dumps({"id": safe.id, "amount": safe.amount, "type": safe.type.value}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_add_note(company_id: str, investor_id: str, principal: float, interest_rate: float = 0.0,
                      issue_date: str = "", maturity_date: str = "", cap: float = 0.0, discount: float = 0.0) -> str:
    """Record a convertible note. interest_rate is simple annual interest as a fraction (0.08 for 8%), accrued from
    issue_date (YYYY-MM-DD); cap and discount (a fraction) set its conversion price."""
    from datetime import date as _date
    from yoraito_captable.models import ConvertibleNote
    note = ConvertibleNote(id=str(uuid.uuid4())[:8], company_id=company_id, investor_id=investor_id, principal=principal,
                           interest_rate=interest_rate, issue_date=issue_date or _date.today().isoformat(),
                           maturity_date=maturity_date, conversion_cap=cap if cap > 0 else None,
                           conversion_discount=discount if discount > 0 else None)
    store = CapTableStore(source="mcp")
    try:
        store.save_note(note)
    finally:
        store.close()
    return json.dumps({"id": note.id, "principal": note.principal, "issue_date": note.issue_date}, indent=2)


@mcp.tool(annotations=WRITE)
def captable_track_valuation(company_id: str, fmv_per_share: float, date: str = "", provider: str = "") -> str:
    """Record a 409A valuation."""
    store = CapTableStore(source="mcp")
    val = Valuation(id=str(uuid.uuid4())[:8], company_id=company_id,
                    date=date or __import__("datetime").date.today().isoformat(),
                    fmv_per_share=fmv_per_share, provider=provider)
    store.save_valuation(val)
    store.close()
    return json.dumps({"id": val.id, "fmv_per_share": val.fmv_per_share, "date": val.date}, indent=2)


@mcp.tool(annotations=READ)
def captable_ownership(company_id: str, as_of_date: str = "", fully_diluted: bool = True,
                       round_price_per_share: float = 0.0) -> str:
    """Ownership on a fully diluted or issued basis. SAFEs and notes convert at their cap (or, with
    round_price_per_share, the lower of the cap price and the discounted round price)."""
    from yoraito_captable.records import load_company
    store = CapTableStore(source="mcp")
    try:
        records = load_company(store, company_id)
    finally:
        store.close()
    result = calculate_ownership(company_id, records.stakeholders, records.share_classes, records.grants,
                                 records.vesting_schedules, records.safes, records.notes, records.valuations,
                                 as_of_date, fully_diluted, round_price_per_share or None)
    return json.dumps(result, indent=2)


def _records(company_id: str):
    from yoraito_captable.records import load_company
    store = CapTableStore(source="mcp")
    try:
        return load_company(store, company_id)
    finally:
        store.close()


@mcp.tool(annotations=READ)
def captable_scenario(company_id: str, name: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """Model a priced round on the fully diluted cap table. option_pool is the new pool as a percentage of the
    post-money shares, created in the pre-money."""
    from yoraito_captable.records import scenario_holders
    holders, total = scenario_holders(_records(company_id))
    result = calculate_dilution(DilutionScenario(name=name, pre_money_valuation=pre_money, investment_amount=investment,
                                                 new_option_pool_pct=option_pool, existing_shares=total), holders)
    return json.dumps({
        "scenario": result.scenario_name,
        "pre_money": result.pre_money_valuation,
        "investment": result.investment_amount,
        "post_money": result.post_money_valuation,
        "price_per_share": result.price_per_share,
        "new_shares": result.new_shares_issued,
        "new_option_pool_shares": result.new_option_pool_shares,
        "ownership_before": result.ownership_before,
        "ownership_after": result.ownership_after,
        "dilution_impact": result.dilution_impact,
    }, indent=2)


@mcp.tool(annotations=READ)
def captable_waterfall(company_id: str, exit_price: float) -> str:
    """Exit waterfall: preferred stock takes its liquidation preference or converts when that pays more; options are
    paid net of their exercise price; SAFEs and notes take their amount or convert."""
    from yoraito_captable.records import waterfall_holders
    return json.dumps(waterfall_analysis(exit_price, waterfall_holders(_records(company_id))), indent=2)


@mcp.tool(annotations=READ)
def captable_suggest_grant(role: str, level: str, stage: str) -> str:
    """An AI model's proposal for a grant size (role, level, company stage). It is an opinion marked as such, not a
    calculation, and nothing is recorded."""
    from yoraito_captable.ai import suggest_grant_size
    return json.dumps(suggest_grant_size(role, level, stage), indent=2)


@mcp.tool(annotations=READ)
def captable_check_compliance(company_id: str) -> str:
    """409A and approval findings computed from the cap table (options without a current 409A, below FMV, ISOs to
    non-employees, missing board approvals), plus an AI model's notes when one is configured. The model sees no
    names or emails."""
    from yoraito_captable.ai import check_compliance
    return json.dumps(check_compliance(_records(company_id)), indent=2)


@mcp.tool(annotations=READ)
def captable_detect_anomalies(company_id: str) -> str:
    """Unusual patterns found by code (very large grants, expired grants still active, SAFEs without terms, duplicate
    grants, concentration), plus an AI model's notes when one is configured. The model sees no names or emails."""
    from yoraito_captable.ai import detect_anomalies
    return json.dumps(detect_anomalies(_records(company_id)), indent=2)


@mcp.tool(annotations=READ)
def captable_explain_scenario(company_id: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """AI explains a dilution scenario in plain English. The numbers come from the scenario calculation."""
    from yoraito_captable.records import scenario_holders
    holders, total = scenario_holders(_records(company_id))
    result = calculate_dilution(DilutionScenario(name="Scenario", pre_money_valuation=pre_money, investment_amount=investment,
                                                 new_option_pool_pct=option_pool, existing_shares=total), holders)
    from yoraito_captable.ai import explain_scenario
    explanation = explain_scenario({
        "scenario": "Priced round", "pre_money": pre_money, "investment": investment,
        "ownership_before": result.ownership_before, "ownership_after": result.ownership_after,
    })
    return json.dumps({"explanation": explanation, "ownership_before": result.ownership_before,
                       "ownership_after": result.ownership_after}, indent=2)


@mcp.tool(annotations=READ)
def captable_changes(company_id: str, limit: int = 50) -> str:
    """The change log: every write to this company (what, when, and whether from the CLI, web app or MCP), latest first."""
    store = CapTableStore(source="mcp")
    try:
        rows = store.get_changes(company_id, limit)
    finally:
        store.close()
    return json.dumps(rows, indent=2, default=str)


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
