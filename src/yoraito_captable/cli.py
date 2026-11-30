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
from .vesting import calculate_vested, parse_date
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
    c_create.add_argument("--jurisdiction", default="US", help="US (the only one supported for now)")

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
    sc_add.add_argument("--conversion-ratio", type=float, default=1.0, help="preferred: common shares per preferred share on conversion")
    sc_add.add_argument("--authorized", type=int, default=0, help="shares the charter authorizes for the class")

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
    g_issue.add_argument("--vesting-start", default="", help="YYYY-MM-DD; defaults to the grant date")
    g_issue.add_argument("--board-approval", default="", help="board approval date, YYYY-MM-DD")
    g_issue.add_argument("--expires", default="", help="expiration date, YYYY-MM-DD")
    g_issue.add_argument("--plan", default="", help="the equity plan (option pool) the grant is drawn from")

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
    val_add.add_argument("--shares", type=int, default=0, help="the fully diluted shares the report valued")
    val_add.add_argument("--equity-value", type=float, default=0.0, help="the value of all equity the report concluded")

    # ownership
    own = sub.add_parser("ownership", help="Show ownership summary")
    own.add_argument("company_id")
    own.add_argument("--date", default="")
    own.add_argument("--fully-diluted", action=argparse.BooleanOptionalAction, default=True,
                     help="count options, RSUs, SAFEs and notes (default); --no-fully-diluted counts issued shares only")
    own.add_argument("--round-price", type=float, default=None, help="price per share of a priced round, for SAFE and note discounts")
    own.add_argument("--include-pool", action="store_true", help="add each plan's available pool to the fully diluted total")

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

    # equity plans (option pools), rounds, stock issuances
    plan = sub.add_parser("plan", help="Equity plans: the option pool grants are drawn from")
    plan_sub = plan.add_subparsers(dest="action")
    plan_add = plan_sub.add_parser("add", help="Add an equity plan with its authorized shares")
    plan_add.add_argument("company_id")
    plan_add.add_argument("name")
    plan_add.add_argument("authorized", type=int, help="shares authorized for the plan")
    plan_add.add_argument("--share-class", default="", help="class issued on exercise (usually Common)")
    plan_add.add_argument("--board-approval", default="", help="board approval date, YYYY-MM-DD")

    rnd = sub.add_parser("round", help="Financing rounds")
    rnd_sub = rnd.add_subparsers(dest="action")
    rnd_add = rnd_sub.add_parser("add", help="Add a priced round")
    rnd_add.add_argument("company_id")
    rnd_add.add_argument("name")
    rnd_add.add_argument("--date", default="", help="close date, YYYY-MM-DD")
    rnd_add.add_argument("--price", type=float, default=0.0, help="price per share")
    rnd_add.add_argument("--pre-money", type=float, default=0.0)
    rnd_add.add_argument("--share-class", default="", help="the class issued in the round")

    iss = sub.add_parser("issuance", help="Stock issued outright (founder stock, a round's preferred)")
    iss_sub = iss.add_subparsers(dest="action")
    iss_add = iss_sub.add_parser("add", help="Issue shares with the price paid")
    iss_add.add_argument("company_id")
    iss_add.add_argument("stakeholder_id")
    iss_add.add_argument("share_class_id")
    iss_add.add_argument("quantity", type=int)
    iss_add.add_argument("--price", type=float, default=0.0, help="price paid per share (defaults to the round's price)")
    iss_add.add_argument("--date", default="", help="issue date (defaults to the round's close date, else today)")
    iss_add.add_argument("--certificate", default="", help="certificate number, unique in the company")
    iss_add.add_argument("--round", default="", help="the round the shares were issued in")
    iss_add.add_argument("--board-approval", default="", help="board approval date, YYYY-MM-DD")

    txn = sub.add_parser("transaction", help="Exercises, cancellations, repurchases and transfers")
    txn_sub = txn.add_subparsers(dest="action")

    ex = sub.add_parser("exercise", help="Exercise vested options of a grant")
    ex.add_argument("grant_id")
    ex.add_argument("quantity", type=int)
    ex.add_argument("--date", default="")
    ex.add_argument("--note", default="")
    cn = sub.add_parser("cancel", help="Cancel what is left of a grant, or cancel issued shares")
    cn.add_argument("security_id", help="a grant id or a stock issuance id")
    cn.add_argument("quantity", type=int, nargs="?", default=0, help="defaults to everything left")
    cn.add_argument("--date", default="")
    cn.add_argument("--expire", action="store_true", help="record unexercised options expiring instead")
    cn.add_argument("--from", dest="from_stakeholder", default="", help="holder of transferred issuance shares")
    cn.add_argument("--note", default="")
    rp = sub.add_parser("repurchase", help="Buy back restricted stock or issued shares")
    rp.add_argument("security_id")
    rp.add_argument("quantity", type=int)
    rp.add_argument("--price", type=float, default=0.0)
    rp.add_argument("--date", default="")
    rp.add_argument("--from", dest="from_stakeholder", default="")
    rp.add_argument("--note", default="")
    tr = sub.add_parser("transfer", help="Move issued shares to another stakeholder")
    tr.add_argument("issuance_id")
    tr.add_argument("to_stakeholder_id")
    tr.add_argument("quantity", type=int)
    tr.add_argument("--price", type=float, default=0.0)
    tr.add_argument("--date", default="")
    tr.add_argument("--from", dest="from_stakeholder", default="")
    tr.add_argument("--note", default="")

    ed = sub.add_parser("edit", help="Correct a stakeholder, share class, plan, round or valuation")
    ed.add_argument("what", choices=["stakeholders", "share-classes", "plans", "rounds", "valuations"])
    ed.add_argument("record_id")
    ed.add_argument("--set", action="append", default=[], metavar="FIELD=VALUE",
                    help="a field to change, e.g. --set name=\"Ana Ruiz\" --set authorized_shares=1500000")
    rm_ = sub.add_parser("delete", help="Delete a record entered by mistake (refused when anything refers to it)")
    rm_.add_argument("what", choices=["stakeholders", "share-classes", "plans", "rounds", "valuations", "grants", "issuances",
                                      "safes", "notes", "drafts"])
    rm_.add_argument("record_id")

    imp = sub.add_parser("import", help="Load a cap table from the import workbook (.xlsx) or one .csv; previews unless --commit")
    imp.add_argument("company_id")
    imp.add_argument("file")
    imp.add_argument("--sheet", default="", help="for a .csv: which sheet it is (Stakeholders, Stock, Grants...)")
    imp.add_argument("--commit", action="store_true", help="save the import; only when every row passes")
    tpl = sub.add_parser("import-template", help="Write the import workbook template")
    tpl.add_argument("file", nargs="?", default="cap-table-import-template.xlsx")

    a718 = sub.add_parser("asc718", help="Stock compensation expense (ASC 718) by period")
    a718.add_argument("company_id")
    a718.add_argument("--from", dest="start", required=True)
    a718.add_argument("--to", dest="end", required=True)
    a718.add_argument("--period", default="quarter", choices=["month", "quarter", "year"])
    a718.add_argument("--volatility", type=float, default=0.6, help="a fraction: 0.6 for 60%%")
    a718.add_argument("--rate", type=float, default=0.04, help="risk-free rate, a fraction")
    a718.add_argument("--contractual-years", type=float, default=10.0)
    a718.add_argument("--file", default="", help="also write the .xlsx")

    st = sub.add_parser("statement", help="Write a holder's equity statement (HTML; print it to PDF to send)")
    st.add_argument("company_id")
    st.add_argument("stakeholder_id")
    st.add_argument("file")
    st.add_argument("--date", default="")
    ap = sub.add_parser("approve", help="Record a grant's board approval and the holder's acceptance, with the signed documents")
    ap.add_argument("grant_id")
    ap.add_argument("--board-date", default="")
    ap.add_argument("--accepted", default="", help="date the holder accepted, YYYY-MM-DD")
    ap.add_argument("--consent", default="", help="board consent file to keep with the grant")
    ap.add_argument("--agreement", default="", help="signed grant agreement file to keep with the grant")

    rep = sub.add_parser("report", help="Write a report as .xlsx: captable, ledger, vesting or stakeholders")
    rep.add_argument("company_id")
    rep.add_argument("name", choices=["captable", "ledger", "vesting", "stakeholders"])
    rep.add_argument("file")
    rep.add_argument("--date", default="")
    rep.add_argument("--include-pool", action="store_true")

    rm = sub.add_parser("round-model", help="Model a priced round: price, conversions, pool top-up, before and after")
    rm.add_argument("company_id")
    rm.add_argument("--investment", type=float, required=True)
    rm.add_argument("--pre-money", type=float, required=True)
    rm.add_argument("--pool", type=float, default=0.0, help="the pool as a % of the post-money shares")
    rm.add_argument("--exit", type=float, default=0.0, help="also show the waterfall of an exit at this value after the round")
    rm.add_argument("--date", default="")
    rm.add_argument("--no-terms", action="store_true", help="dilute everyone equally, ignoring holders' protection terms")

    terms = sub.add_parser("terms", help="Set what protects a stakeholder from dilution (pro rata, anti-dilution, fixed %%)")
    terms.add_argument("company_id")
    terms.add_argument("stakeholder_id")
    terms.add_argument("--pro-rata", action=argparse.BooleanOptionalAction, default=None,
                       help="may buy their percentage of a new round")
    terms.add_argument("--anti-dilution", default=None,
                       help="none, broad_weighted_average, narrow_weighted_average or full_ratchet (in a down round)")
    terms.add_argument("--fixed-percentage", type=float, default=None, help="kept at this %% of fully diluted by top-ups")
    terms.add_argument("--until-raised", type=float, default=None, help="the fixed percentage ends once this much is raised (0: never)")
    terms.add_argument("--lock-up", default=None, help="may not sell before this date (YYYY-MM-DD)")
    terms.add_argument("--note", default=None, help="where the terms come from")

    comp = sub.add_parser("compliance", help="ISO $100K limit, Rule 701, 409A and Form 3921 checks")
    comp.add_argument("company_id")
    comp.add_argument("--date", default="")
    f3921 = sub.add_parser("form3921", help="Write the Form 3921 data for a year's ISO exercises (.xlsx)")
    f3921.add_argument("company_id")
    f3921.add_argument("year", type=int)
    f3921.add_argument("file")

    oc = sub.add_parser("ocf", help="Open Cap Table Format 1.2.0: export a company, or import a package")
    oc_sub = oc.add_subparsers(dest="action")
    oc_out = oc_sub.add_parser("export", help="Write the company as an OCF .zip")
    oc_out.add_argument("company_id")
    oc_out.add_argument("file")
    oc_in = oc_sub.add_parser("import", help="Read an OCF .zip into a company; previews unless --commit")
    oc_in.add_argument("company_id")
    oc_in.add_argument("file")
    oc_in.add_argument("--commit", action="store_true")

    dr = sub.add_parser("draft", help="Issue equity in drafts: load grants, check them, then issue them all")
    dr_sub = dr.add_subparsers(dest="action")
    dr_new = dr_sub.add_parser("create", help="Start a draft")
    dr_new.add_argument("company_id")
    dr_new.add_argument("name", nargs="?", default="")
    dr_new.add_argument("--plan", default="")
    dr_load = dr_sub.add_parser("load", help="Replace a draft's rows from a CSV file (header row; names or ids)")
    dr_load.add_argument("draft_id")
    dr_load.add_argument("csv_file")
    dr_check = dr_sub.add_parser("check", help="Errors, warnings and the before/after impact; nothing is saved")
    dr_check.add_argument("draft_id")
    dr_issue = dr_sub.add_parser("issue", help="Issue every grant in the draft, or none if a row has an error")
    dr_issue.add_argument("draft_id")
    dr_doc = dr_sub.add_parser("agreement", help="Read a grant agreement (.docx, .pdf, .txt) and add the grant it describes to a draft")
    dr_doc.add_argument("draft_id")
    dr_doc.add_argument("file")
    dr_doc.add_argument("--ai", action="store_true", help="also ask the configured model (known stakeholder names are hidden)")
    dr_list = dr_sub.add_parser("list", help="List drafts")
    dr_list.add_argument("company_id")

    # list and show
    for name, what in (("company", "companies"), ("stakeholder", "stakeholders"), ("share-class", "share-classes"),
                       ("grant", "grants"), ("safe", "safes"), ("note", "notes"), ("valuation", "valuations"),
                       ("plan", "plans"), ("round", "rounds"), ("issuance", "issuances"), ("transaction", "transactions")):
        group = {"company": c_sub, "stakeholder": sh_sub, "share-class": sc_sub, "grant": g_sub, "safe": safe_sub,
                 "note": note_sub, "valuation": val_sub, "plan": plan_sub, "round": rnd_sub, "issuance": iss_sub,
                 "transaction": txn_sub}[name]
        listing = group.add_parser("list", help=f"List {what}")
        if name != "company":
            listing.add_argument("company_id")
        listing.add_argument("--json", action="store_true", help="print the rows as JSON")
    c_show = c_sub.add_parser("show", help="Show a company and how many of each record it has")
    c_show.add_argument("company_id")
    g_show = g_sub.add_parser("show", help="Show one grant with its vesting today")
    g_show.add_argument("grant_id")
    g_show.add_argument("--date", default="")

    args = parser.parse_args(argv)
    from . import service
    try:
        if args.cmd == "draft":
            _draft_command(args)
            return
        if args.cmd in ("edit", "delete"):
            _correction_command(args)
            return
        if args.cmd == "asc718":
            from .asc718 import expense, expense_xlsx
            from .records import load_company
            store = CapTableStore(source="cli")
            try:
                company = service.get_company(store, args.company_id)
                records = load_company(store, args.company_id)
            finally:
                store.close()
            report = expense(records, args.start, args.end, args.period, args.volatility, args.rate, args.contractual_years)
            for period, total in zip(report["periods"], report["totals"]):
                print(f"  {period['start']} to {period['end']}  ${total:>14,.2f}")
            print(f"  Total                     ${sum(report['totals']):>14,.2f}")
            for problem in report["problems"]:
                print(f"  Not valued: {problem}")
            if args.file:
                Path(args.file).write_bytes(expense_xlsx(records, company.name, report))
                print(f"Wrote {args.file}")
            return
        if args.cmd in ("statement", "approve"):
            from .statements import record_approval, statement_html
            from .records import load_company
            store = CapTableStore(source="cli")
            try:
                if args.cmd == "approve":
                    files = {k: (Path(v).name, Path(v).read_bytes()) for k, v in (("consent", args.consent), ("agreement", args.agreement)) if v}
                    g = record_approval(store, args.grant_id, args.board_date, args.accepted, files.get("consent"), files.get("agreement"))
                    print(f"Grant {g.id}: board approval {g.board_approval_date or '-'}, accepted {g.accepted_date or '-'}"
                          f"{', consent kept' if g.board_consent_document else ''}{', agreement kept' if g.agreement_document else ''}")
                    return
                company = service.get_company(store, args.company_id)
                records = load_company(store, args.company_id)
            finally:
                store.close()
            on = parse_date(args.date) if args.date else date.today()
            Path(args.file).write_text(statement_html(records, company, args.stakeholder_id, on), encoding="utf-8")
            print(f"Wrote {args.file} (as of {on.isoformat()})")
            return
        if args.cmd == "report":
            from .records import load_company
            from .reports import report_xlsx
            store = CapTableStore(source="cli")
            try:
                company = service.get_company(store, args.company_id)
                records = load_company(store, args.company_id)
            finally:
                store.close()
            on = parse_date(args.date) if args.date else date.today()
            Path(args.file).write_bytes(report_xlsx(args.name, records, args.company_id, company.name, on, args.include_pool))
            print(f"Wrote {args.file} ({args.name}, as of {on.isoformat()})")
            return
        if args.cmd == "round-model":
            _round_model_command(args)
            return
        if args.cmd == "terms":
            store = CapTableStore(source="cli")
            try:
                t = service.set_holder_terms(store, args.company_id, args.stakeholder_id, args.pro_rata, args.anti_dilution,
                                             args.fixed_percentage, args.until_raised, args.lock_up, args.note)
            finally:
                store.close()
            print(f"Terms for {args.stakeholder_id}: pro rata {'yes' if t.pro_rata else 'no'}; anti-dilution {t.anti_dilution}; "
                  f"fixed {t.fixed_percentage:g}%" + (f" until ${t.fixed_until_raised:,.0f} raised" if t.fixed_until_raised else "")
                  + (f"; lock-up until {t.lock_up_until}" if t.lock_up_until else ""))
            return
        if args.cmd in ("compliance", "form3921"):
            _compliance_command(args)
            return
        if args.cmd == "ocf":
            _ocf_command(args)
            return
        if args.cmd in ("import", "import-template"):
            _import_command(args)
            return
        if _dispatch_write(args, service):
            return
        if getattr(args, "action", None) == "list":
            _print_listing(args, service)
            return
        if getattr(args, "action", None) == "show":
            _print_show(args, service)
            return
    except service.CapTableError as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from None

    if args.cmd == "ownership":
        store = CapTableStore(source="cli")
        company_id = args.company_id
        from .records import load_company
        records = load_company(store, company_id)
        store.close()

        from .records import ownership_of
        result = ownership_of(records, company_id, args.date, args.fully_diluted, args.round_price, args.include_pool)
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
        for pool in result.get("pools", []):
            counted = " (counted in fully diluted)" if result.get("include_unallocated_pool") and result["fully_diluted"] else ""
            print(f"  Pool {pool['name']}: {pool['authorized']:,} authorized, {pool['outstanding']:,} outstanding, "
                  f"{pool['exercised']:,} exercised, {pool['available']:,} available{counted}")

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


