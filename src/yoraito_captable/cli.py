"""CLI for yoraito-captable."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from datetime import date

from .models import (
    Company, Stakeholder, ShareClass, EquityGrant, SAFE, Valuation, VestingSchedule,
    StakeholderType, ShareClassType, GrantType, SAFEType, VestingType, GrantStatus, SAFEStatus,
)
from .storage import CapTableStore
from .vesting import calculate_vested
from .ownership import calculate_ownership
from .dilution import calculate_dilution, DilutionScenario, waterfall_analysis


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    parser = argparse.ArgumentParser(prog="yoraito-captable", description="Cap table management")
    sub = parser.add_subparsers(dest="cmd")

    # company
    c = sub.add_parser("company", help="Manage company")
    c_sub = c.add_subparsers(dest="action")
    c_create = c_sub.add_parser("create", help="Create company")
    c_create.add_argument("name")
    c_create.add_argument("--date", default="")
    c_create.add_argument("--jurisdiction", default="US")

    # stakeholder
    sh = sub.add_parser("stakeholder", help="Manage stakeholders")
    sh_sub = sh.add_subparsers(dest="action")
    sh_add = sh_sub.add_parser("add", help="Add stakeholder")
    sh_add.add_argument("company_id")
    sh_add.add_argument("name")
    sh_add.add_argument("--type", default="employee", choices=["founder", "investor", "employee", "advisor", "board"])
    sh_add.add_argument("--email", default="")

    # share-class
    sc = sub.add_parser("share-class", help="Manage share classes")
    sc_sub = sc.add_subparsers(dest="action")
    sc_add = sc_sub.add_parser("add", help="Add share class")
    sc_add.add_argument("company_id")
    sc_add.add_argument("name")
    sc_add.add_argument("--type", default="common", choices=["common", "preferred", "option", "warrant", "rsu", "rsa"])
    sc_add.add_argument("--par-value", type=float, default=0.0001)

    # grant
    g = sub.add_parser("grant", help="Manage equity grants")
    g_sub = g.add_subparsers(dest="action")
    g_issue = g_sub.add_parser("issue", help="Issue equity grant")
    g_issue.add_argument("company_id")
    g_issue.add_argument("stakeholder_id")
    g_issue.add_argument("share_class_id")
    g_issue.add_argument("quantity", type=int)
    g_issue.add_argument("--type", default="iso", choices=["iso", "nso", "rsu", "rsa", "sar"])
    g_issue.add_argument("--date", default="")
    g_issue.add_argument("--price", type=float, default=0.0)
    g_issue.add_argument("--vesting", default="4y1c", help="Vesting: 4y1c, 4y, immediate, none")
    g_issue.add_argument("--cliff", type=int, default=12)
    g_issue.add_argument("--months", type=int, default=48)

    # safe
    safe = sub.add_parser("safe", help="Manage SAFEs")
    safe_sub = safe.add_subparsers(dest="action")
    safe_add = safe_sub.add_parser("add", help="Add SAFE")
    safe_add.add_argument("company_id")
    safe_add.add_argument("investor_id")
    safe_add.add_argument("amount", type=float)
    safe_add.add_argument("--cap", type=float, default=None)
    safe_add.add_argument("--discount", type=float, default=None)
    safe_add.add_argument("--date", default="")
    safe_add.add_argument("--type", default="post_money", choices=["pre_money", "post_money"])

    # valuation
    val = sub.add_parser("valuation", help="Manage 409A valuations")
    val_sub = val.add_subparsers(dest="action")
    val_add = val_sub.add_parser("add", help="Add valuation")
    val_add.add_argument("company_id")
    val_add.add_argument("fmv", type=float)
    val_add.add_argument("--date", default="")
    val_add.add_argument("--provider", default="")
    val_add.add_argument("--methodology", default="")

    # ownership
    own = sub.add_parser("ownership", help="Show ownership summary")
    own.add_argument("company_id")
    own.add_argument("--date", default="")
    own.add_argument("--fully-diluted", action="store_true", default=True)

    # scenario
    scn = sub.add_parser("scenario", help="Model dilution scenario")
    scn.add_argument("company_id")
    scn.add_argument("name")
    scn.add_argument("--investment", type=float, default=0)
    scn.add_argument("--pre-money", type=float, default=0)
    scn.add_argument("--option-pool", type=float, default=0)

    # waterfall
    wf = sub.add_parser("waterfall", help="Exit waterfall analysis")
    wf.add_argument("company_id")
    wf.add_argument("exit_price", type=float)

    # vesting
    vs = sub.add_parser("vesting", help="Show vesting status")
    vs.add_argument("grant_id")
    vs.add_argument("--date", default="")

    # web
    web = sub.add_parser("web", help="Start web app")
    web.add_argument("--port", default="17844")

    # mcp
    mcp = sub.add_parser("mcp", help="Start MCP server")

    args = parser.parse_args(argv)

    import uuid
    def gen_id():
        return str(uuid.uuid4())[:8]

    if args.cmd == "company" and args.action == "create":
        store = CapTableStore()
        company = Company(id=gen_id(), name=args.name, incorporation_date=args.date, jurisdiction=args.jurisdiction, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_company(company)
        store.close()
        print(f"Created company: {company.name} (id: {company.id})")

    elif args.cmd == "stakeholder" and args.action == "add":
        store = CapTableStore()
        sh = Stakeholder(id=gen_id(), company_id=args.company_id, name=args.name, type=StakeholderType(args.type), email=args.email, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_stakeholder(sh)
        store.close()
        print(f"Added stakeholder: {sh.name} ({sh.type.value})")

    elif args.cmd == "share-class" and args.action == "add":
        store = CapTableStore()
        sc = ShareClass(id=gen_id(), company_id=args.company_id, name=args.name, type=ShareClassType(args.type), par_value=args.par_value, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_share_class(sc)
        store.close()
        print(f"Added share class: {sc.name} ({sc.type.value})")

    elif args.cmd == "grant" and args.action == "issue":
        store = CapTableStore()
        vesting_id = None
        if args.vesting != "none":
            vs = VestingSchedule(id=gen_id(), type=VestingType.CLIFF, cliff_months=args.cliff, vesting_months=args.months)
            store.conn.execute("INSERT INTO vesting_schedules (id, type, cliff_months, vesting_months) VALUES (?, ?, ?, ?)",
                               [vs.id, vs.type.value, vs.cliff_months, vs.vesting_months])
            vesting_id = vs.id
        grant = EquityGrant(id=gen_id(), company_id=args.company_id, stakeholder_id=args.stakeholder_id,
                            share_class_id=args.share_class_id, grant_type=GrantType(args.type),
                            quantity=args.quantity, grant_date=args.date or date.today().isoformat(),
                            exercise_price=args.price, vesting_schedule_id=vesting_id,
                            vesting_start=args.date or date.today().isoformat(),
                            created_at=__import__("datetime").datetime.now().isoformat())
        store.save_grant(grant)
        store.close()
        print(f"Issued grant: {grant.quantity} {grant.grant_type.value} to stakeholder {grant.stakeholder_id} (id: {grant.id})")

    elif args.cmd == "safe" and args.action == "add":
        store = CapTableStore()
        safe = SAFE(id=gen_id(), company_id=args.company_id, investor_id=args.investor_id,
                    amount=args.amount, cap=args.cap, discount=args.discount,
                    date=args.date or date.today().isoformat(), type=SAFEType(args.type),
                    created_at=__import__("datetime").datetime.now().isoformat())
        store.save_safe(safe)
        store.close()
        print(f"Added SAFE: ${safe.amount:,.2f} from {safe.investor_id} (id: {safe.id})")

    elif args.cmd == "valuation" and args.action == "add":
        store = CapTableStore()
        val = Valuation(id=gen_id(), company_id=args.company_id, date=args.date or date.today().isoformat(),
                        fmv_per_share=args.fmv, provider=args.provider, methodology=args.methodology,
                        created_at=__import__("datetime").datetime.now().isoformat())
        store.save_valuation(val)
        store.close()
        print(f"Added valuation: FMV ${val.fmv_per_share:.4f}/share (id: {val.id})")

    elif args.cmd == "ownership":
        store = CapTableStore()
        company_id = args.company_id
        stakeholders = store.get_stakeholders(company_id)
        share_classes = store.get_share_classes(company_id)
        grants = store.get_grants(company_id)
        safes = store.get_safes(company_id)
        valuations = store.get_valuations(company_id)
        # Load vesting schedules
        vs_rows = store.conn.execute("SELECT * FROM vesting_schedules").fetchall()
        vs_cols = [d[0] for d in store.conn.description]
        vesting_schedules = {r[0]: None for r in vs_rows}  # simplified
        # Actually load them properly
        import json as _json
        vesting_schedules = {}
        for r in vs_rows:
            vd = dict(zip(vs_cols, r))

            vesting_schedules[vd["id"]] = VestingSchedule(
                id=vd["id"], type=VestingType(vd["type"]),
                cliff_months=vd["cliff_months"], vesting_months=vd["vesting_months"],
            )
        store.close()

        sh_list = []
        for s in stakeholders:
            sd = {k: v for k, v in s.items() if k in Stakeholder.__dataclass_fields__}
            sd["type"] = StakeholderType(sd["type"]) if isinstance(sd.get("type"), str) else sd.get("type")
            sh_list.append(Stakeholder(**sd))
        sc_list = []
        for s in share_classes:
            sd = {k: v for k, v in s.items() if k in ShareClass.__dataclass_fields__}
            sd["type"] = ShareClassType(sd["type"]) if isinstance(sd.get("type"), str) else sd.get("type")
            sc_list.append(ShareClass(**sd))
        g_list = []
        for g in grants:
            gd = {k: v for k, v in g.items() if k in EquityGrant.__dataclass_fields__}
            gd["grant_type"] = GrantType(gd["grant_type"]) if isinstance(gd.get("grant_type"), str) else gd.get("grant_type")
            gd["status"] = GrantStatus(gd["status"]) if isinstance(gd.get("status"), str) else gd.get("status")
            g_list.append(EquityGrant(**gd))
        safe_list = []
        for s in safes:
            sd = {k: v for k, v in s.items() if k in SAFE.__dataclass_fields__}
            sd["type"] = SAFEType(sd["type"]) if isinstance(sd.get("type"), str) else sd.get("type")
            sd["status"] = SAFEStatus(sd["status"]) if isinstance(sd.get("status"), str) else sd.get("status")
            safe_list.append(SAFE(**sd))
        val_list = [Valuation(**{k: v for k, v in v.items() if k in Valuation.__dataclass_fields__}) for v in valuations]

        result = calculate_ownership(company_id, sh_list, sc_list, g_list, vesting_schedules, safe_list, [], val_list, args.date, args.fully_diluted)
        print(f"\nOwnership Summary (as of {result['as_of_date'] or 'today'}):")
        print(f"  Total issued shares: {result['total_issued']:,}")
        print(f"  Total vested: {result['total_vested']:,}")
        print(f"  Fully diluted: {result['fully_diluted']}")
        print()
        print(f"  {'Stakeholder':<25} {'Type':<12} {'Shares':>10} {'Vested':>10} {'%':>8}")
        print(f"  {'-'*25} {'-'*12} {'-'*10} {'-'*10} {'-'*8}")
        for sh in result["stakeholders"]:
            print(f"  {sh['name']:<25} {sh['type']:<12} {sh['shares']:>10,} {sh['vested']:>10,} {sh['percentage']:>7.2f}%")

    elif args.cmd == "scenario":
        store = CapTableStore()
        company_id = args.company_id
        stakeholders = store.get_stakeholders(company_id)
        sh_list = []
        for s in stakeholders:
            sd = {k: v for k, v in s.items() if k in Stakeholder.__dataclass_fields__}
            sd["type"] = StakeholderType(sd["type"]) if isinstance(sd.get("type"), str) else sd.get("type")
            sh_list.append(Stakeholder(**sd))
        grants = store.get_grants(company_id)
        total_shares = sum(g["quantity"] for g in grants if g["status"] == "active")
        store.close()

        from .dilution import Shareholder as DilShareholder
        dil_shareholders = [DilShareholder(name=s["name"], shares=0, type=s["type"]) for s in stakeholders]
        # Add existing shares from grants
        for g in grants:
            if g["status"] == "active":
                for sh in dil_shareholders:
                    if sh.name == next((s["name"] for s in stakeholders if s["id"] == g["stakeholder_id"]), ""):
                        sh.shares += g["quantity"]

        scenario = DilutionScenario(
            name=args.name,
            pre_money_valuation=args.pre_money,
            investment_amount=args.investment,
            new_option_pool_pct=args.option_pool,
            existing_shares=total_shares,
        )
        result = calculate_dilution(scenario, dil_shareholders)
        print(f"\nScenario: {result.scenario_name}")
        print(f"  Pre-money: ${result.pre_money_valuation:,.0f}")
        print(f"  Investment: ${result.investment_amount:,.0f}")
        print(f"  Post-money: ${result.post_money_valuation:,.0f}")
        print(f"  Price per share: ${result.price_per_share:.4f}")
        print(f"  New shares issued: {result.new_shares_issued:,}")
        print()
        print(f"  {'Stakeholder':<25} {'Before':>8} {'After':>8} {'Change':>8}")
        print(f"  {'-'*25} {'-'*8} {'-'*8} {'-'*8}")
        for name in result.ownership_before:
            before = result.ownership_before[name]
            after = result.ownership_after.get(name, 0)
            change = result.dilution_impact.get(name, 0)
            print(f"  {name:<25} {before:>7.2f}% {after:>7.2f}% {change:>+7.2f}%")

    elif args.cmd == "waterfall":
        store = CapTableStore()
        company_id = args.company_id
        stakeholders = store.get_stakeholders(company_id)
        grants = store.get_grants(company_id)
        store.close()

        from .dilution import Shareholder as DilShareholder
        sh_list = []
        for s in stakeholders:
            shares = sum(g["quantity"] for g in grants if g["stakeholder_id"] == s["id"] and g["status"] == "active")
            sh_list.append(DilShareholder(name=s["name"], shares=shares, type=s["type"]))

        result = waterfall_analysis(args.exit_price, sh_list, [])
        print(f"\nExit Waterfall (exit price: ${result['total_proceeds']:,.0f}):")
        print(f"  Total shares: {result['total_shares']:,}")
        print()
        print(f"  {'Stakeholder':<25} {'Type':<12} {'Shares':>10} {'%':>8} {'Proceeds':>12}")
        print(f"  {'-'*25} {'-'*12} {'-'*10} {'-'*8} {'-'*12}")
        for d in result["distribution"]:
            print(f"  {d['name']:<25} {d['type']:<12} {d['shares']:>10,} {d['percentage']:>7.2f}% ${d['proceeds']:>11,.2f}")

    elif args.cmd == "vesting":
        store = CapTableStore()
        grants = store.get_grants()
        grant = next((g for g in grants if g["id"] == args.grant_id), None)
        if not grant:
            print("Grant not found.")
            store.close()
            return
        schedules = store.conn.execute("SELECT * FROM vesting_schedules WHERE id = ?", [grant["vesting_schedule_id"]]).fetchall()
        schedule = None
        if schedules:

            cols = [d[0] for d in store.conn.description]
            sd = dict(zip(cols, schedules[0]))
            schedule = VestingSchedule(id=sd["id"], type=VestingType(sd["type"]), cliff_months=sd["cliff_months"], vesting_months=sd["vesting_months"])
        store.close()

        g = EquityGrant(**{k: v for k, v in grant.items() if k in EquityGrant.__dataclass_fields__})
        result = calculate_vested(g, schedule, args.date or date.today().isoformat())
        print(f"Grant {result.grant_id}:")
        print(f"  Total: {g.quantity:,}")
        print(f"  Vested: {result.vested:,}")
        print(f"  Unvested: {result.unvested:,}")

    elif args.cmd == "web":
        import os
        os.environ["YORAITO_PORT"] = args.port
        from yoraito_captable.web.app import main as web_main
        web_main()

    elif args.cmd == "mcp":
        from yoraito_captable.mcp_server import main as mcp_main
        mcp_main()

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
