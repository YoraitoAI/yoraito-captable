"""MCP server for yoraito-captable."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant, SAFE, Valuation, StakeholderType, ShareClassType, GrantType, SAFEType
from yoraito_captable.vesting import calculate_vested
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.dilution import calculate_dilution, DilutionScenario, waterfall_analysis

mcp = MCPServer("yoraito-captable")


@mcp.tool()
def captable_create_company(name: str, incorporation_date: str = "", jurisdiction: str = "US") -> str:
    """Create a new company in the cap table."""
    store = CapTableStore()
    company = Company(id=str(uuid.uuid4())[:8], name=name, incorporation_date=incorporation_date,
                      jurisdiction=jurisdiction)
    store.save_company(company)
    store.close()
    return json.dumps({"id": company.id, "name": company.name}, indent=2)


@mcp.tool()
def captable_add_stakeholder(company_id: str, name: str, type: str = "employee", email: str = "") -> str:
    """Add a stakeholder (founder, investor, employee, advisor, board)."""
    store = CapTableStore()
    sh = Stakeholder(id=str(uuid.uuid4())[:8], company_id=company_id, name=name,
                     type=StakeholderType(type), email=email)
    store.save_stakeholder(sh)
    store.close()
    return json.dumps({"id": sh.id, "name": sh.name, "type": sh.type.value}, indent=2)


@mcp.tool()
def captable_add_share_class(company_id: str, name: str, type: str = "common", par_value: float = 0.0001) -> str:
    """Add a share class (common, preferred, option, warrant, rsu, rsa)."""
    store = CapTableStore()
    sc = ShareClass(id=str(uuid.uuid4())[:8], company_id=company_id, name=name,
                    type=ShareClassType(type), par_value=par_value)
    store.save_share_class(sc)
    store.close()
    return json.dumps({"id": sc.id, "name": sc.name, "type": sc.type.value}, indent=2)


@mcp.tool()
def captable_issue_grant(company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                         grant_type: str = "iso", grant_date: str = "", exercise_price: float = 0.0) -> str:
    """Issue an equity grant with vesting schedule."""
    store = CapTableStore()
    grant = EquityGrant(id=str(uuid.uuid4())[:8], company_id=company_id, stakeholder_id=stakeholder_id,
                        share_class_id=share_class_id, grant_type=GrantType(grant_type),
                        quantity=quantity, grant_date=grant_date or __import__("datetime").date.today().isoformat(),
                        exercise_price=exercise_price, vesting_start=grant_date or __import__("datetime").date.today().isoformat())
    store.save_grant(grant)
    store.close()
    return json.dumps({"id": grant.id, "quantity": grant.quantity, "type": grant.grant_type.value}, indent=2)


@mcp.tool()
def captable_add_safe(company_id: str, investor_id: str, amount: float, cap: float = 0.0,
                      discount: float = 0.0, date: str = "", type: str = "post_money") -> str:
    """Record a SAFE investment."""
    store = CapTableStore()
    safe = SAFE(id=str(uuid.uuid4())[:8], company_id=company_id, investor_id=investor_id,
                amount=amount, cap=cap if cap > 0 else None, discount=discount if discount > 0 else None,
                date=date or __import__("datetime").date.today().isoformat(), type=SAFEType(type))
    store.save_safe(safe)
    store.close()
    return json.dumps({"id": safe.id, "amount": safe.amount, "type": safe.type.value}, indent=2)


@mcp.tool()
def captable_track_valuation(company_id: str, fmv_per_share: float, date: str = "", provider: str = "") -> str:
    """Record a 409A valuation."""
    store = CapTableStore()
    val = Valuation(id=str(uuid.uuid4())[:8], company_id=company_id,
                    date=date or __import__("datetime").date.today().isoformat(),
                    fmv_per_share=fmv_per_share, provider=provider)
    store.save_valuation(val)
    store.close()
    return json.dumps({"id": val.id, "fmv_per_share": val.fmv_per_share, "date": val.date}, indent=2)


@mcp.tool()
def captable_ownership(company_id: str, as_of_date: str = "", fully_diluted: bool = True) -> str:
    """Get ownership summary for a company."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    share_classes = store.get_share_classes(company_id)
    grants = store.get_grants(company_id)
    safes = store.get_safes(company_id)
    valuations = store.get_valuations(company_id)
    vesting_rows = store.conn.execute("SELECT * FROM vesting_schedules").fetchall()
    vs_cols = [d[0] for d in store.conn.description]
    vesting_schedules = {}
    for r in vesting_rows:
        vd = dict(zip(vs_cols, r))
        from yoraito_captable.models import VestingSchedule, VestingType
        vesting_schedules[vd["id"]] = VestingSchedule(id=vd["id"], type=VestingType(vd["type"]),
                                                      cliff_months=vd["cliff_months"], vesting_months=vd["vesting_months"])
    store.close()

    from yoraito_captable.models import Stakeholder, ShareClass, EquityGrant, SAFE, Valuation
    sh_list = [Stakeholder(**{k: v for k, v in s.items() if k in Stakeholder.__dataclass_fields__}) for s in stakeholders]
    sc_list = [ShareClass(**{k: v for k, v in s.items() if k in ShareClass.__dataclass_fields__}) for s in share_classes]
    g_list = [EquityGrant(**{k: v for k, v in g.items() if k in EquityGrant.__dataclass_fields__}) for g in grants]
    safe_list = [SAFE(**{k: v for k, v in s.items() if k in SAFE.__dataclass_fields__}) for s in safes]
    val_list = [Valuation(**{k: v for k, v in v.items() if k in Valuation.__dataclass_fields__}) for v in valuations]

    result = calculate_ownership(company_id, sh_list, sc_list, g_list, vesting_schedules, safe_list, [], val_list, as_of_date, fully_diluted)
    return json.dumps(result, indent=2)