def _round_model_command(args) -> None:
    from .records import load_company
    from .rounds import model_round, waterfall
    store = CapTableStore(source="cli")
    try:
        records = load_company(store, args.company_id)
    finally:
        store.close()
    r = model_round(records, args.investment, args.pre_money, args.pool, args.date, apply_terms=not args.no_terms)
    print(f"Price per share ${r['price_per_share']:.6f}; post-money ${r['post_money']:,.0f}")
    print(f"New money {r['new_money_shares']:,} shares; pool top-up {r['pool_top_up']:,} (pool {r['pool_after']:,}); "
          f"post-money shares {r['post_money_shares']:,}")
    for c in r["conversions"]:
        print(f"  {c['kind'].upper()} {c['investor']}: ${c['amount']:,.2f} -> {c['shares']:,} shares at ${c['conversion_price'] or 0:.6f}")
    print(f"  {'Holder':<28} {'Today':>12} {'%':>7} {'After':>12} {'%':>7}")
    for h in r["holders"]:
        print(f"  {h['name']:<28} {h['shares_today']:>12,} {h['percentage_today']:>6.2f}% {h['shares_after']:>12,} {h['percentage_after']:>6.2f}%")
        for note in h.get("protection", []):
            print(f"      {note}")
    if args.exit:
        w = waterfall(records, args.exit, args.date, r)
        print(f"Exit at ${args.exit:,.0f} after the round (price per common share ${w['price_per_common_share']:.4f}):")
        for row in w["distribution"]:
            print(f"  {row['name']:<36} ${row['proceeds']:>16,.2f}{'  converted' if row['converted'] else ''}")


