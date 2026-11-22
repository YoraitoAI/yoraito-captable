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
    sc_add.add_argument("--issue-price", type=float, default=0.0, help="preferred: original issue price per share")
    sc_add.add_argument("--liquidation-pref", type=float, default=1.0, help="preferred: liquidation preference multiple")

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
    g_issue.add_argument("--vesting", default="4y1c", choices=["4y1c", "4y", "immediate", "none"],
                         help="4y1c: monthly over --months after a --cliff cliff; 4y: monthly over --months, no cliff; "
                              "immediate/none: fully vested when issued")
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

    # convertible note
    note = sub.add_parser("note", help="Manage convertible notes")
    note_sub = note.add_subparsers(dest="action")
    note_add = note_sub.add_parser("add", help="Add convertible note")
    note_add.add_argument("company_id")
    note_add.add_argument("investor_id")
    note_add.add_argument("principal", type=float)
    note_add.add_argument("--interest", type=float, default=0.0, help="simple annual interest as a fraction, 0.08 for 8%%")
    note_add.add_argument("--date", default="", help="issue date, YYYY-MM-DD (interest accrues from it)")
    note_add.add_argument("--maturity", default="")
    note_add.add_argument("--cap", type=float, default=None)
    note_add.add_argument("--discount", type=float, default=None, help="as a fraction, 0.2 for 20%%")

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
    own.add_argument("--fully-diluted", action=argparse.BooleanOptionalAction, default=True,
                     help="count options, RSUs, SAFEs and notes (default); --no-fully-diluted counts issued shares only")
    own.add_argument("--round-price", type=float, default=None, help="price per share of a priced round, for SAFE and note discounts")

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

    # changes
    ch = sub.add_parser("changes", help="Show the change log: every write, latest first")
    ch.add_argument("company_id")
    ch.add_argument("--limit", type=int, default=50)

    args = parser.parse_args(argv)

    import uuid
    def gen_id():
        return str(uuid.uuid4())[:8]

    if args.cmd == "company" and args.action == "create":
        store = CapTableStore(source="cli")
        company = Company(id=gen_id(), name=args.name, incorporation_date=args.date, jurisdiction=args.jurisdiction, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_company(company)
        store.close()
        print(f"Created company: {company.name} (id: {company.id})")

    elif args.cmd == "stakeholder" and args.action == "add":
        store = CapTableStore(source="cli")
        sh = Stakeholder(id=gen_id(), company_id=args.company_id, name=args.name, type=StakeholderType(args.type), email=args.email, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_stakeholder(sh)
        store.close()
        print(f"Added stakeholder: {sh.name} ({sh.type.value})")

    elif args.cmd == "share-class" and args.action == "add":
        store = CapTableStore(source="cli")
        sc = ShareClass(id=gen_id(), company_id=args.company_id, name=args.name, type=ShareClassType(args.type), par_value=args.par_value,
                        issue_price=args.issue_price, liquidation_pref=args.liquidation_pref, created_at=__import__("datetime").datetime.now().isoformat())
        store.save_share_class(sc)
        store.close()
        print(f"Added share class: {sc.name} ({sc.type.value})")

    elif args.cmd == "grant" and args.action == "issue":
        store = CapTableStore(source="cli")
        from .records import vesting_preset
        vs = vesting_preset(args.vesting, args.cliff, args.months)
        vesting_id = None
        if vs is not None:
            store.save_vesting_schedule(vs)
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
        store = CapTableStore(source="cli")
        safe = SAFE(id=gen_id(), company_id=args.company_id, investor_id=args.investor_id,
                    amount=args.amount, cap=args.cap, discount=args.discount,
                    date=args.date or date.today().isoformat(), type=SAFEType(args.type),
                    created_at=__import__("datetime").datetime.now().isoformat())
        store.save_safe(safe)
        store.close()
        print(f"Added SAFE: ${safe.amount:,.2f} from {safe.investor_id} (id: {safe.id})")

    elif args.cmd == "note" and args.action == "add":
        from .models import ConvertibleNote
        store = CapTableStore(source="cli")
        note = ConvertibleNote(id=gen_id(), company_id=args.company_id, investor_id=args.investor_id, principal=args.principal,
                               interest_rate=args.interest, issue_date=args.date or date.today().isoformat(),
                               maturity_date=args.maturity, conversion_cap=args.cap, conversion_discount=args.discount,
                               created_at=__import__("datetime").datetime.now().isoformat())
        store.save_note(note)
        store.close()
        print(f"Added note: {note.principal:,.2f} from {note.investor_id} (id: {note.id})")

    elif args.cmd == "valuation" and args.action == "add":
        store = CapTableStore(source="cli")
        val = Valuation(id=gen_id(), company_id=args.company_id, date=args.date or date.today().isoformat(),
                        fmv_per_share=args.fmv, provider=args.provider, methodology=args.methodology,
                        created_at=__import__("datetime").datetime.now().isoformat())
        store.save_valuation(val)
        store.close()
        print(f"Added valuation: FMV ${val.fmv_per_share:.4f}/share (id: {val.id})")

    elif args.cmd == "ownership":
        store = CapTableStore(source="cli")
        company_id = args.company_id
        from .records import load_company
        records = load_company(store, company_id)
        store.close()

        result = calculate_ownership(company_id, records.stakeholders, records.share_classes, records.grants,
                                     records.vesting_schedules, records.safes, records.notes, records.valuations,
                                     args.date, args.fully_diluted, args.round_price)
        print(f"\nOwnership Summary (as of {result['as_of_date']}):")
        print(f"  Issued shares: {result['total_issued']:,}")
        print(f"  Fully diluted shares: {result['total_fully_diluted']:,}")
        print(f"  Percentages of: {'fully diluted' if result['fully_diluted'] else 'issued'} shares")
        print()
        print(f"  {'Stakeholder':<25} {'Type':<12} {'Shares':>10} {'Vested':>10} {'%':>8}")
        print(f"  {'-'*25} {'-'*12} {'-'*10} {'-'*10} {'-'*8}")
        for sh in result["stakeholders"]:
            print(f"  {sh['name']:<25} {sh['type']:<12} {sh['shares']:>10,} {sh['vested']:>10,} {sh['percentage']:>7.2f}%")
        for entry in result["convertibles"]:
            if entry.get("remark"):
                print(f"  Note: {entry['kind'].upper()} {entry['id']} {entry['remark']}.")

    elif args.cmd == "scenario":
        from .records import load_company, scenario_holders
        store = CapTableStore(source="cli")
        records = load_company(store, args.company_id)
        store.close()
        dil_shareholders, total_shares = scenario_holders(records)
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
        print(f"  New option pool shares: {result.new_option_pool_shares:,}")
        print()
        print(f"  {'Stakeholder':<25} {'Before':>8} {'After':>8} {'Change':>8}")
        print(f"  {'-'*25} {'-'*8} {'-'*8} {'-'*8}")
        for name in dict.fromkeys([*result.ownership_before, *result.ownership_after]):
            before = result.ownership_before.get(name, 0.0)
            after = result.ownership_after.get(name, 0.0)
            change = round(after - before, 2)
            print(f"  {name:<25} {before:>7.2f}% {after:>7.2f}% {change:>+7.2f}%")

    elif args.cmd == "waterfall":
        from .records import load_company, waterfall_holders
        store = CapTableStore(source="cli")
        records = load_company(store, args.company_id)
        store.close()
        sh_list = waterfall_holders(records)
        result = waterfall_analysis(args.exit_price, sh_list)
        print(f"\nExit Waterfall (exit price: ${result['total_proceeds']:,.0f}):")
        print(f"  Total shares: {result['total_shares']:,}")
        print()
        print(f"  {'Stakeholder':<25} {'Type':<12} {'Shares':>10} {'%':>8} {'Proceeds':>12}")
        print(f"  {'-'*25} {'-'*12} {'-'*10} {'-'*8} {'-'*12}")
        for d in result["distribution"]:
            print(f"  {d['name']:<25} {d['type']:<12} {d['shares']:>10,} {d['percentage']:>7.2f}% ${d['proceeds']:>11,.2f}")

    elif args.cmd == "vesting":
        store = CapTableStore(source="cli")
        grants = store.get_grants()
        grant = next((g for g in grants if g["id"] == args.grant_id), None)
        if not grant:
            print("Grant not found.")
            store.close()
            return
        from .records import to_record
        rows = store.get_vesting_schedules([grant["vesting_schedule_id"]]) if grant["vesting_schedule_id"] else []
        schedule = to_record(VestingSchedule, rows[0]) if rows else None
        store.close()

        g = to_record(EquityGrant, grant)
        result = calculate_vested(g, schedule, args.date or date.today().isoformat())
        print(f"Grant {result.grant_id}:")
        print(f"  Total: {g.quantity:,}")
        print(f"  Vested: {result.vested:,}")
        print(f"  Unvested: {result.unvested:,}")

    elif args.cmd == "changes":
        store = CapTableStore(source="cli")
        rows = store.get_changes(args.company_id, args.limit)
        store.close()
        if not rows:
            print("No changes recorded.")
        for row in rows:
            print(f"  {str(row['changed_at'])[:19]}  {row['source']:<7} {row['action']:<6} {row['entity']:<16} {row['entity_id']}")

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