@mcp.tool()
def captable_scenario(company_id: str, name: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """Model a dilution scenario."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    store.close()

    from yoraito_captable.dilution import Shareholder as DilShareholder
    sh_list = []
    for s in stakeholders:
        shares = sum(g["quantity"] for g in grants if g["stakeholder_id"] == s["id"] and g["status"] == "active")
        sh_list.append(DilShareholder(name=s["name"], shares=shares, type=s["type"]))
    total_shares = sum(g["quantity"] for g in grants if g["status"] == "active")

    scenario = DilutionScenario(name=name, pre_money_valuation=pre_money, investment_amount=investment,
                                new_option_pool_pct=option_pool, existing_shares=total_shares)
    result = calculate_dilution(scenario, sh_list)
    return json.dumps({
        "scenario": result.scenario_name,
        "pre_money": result.pre_money_valuation,
        "investment": result.investment_amount,
        "post_money": result.post_money_valuation,
        "price_per_share": result.price_per_share,
        "new_shares": result.new_shares_issued,
        "ownership_before": result.ownership_before,
        "ownership_after": result.ownership_after,
        "dilution_impact": result.dilution_impact,
    }, indent=2)


@mcp.tool()
def captable_waterfall(company_id: str, exit_price: float) -> str:
    """Run exit waterfall analysis."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    store.close()

    from yoraito_captable.dilution import Shareholder as DilShareholder
    sh_list = []
    for s in stakeholders:
        shares = sum(g["quantity"] for g in grants if g["stakeholder_id"] == s["id"] and g["status"] == "active")
        sh_list.append(DilShareholder(name=s["name"], shares=shares, type=s["type"]))

    result = waterfall_analysis(exit_price, sh_list, [])
    return json.dumps(result, indent=2)



@mcp.tool()
def captable_suggest_grant(role: str, level: str, stage: str) -> str:
    """AI suggests an equity grant size based on role, level, and company stage."""
    from yoraito_captable.ai import suggest_grant_size
    result = suggest_grant_size(role, level, stage)
    return json.dumps({"suggestion": result}, indent=2)


@mcp.tool()
def captable_check_compliance(company_id: str) -> str:
    """AI checks 409A and ASC 718 compliance for a company."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    valuations = store.get_valuations(company_id)
    store.close()
    data = {"stakeholders": stakeholders, "grants": grants, "valuations": valuations}
    from yoraito_captable.ai import check_compliance
    issues = check_compliance(data)
    return json.dumps({"issues": issues}, indent=2)


@mcp.tool()
def captable_detect_anomalies(company_id: str) -> str:
    """AI detects unusual patterns in the cap table."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    safes = store.get_safes(company_id)
    store.close()
    data = {"stakeholders": stakeholders, "grants": grants, "safes": safes}
    from yoraito_captable.ai import detect_anomalies
    anomalies = detect_anomalies(data)
    return json.dumps({"anomalies": anomalies}, indent=2)


@mcp.tool()
def captable_explain_scenario(company_id: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """AI explains a dilution scenario in plain English."""
    store = CapTableStore()
    stakeholders = store.get_stakeholders(company_id)
    grants = store.get_grants(company_id)
    store.close()
    from yoraito_captable.dilution import Shareholder as DilShareholder
    sh_list = []
    for s in stakeholders:
        shares = sum(g["quantity"] for g in grants if g["stakeholder_id"] == s["id"] and g["status"] == "active")
        sh_list.append(DilShareholder(name=s["name"], shares=shares, type=s["type"]))
    total_shares = sum(g["quantity"] for g in grants if g["status"] == "active")
    from yoraito_captable.dilution import DilutionScenario, calculate_dilution
    scenario = DilutionScenario(name="Scenario", pre_money_valuation=pre_money, investment_amount=investment,
                                new_option_pool_pct=option_pool, existing_shares=total_shares)
    result = calculate_dilution(scenario, sh_list)
    from yoraito_captable.ai import explain_scenario
    explanation = explain_scenario({
        "scenario": "Series A", "pre_money": pre_money, "investment": investment,
        "ownership_before": result.ownership_before, "ownership_after": result.ownership_after,
    })
    return json.dumps({"explanation": explanation, "ownership_before": result.ownership_before,
                       "ownership_after": result.ownership_after}, indent=2)



def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