def _compliance_command(args) -> None:
    from . import compliance, service
    from .records import load_company
    store = CapTableStore(source="cli")
    try:
        company = service.get_company(store, args.company_id)
        records = load_company(store, args.company_id)
    finally:
        store.close()
    if args.cmd == "form3921":
        Path(args.file).write_bytes(compliance.form_3921_xlsx(records, company.name, args.year))
        print(f"Wrote {args.file}: {len(compliance.form_3921(records, args.year))} ISO exercise(s) in {args.year}")
        return
    report = compliance.tracker(records, parse_date(args.date) if args.date else date.today())
    v = report["valuation"]
    print(f"409A: {v['status']}" + (f" ({v['date']}, {v['age_months']} months)" if v["date"] else ""))
    if not report["iso_over"]:
        print("ISO $100,000 limit: no one over")
    for row in report["iso_over"]:
        print(f"ISO $100,000 limit: {row['name']} {row['year']}: ${row['value']:,.2f} first exercisable; "
              f"{row['excess_shares']:,} shares (${row['excess_value']:,.2f}) are NSOs")
    r = report["rule_701"]
    best = r["largest_12_months"]
    print(f"Rule 701: largest 12 months ${best['amount']:,.2f} ({best['shares']:,} shares, {best['start']} to {best['end']}). {r['message']}")
    if r["disclosure_required"]:
        print(f"  {r['disclosure_message']}")
    f = report["form_3921"]
    print(f"Form 3921 {f['year']}: {len(f['rows'])} ISO exercise(s); due {f['due']}")


def _ocf_command(args) -> None:
    from . import ocf
    store = CapTableStore(source="cli")
    try:
        if args.action == "export":
            Path(args.file).write_bytes(ocf.export_zip(store, args.company_id))
            print(f"Wrote {args.file} (OCF {ocf.OCF_VERSION})")
            return
        outcome = ocf.preview(store, args.company_id, ocf.read_package(Path(args.file).read_bytes()), commit=args.commit)
    finally:
        store.close()
    print(f"  OCF {outcome['ocf_version']}, issuer {outcome['issuer']}")
    for kind, count in outcome["added"].items():
        print(f"  {kind:<20} {count:>5}")
    for problem in outcome["problems"]:
        print(f"  Problem: {problem}")
    if outcome["imported"]:
        print("Imported.")
    elif outcome["ok"]:
        print("No problems. Nothing saved yet; run again with --commit to import.")
    else:
        print(f"{len(outcome['problems'])} problem(s). Nothing was saved.")
        raise SystemExit(1)


def _import_command(args) -> None:
    from . import importer
    if args.cmd == "import-template":
        Path(args.file).write_bytes(importer.template_xlsx())
        print(f"Wrote {args.file}")
        return
    path = Path(args.file)
    if path.suffix.lower() == ".csv":
        if not importer._sheet_for(args.sheet):
            raise SystemExit("Error: a .csv holds one kind of record; give --sheet (for example --sheet Grants)")
        workbook = importer.read_csv(path.read_text(encoding="utf-8-sig"), importer._sheet_for(args.sheet))
    else:
        workbook = importer.read_xlsx(path.read_bytes())
    store = CapTableStore(source="cli")
    try:
        outcome = importer.preview(store, args.company_id, workbook, commit=args.commit)
    finally:
        store.close()
    for sheet in outcome["sheets"]:
        print(f"  {sheet['sheet']:<14} {sheet['added']:>4} of {sheet['rows']} row(s)")
        for problem in sheet["problems"]:
            for message in problem["errors"]:
                print(f"    row {problem['row']}: {message}")
    for name in outcome["unknown_sheets"]:
        print(f"  Sheet {name!r} was not read: its name is not one of the template's")
    if outcome["ok"]:
        result = outcome["result"]
        print(f"  Result: {result['outstanding']:,} outstanding, {result['fully_diluted']:,} fully diluted, {result['stakeholders']} holder(s)")
    if outcome["imported"]:
        print("Imported.")
    elif outcome["ok"]:
        print("No errors. Nothing saved yet; run again with --commit to import.")
    else:
        print(f"{outcome['errors']} error(s). Nothing was saved.")
        raise SystemExit(1)


def _correction_command(args) -> None:
    import inspect
    from . import drafts, service
    store = CapTableStore(source="cli")
    try:
        if args.cmd == "delete":
            if args.what == "drafts":
                drafts.delete_draft(store, args.record_id)
            else:
                service.delete_record(store, args.what, args.record_id)
            print(f"Deleted {args.what[:-1].replace('-', ' ')} {args.record_id}")
            return
        function = service.UPDATES[args.what]
        params = inspect.signature(function).parameters
        values = {}
        for item in args.set:
            field, _, raw = item.partition("=")
            if field not in params or field in ("store", "company_id") or field == next(iter(list(params)[1:])):
                raise service.CapTableError(f"{field!r} is not a field of {args.what}; use one of "
                                            + ", ".join(p for p in list(params)[2:] if p != "company_id"))
            kind = params[field].annotation
            values[field] = int(raw) if "int" in str(kind) else float(raw) if "float" in str(kind) else raw
        if not values:
            raise service.CapTableError("nothing to change; give --set FIELD=VALUE")
        record = function(store, args.record_id, **values)
        print(f"Saved {args.what[:-1].replace('-', ' ')} {record.id}: " + ", ".join(f"{k}={v}" for k, v in values.items()))
    finally:
        store.close()


def _draft_command(args) -> None:
    from . import drafts
    store = CapTableStore(source="cli")
    try:
        if args.action == "create":
            draft = drafts.create_draft(store, args.company_id, args.name, args.plan)
            print(f"Created draft: {draft.name} (id: {draft.id})")
        elif args.action == "load":
            text = Path(args.csv_file).read_text(encoding="utf-8-sig")
            draft = drafts.save_rows(store, args.draft_id, drafts.parse_csv(text))
            print(f"Loaded {len(draft.rows)} row(s) into draft {draft.name}")
        elif args.action == "agreement":
            from .agreements import propose
            draft = drafts.get_draft(store, args.draft_id)
            proposal = propose(store, draft.company_id, Path(args.file).name, Path(args.file).read_bytes(), args.ai)
            for field, item in proposal["fields"].items():
                print(f"  {field:<20} {item['value']!s:<24} {item['by']}: \"{item['source'][:90]}\"")
            for note in proposal["notes"] + ([proposal["model_error"]] if proposal["model_error"] else []):
                print(f"  Note: {note}")
            if proposal["missing"]:
                print(f"  Not found: {', '.join(proposal['missing'])}")
            draft = drafts.save_rows(store, draft.id, draft.rows + [proposal["row"]])
            print(f"Added to draft {draft.name} ({len(draft.rows)} row(s)); check it before issuing")
        elif args.action == "list":
            for draft in drafts.list_drafts(store, args.company_id):
                print(f"  {draft.id}  {draft.status:<12} {len(draft.rows):>4} row(s)  {draft.name}")
        else:
            outcome = drafts.check_draft(store, args.draft_id) if args.action == "check" else drafts.issue_draft(store, args.draft_id)
            for row in outcome["rows"]:
                for message in row["errors"]:
                    print(f"  Row {row['row'] + 1} error: {message}")
                for message in row["warnings"]:
                    print(f"  Row {row['row'] + 1} warning: {message}")
            impact = outcome["impact"]
            print(f"  Fully diluted: {impact['fully_diluted_before']:,} -> {impact['fully_diluted_after']:,}")
            for pool in impact["pools"]:
                print(f"  {pool['name']} available: {pool['available_before']:,} -> {pool['available_after']:,}")
            for holder in impact["holders"][:10]:
                print(f"  {holder['name']}: {holder['percentage_before']:.2f}% -> {holder['percentage_after']:.2f}%")
            if args.action == "issue":
                print(f"Issued {len(outcome['issued'])} grant(s)")
            else:
                print("No errors; ready to issue" if outcome["ok"] else f"{outcome['errors']} error(s); fix them before issuing")
    finally:
        store.close()


def _dispatch_write(args, service) -> bool:
    """Run a write command through service.py. Returns False when the command is not a write."""
    writes = {
        ("company", "create"): lambda store: service.create_company(store, args.name, args.date, args.jurisdiction),
        ("stakeholder", "add"): lambda store: service.add_stakeholder(store, args.company_id, args.name, args.type, args.email),
        ("share-class", "add"): lambda store: service.add_share_class(store, args.company_id, args.name, args.type, args.par_value,
                                                                     args.issue_price, args.liquidation_pref, args.conversion_ratio,
                                                                     args.authorized),
        ("grant", "issue"): lambda store: service.issue_grant(store, args.company_id, args.stakeholder_id, args.share_class_id,
                                                             args.quantity, args.type, args.date, args.price, args.vesting,
                                                             args.cliff, args.months, args.vesting_start, args.board_approval, args.expires,
                                                             args.plan),
        ("safe", "add"): lambda store: service.add_safe(store, args.company_id, args.investor_id, args.amount, args.cap,
                                                       args.discount, args.date, args.type),
        ("note", "add"): lambda store: service.add_note(store, args.company_id, args.investor_id, args.principal, args.interest,
                                                       args.date, args.maturity, args.cap, args.discount),
        ("valuation", "add"): lambda store: service.add_valuation(store, args.company_id, args.fmv, args.date, args.provider,
                                                                 args.methodology, args.shares, args.equity_value),
        ("plan", "add"): lambda store: service.add_plan(store, args.company_id, args.name, args.authorized, args.share_class,
                                                       args.board_approval),
        ("round", "add"): lambda store: service.add_round(store, args.company_id, args.name, args.date, args.price,
                                                         args.pre_money, args.share_class),
        ("issuance", "add"): lambda store: service.issue_shares(store, args.company_id, args.stakeholder_id, args.share_class_id,
                                                               args.quantity, args.price, args.date, args.certificate, args.round,
                                                               args.board_approval),
        ("exercise", None): lambda store: service.exercise(store, args.grant_id, args.quantity, args.date, args.note),
        ("cancel", None): lambda store: service.cancel(store, args.security_id, args.quantity, args.date, args.note,
                                                      args.expire, args.from_stakeholder),
        ("repurchase", None): lambda store: service.repurchase(store, args.security_id, args.quantity, args.price, args.date,
                                                              args.from_stakeholder, args.note),
        ("transfer", None): lambda store: service.transfer(store, args.issuance_id, args.to_stakeholder_id, args.quantity,
                                                          args.date, args.price, args.from_stakeholder, args.note),
    }
    write = writes.get((args.cmd, getattr(args, "action", None)))
    if write is None:
        return False
    store = CapTableStore(source="cli")
    try:
        record = write(store)
    finally:
        store.close()
    messages = {
        "company": lambda r: f"Created company: {r.name} (id: {r.id})",
        "stakeholder": lambda r: f"Added stakeholder: {r.name} ({r.type.value}) (id: {r.id})",
        "share-class": lambda r: f"Added share class: {r.name} ({r.type.value}) (id: {r.id})",
        "grant": lambda r: f"Issued grant: {r.quantity} {r.grant_type.value} to stakeholder {r.stakeholder_id} (id: {r.id})",
        "safe": lambda r: f"Added SAFE: ${r.amount:,.2f} from {r.investor_id} (id: {r.id})",
        "note": lambda r: f"Added note: {r.principal:,.2f} from {r.investor_id} (id: {r.id})",
        "valuation": lambda r: f"Added valuation: FMV ${r.fmv_per_share:.4f}/share (id: {r.id})",
        "plan": lambda r: f"Added equity plan: {r.name} with {r.authorized_shares:,} shares authorized (id: {r.id})",
        "round": lambda r: f"Added round: {r.name} at {r.price_per_share:g} per share (id: {r.id})",
        "issuance": lambda r: f"Issued {r.quantity:,} shares to stakeholder {r.stakeholder_id} at {r.price_per_share:g}"
                              f"{' (certificate ' + r.certificate + ')' if r.certificate else ''} (id: {r.id})",
        "exercise": lambda r: f"Exercised {r.quantity:,} options of grant {r.security_id} on {r.date} at {r.price_per_share:g} (id: {r.id})",
        "cancel": lambda r: f"Recorded {r.kind.value} of {r.quantity:,} from {r.security_id} on {r.date} (id: {r.id})",
        "repurchase": lambda r: f"Repurchased {r.quantity:,} shares of {r.security_id} on {r.date} at {r.price_per_share:g} (id: {r.id})",
        "transfer": lambda r: f"Transferred {r.quantity:,} shares of {r.security_id} to stakeholder {r.to_stakeholder_id} on {r.date} (id: {r.id})",
    }
    print(messages[args.cmd](record))
    return True


_COLUMNS = {
    "companies": ["id", "name", "incorporation_date", "jurisdiction"],
    "stakeholders": ["id", "name", "type", "email"],
    "share-classes": ["id", "name", "type", "issue_price", "liquidation_pref", "conversion_ratio"],
    "grants": ["id", "stakeholder_id", "share_class_id", "grant_type", "quantity", "grant_date", "exercise_price", "status"],
    "safes": ["id", "investor_id", "amount", "cap", "discount", "type", "date", "status"],
    "notes": ["id", "investor_id", "principal", "interest_rate", "issue_date", "conversion_cap", "conversion_discount", "status"],
    "valuations": ["id", "date", "fmv_per_share", "provider"],
    "plans": ["id", "name", "authorized", "granted", "exercised", "returned", "outstanding", "available"],
    "rounds": ["id", "name", "close_date", "price_per_share", "pre_money", "share_class_id"],
    "issuances": ["id", "stakeholder_id", "share_class_id", "quantity", "price_per_share", "issue_date", "certificate", "round_id"],
    "transactions": ["id", "date", "kind", "security_id", "quantity", "price_per_share", "from_stakeholder_id", "to_stakeholder_id"],
}


def _print_listing(args, service) -> None:
    what = {"company": "companies", "stakeholder": "stakeholders", "share-class": "share-classes", "grant": "grants",
            "safe": "safes", "note": "notes", "valuation": "valuations", "plan": "plans", "round": "rounds",
            "issuance": "issuances", "transaction": "transactions"}[args.cmd]
    store = CapTableStore(source="cli")
    try:
        rows = service.listing(store, what, getattr(args, "company_id", None))
    finally:
        store.close()
    if args.json:
        print(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        print(f"No {what.replace('-', ' ')} yet.")
        return
    columns = _COLUMNS[what]
    table = [[("" if row.get(col) is None else str(row.get(col))) for col in columns] for row in rows]
    widths = [max(len(col), *(len(cells[i]) for cells in table)) for i, col in enumerate(columns)]
    print("  " + "  ".join(col.ljust(widths[i]) for i, col in enumerate(columns)))
    print("  " + "  ".join("-" * widths[i] for i in range(len(columns))))
    for cells in table:
        print("  " + "  ".join(cells[i].ljust(widths[i]) for i in range(len(columns))))


def _print_show(args, service) -> None:
    store = CapTableStore(source="cli")
    try:
        if args.cmd == "company":
            company = service.get_company(store, args.company_id)
            counts = {what: len(service.listing(store, what, company.id)) for what in
                      ("stakeholders", "share-classes", "grants", "safes", "notes", "valuations")}
            print(f"{company.name} (id: {company.id})")
            print(f"  Incorporated: {company.incorporation_date or '-'}   Jurisdiction: {company.jurisdiction}")
            for what, count in counts.items():
                print(f"  {what.replace('-', ' ').capitalize():<15} {count}")
            return
        grant = service.get_grant(store, args.grant_id)
        from .records import to_record
        rows = store.get_vesting_schedules([grant.vesting_schedule_id]) if grant.vesting_schedule_id else []
        schedule = to_record(VestingSchedule, rows[0]) if rows else None
        from .ownership import positions
        from .records import load_company
        records = load_company(store, grant.company_id)
        moves = positions(records.grants, records.issuances, records.transactions,
                          parse_date(args.date) if args.date else date.today())[0].get(grant.id)
    finally:
        store.close()
    vested = calculate_vested(grant, schedule, args.date or date.today().isoformat())
    print(f"Grant {grant.id}: {grant.quantity:,} {grant.grant_type.value} to stakeholder {grant.stakeholder_id}")
    print(f"  Share class: {grant.share_class_id}   Status: {grant.status.value}")
    print(f"  Granted: {grant.grant_date}   Vesting start: {grant.vesting_start or grant.grant_date}   Expires: {grant.expiration_date or '-'}")
    print(f"  Exercise price: {grant.exercise_price:g}   Board approval: {grant.board_approval_date or 'not recorded'}")
    print(f"  Vested on {vested.as_of_date}: {vested.vested:,} of {grant.quantity:,}")
    if grant.plan_id:
        print(f"  Plan: {grant.plan_id}")
    if moves and any(moves.values()):
        print(f"  Exercised {moves['exercised']:,}   Cancelled or expired {moves['cancelled']:,}   Repurchased {moves['repurchased']:,}")


if __name__ == "__main__":
    main()
