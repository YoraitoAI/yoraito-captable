"""What the web app shows: the dashboard (tasks and snapshot), the health checks, a stakeholder's detail, and the
cap table as an Excel file. Every number comes from the calculators; this module only arranges them."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from typing import Any
from xml.sax.saxutils import escape

from .checks import anomaly_findings, compliance_findings
from .models import GrantStatus, GrantType
from .ownership import OPTIONS, positions
from .records import CompanyRecords, ownership_of
from .vesting import calculate_vested, describe_schedule, parse_date, vesting_dates


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0)


def valuation_status(records: CompanyRecords, as_of: date) -> dict[str, Any]:
    """The latest 409A on or before ``as_of`` and how current it is: current under 9 months, due at 9 to 12, stale
    over 12 or when a round closed after it, missing when there is none."""
    dated = sorted((v for v in records.valuations if v.date and parse_date(v.date) <= as_of), key=lambda v: v.date)
    if not dated:
        return {"status": "missing", "fmv_per_share": None, "date": None, "age_months": None, "provider": ""}
    latest = dated[-1]
    age = _months_between(parse_date(latest.date), as_of)
    later_round = next((r for r in records.rounds if r.close_date and latest.date < r.close_date <= as_of.isoformat()), None)
    status = "stale" if age >= 12 or later_round else "due" if age >= 9 else "current"
    return {"status": status, "fmv_per_share": latest.fmv_per_share, "date": latest.date, "age_months": age,
            "provider": latest.provider, "after_round": later_round.name if later_round else None}


def findings(records: CompanyRecords, as_of: date) -> dict[str, list[dict]]:
    """The code's checks grouped as Carta does: required fixes (errors), recommended (warnings), and notes."""
    from .checks import integrity_findings
    found = integrity_findings(records) + compliance_findings(records, as_of) + anomaly_findings(records, as_of)
    return {"required": [f for f in found if f["severity"] == "error"],
            "recommended": [f for f in found if f["severity"] == "warning"],
            "notes": [f for f in found if f["severity"] not in ("error", "warning")]}


def setup_steps(records: CompanyRecords, health: dict, has_options: bool) -> dict[str, Any]:
    """The first-setup checklist, in the order Carta's onboarding follows. The plan is optional until there are
    options to draw from it."""
    holds = bool(records.issuances or records.grants or records.safes or records.notes)
    steps = [
        {"key": "classes", "title": "Share classes", "detail": "Common stock, and preferred or an options class when you have them",
         "done": bool(records.share_classes), "href": "#/settings/class", "action": "Add classes"},
        {"key": "stakeholders", "title": "The people and funds who hold equity", "detail": "Founders first, then investors and employees",
         "done": bool(records.stakeholders), "href": "#/stakeholders/~new", "action": "Add stakeholders"},
        {"key": "securities", "title": "What they hold", "detail": "Founder stock, option grants, SAFEs and notes",
         "done": holds, "href": "#/securities/stock", "action": "Issue stock", "alternative": {"href": "#/import", "action": "Import a spreadsheet"}},
        {"key": "plan", "title": "The equity plan (option pool)", "detail": "Its size, so grants cannot draw more than it has",
         "done": bool(records.plans), "optional": not has_options, "href": "#/settings/plan", "action": "Add plan"},
        {"key": "valuation", "title": "The latest 409A valuation", "detail": "Option grants need one on or before their grant date",
         "done": bool(records.valuations), "optional": not has_options, "href": "#/valuations/~new", "action": "Add valuation"},
        {"key": "health", "title": "No required fixes in the health checks", "detail": "The checks done by code on everything above",
         "done": holds and not health["required"], "href": "#/health", "action": "Review"},
    ]
    needed = [s for s in steps if not s.get("optional")]
    return {"steps": steps, "done": sum(1 for s in steps if s["done"]), "total": len(steps),
            "complete": all(s["done"] for s in needed)}


def dashboard(records: CompanyRecords, company_id: str, as_of: date) -> dict[str, Any]:
    ownership = ownership_of(records, company_id, as_of.isoformat())
    fmv = valuation_status(records, as_of)
    health = findings(records, as_of)
    authorized = sum(p["authorized"] for p in ownership["pools"])
    used = sum(p["authorized"] - p["available"] for p in ownership["pools"])
    has_options = any(g.grant_type in OPTIONS for g in records.grants)
    tasks: list[dict] = []
    if not records.share_classes:
        tasks.append({"code": "setup-class", "level": "setup", "title": "Add your share classes", "count": None,
                      "action": "Add class", "href": "#/settings"})
    if not records.stakeholders:
        tasks.append({"code": "setup-stakeholder", "level": "setup", "title": "Add the people and funds who hold equity",
                      "count": None, "action": "Add stakeholder", "href": "#/stakeholders"})
    if records.share_classes and not records.plans and has_options:
        tasks.append({"code": "setup-plan", "level": "setup", "title": "Record the equity plan the options come from",
                      "count": None, "action": "Add plan", "href": "#/settings"})
    if has_options and fmv["status"] == "missing":
        tasks.append({"code": "409a-missing", "level": "required", "title": "No 409A valuation is recorded", "count": None,
                      "action": "Add valuation", "href": "#/valuations"})
    elif fmv["status"] in ("stale", "due"):
        why = f"after the {fmv['after_round']} round" if fmv.get("after_round") else f"{fmv['age_months']} months old"
        tasks.append({"code": "409a-" + fmv["status"], "level": "required" if fmv["status"] == "stale" else "attention",
                      "title": f"The 409A is {why}", "count": None, "action": "Add valuation", "href": "#/valuations"})
    unapproved = [f for f in health["recommended"] if f["code"] == "no-board-approval"]
    if unapproved:
        tasks.append({"code": "board-approval", "level": "attention", "title": "Grants without a board approval date",
                      "count": len(unapproved), "action": "Review", "href": "#/health"})
    if health["required"]:
        tasks.append({"code": "required-fixes", "level": "required", "title": "Required health fixes",
                      "count": len(health["required"]), "action": "Fix", "href": "#/health"})
    unaccepted = [g for g in records.grants if g.status.value == "active" and not g.accepted_date and g.grant_date <= as_of.isoformat()]
    if unaccepted:
        tasks.append({"code": "acceptance", "level": "attention", "title": "Grants the holder has not accepted yet", "count": len(unaccepted),
                      "action": "Record", "href": "#/stakeholders"})
    from .compliance import form_3921, iso_limit, rule_701
    over = [row for row in iso_limit(records) if row["over"] and row["year"] >= as_of.year - 1]
    if over:
        tasks.append({"code": "iso-limit", "level": "attention", "title": "ISOs over the $100,000 yearly limit (the excess is NSO)",
                      "count": len(over), "action": "Review", "href": "#/compliance"})
    r701 = rule_701(records, as_of)
    if r701["disclosure_required"] or r701["status"] == "check":
        tasks.append({"code": "rule-701", "level": "required" if r701["disclosure_required"] else "attention",
                      "title": "Rule 701: over $10,000,000 in 12 months, disclosure needed" if r701["disclosure_required"]
                      else "Rule 701: check the 15% of total assets limit", "count": None, "action": "Review", "href": "#/compliance"})
    exercises = form_3921(records, as_of.year - 1)
    if exercises and as_of.month <= 3:
        tasks.append({"code": "form-3921", "level": "required" if as_of.month == 1 else "attention",
                      "title": f"Form 3921 for {as_of.year - 1} ISO exercises", "count": len(exercises), "action": "Get data",
                      "href": "#/compliance"})
    for pool in ownership["pools"]:
        if pool["authorized"] and pool["available"] < pool["authorized"] * 0.1:
            tasks.append({"code": "pool-low", "level": "attention", "title": f"{pool['name']} has {max(pool['available'], 0):,} shares left",
                          "count": None, "action": "Open plan", "href": "#/settings"})
    return {
        "as_of_date": as_of.isoformat(),
        "setup": setup_steps(records, health, has_options),
        "tasks": tasks,
        "snapshot": {
            "valuation": fmv,
            "fully_diluted": ownership["total_fully_diluted"],
            "issued": ownership["total_issued"],
            "stakeholders": len(records.stakeholders),
            "plan_authorized": authorized,
            "plan_used": used,
            "plan_utilization": round(used / authorized * 100, 1) if authorized else None,
            "raised": round(sum(row["raised"] for row in ownership["classes"]), 2),
        },
        "health_counts": {key: len(value) for key, value in health.items()},
    }


def stakeholder_detail(records: CompanyRecords, company_id: str, stakeholder_id: str, as_of: date) -> dict[str, Any] | None:
    """One stakeholder: their row of the cap table, each grant with vesting, issued stock and their transactions."""
    person = next((s for s in records.stakeholders if s.id == stakeholder_id), None)
    if person is None:
        return None
    ownership = ownership_of(records, company_id, as_of.isoformat())
    row = next((r for r in ownership["stakeholders"] if r["id"] == stakeholder_id), None)
    moves, holdings = positions(records.grants, records.issuances, records.transactions, as_of)
    classes = {c.id: c.name for c in records.share_classes}
    fmv = valuation_status(records, as_of)["fmv_per_share"]
    grants = []
    for grant in records.grants:
        if grant.stakeholder_id != stakeholder_id:
            continue
        schedule = records.vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        move = moves.get(grant.id, {"exercised": 0, "cancelled": 0, "repurchased": 0})
        kept = grant.quantity - move["cancelled"] - move["repurchased"]
        vested = min(calculate_vested(grant, schedule, as_of.isoformat()).vested, kept) if grant.status == GrantStatus.ACTIVE else 0
        exercisable = max(vested - move["exercised"], 0) if grant.grant_type in OPTIONS else 0
        grants.append({"id": grant.id, "type": grant.grant_type.value, "share_class": classes.get(grant.share_class_id, ""),
                       "quantity": grant.quantity, "grant_date": grant.grant_date, "exercise_price": grant.exercise_price,
                       "vested": vested, "unvested": max(kept - vested, 0), **move, "exercisable": exercisable,
                       "cost_to_exercise": round(exercisable * grant.exercise_price, 2),
                       "value_at_fmv": round(max((fmv or 0) - grant.exercise_price, 0) * exercisable, 2) if fmv else None,
                       "expiration_date": grant.expiration_date, "board_approval_date": grant.board_approval_date,
                       "status": grant.status.value, "plan_id": grant.plan_id, "accepted_date": grant.accepted_date or "",
                       "board_consent_document": grant.board_consent_document or "", "agreement_document": grant.agreement_document or "",
                       "cliff_months": schedule.cliff_months if schedule else 0,
                       "vesting_months": schedule.vesting_months if schedule else 0,
                       "vesting_start": grant.vesting_start or grant.grant_date,
                       "schedule": describe_schedule(schedule),
                       **(vesting_dates(grant, schedule, as_of.isoformat()) if grant.status == GrantStatus.ACTIVE and kept > vested
                          else {"cliff_date": "", "next_vest_date": "", "fully_vested_date": ""})})
    stock = []
    for issuance in records.issuances:
        held = holdings.get(issuance.id, {}).get(stakeholder_id, 0)
        if held or issuance.stakeholder_id == stakeholder_id:
            stock.append({"id": issuance.id, "share_class": classes.get(issuance.share_class_id, ""), "quantity": issuance.quantity,
                          "held": held, "price_per_share": issuance.price_per_share, "issue_date": issuance.issue_date,
                          "certificate": issuance.certificate})
    mine = {g["id"] for g in grants} | {s["id"] for s in stock}
    transactions = [{"id": t.id, "kind": t.kind.value, "date": t.date, "security_id": t.security_id, "quantity": t.quantity,
                     "price_per_share": t.price_per_share, "from": t.from_stakeholder_id, "to": t.to_stakeholder_id}
                    for t in records.transactions if t.security_id in mine or stakeholder_id in (t.from_stakeholder_id, t.to_stakeholder_id)]
    terms = records.terms.get(stakeholder_id)
    from dataclasses import asdict
    return {"stakeholder": {"id": person.id, "name": person.name, "type": person.type.value, "email": person.email},
            "as_of_date": as_of.isoformat(), "row": row, "grants": grants, "stock": stock, "transactions": transactions,
            "fmv_per_share": fmv, "terms": {**asdict(terms), "protected": terms.protected} if terms else None}


def vesting_summary(records: CompanyRecords, as_of: date) -> dict[str, dict[str, Any]]:
    """Each stakeholder's vesting on ``as_of``, for the stakeholder list: shares vested and still unvested in their
    active grants, the schedules in words, the next cliff not yet reached, the next date anything vests and the date
    everything has vested. Stock issued outright has no vesting and is not counted here."""
    moves, _ = positions(records.grants, records.issuances, records.transactions, as_of)
    out: dict[str, dict[str, Any]] = {}
    for grant in records.grants:
        if grant.status != GrantStatus.ACTIVE or grant.grant_type == GrantType.CBU or grant.grant_date > as_of.isoformat():
            continue
        schedule = records.vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        move = moves.get(grant.id, {"exercised": 0, "cancelled": 0, "repurchased": 0})
        kept = max(grant.quantity - move["cancelled"] - move["repurchased"], 0)
        vested = min(calculate_vested(grant, schedule, as_of.isoformat()).vested, kept)
        entry = out.setdefault(grant.stakeholder_id, {"vested": 0, "unvested": 0, "schedules": [], "cliff_date": "",
                                                      "next_vest_date": "", "fully_vested_date": ""})
        entry["vested"] += vested
        entry["unvested"] += kept - vested
        text = describe_schedule(schedule)
        if text not in entry["schedules"]:
            entry["schedules"].append(text)
        if kept > vested:
            dates = vesting_dates(grant, schedule, as_of.isoformat())
            if dates["cliff_date"] > as_of.isoformat():
                entry["cliff_date"] = min(filter(None, [entry["cliff_date"], dates["cliff_date"]]))
            if dates["next_vest_date"]:
                entry["next_vest_date"] = min(filter(None, [entry["next_vest_date"], dates["next_vest_date"]]))
            entry["fully_vested_date"] = max(entry["fully_vested_date"], dates["fully_vested_date"])
    return out


def valuation_history(records: CompanyRecords) -> list[dict[str, Any]]:
    """Each 409A, oldest first, with the shares it valued and the value per share they imply, and against the one
    before it: how much the FMV per share moved, and how much of that is the company's value and how much the number
    of shares. Shares not recorded on a valuation are the cap table's fully diluted shares on its date (marked)."""
    out: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for v in sorted(records.valuations, key=lambda v: v.date):
        recorded = bool(v.shares_valued)
        shares = v.shares_valued or ownership_of(records, "", v.date)["total_fully_diluted"]
        row: dict[str, Any] = {"id": v.id, "date": v.date, "fmv_per_share": v.fmv_per_share, "provider": v.provider,
                               "methodology": v.methodology, "shares_valued": shares, "shares_recorded": recorded,
                               "equity_value": v.equity_value or None,
                               "equity_value_per_share": round(v.equity_value / shares, 4) if v.equity_value and shares else None,
                               "change": None}
        if previous is not None:
            change = {"fmv_percent": _pct(v.fmv_per_share, previous["fmv_per_share"]),
                      "shares_percent": _pct(shares, previous["shares_valued"]),
                      "equity_value_percent": _pct(v.equity_value, previous["equity_value"]) if v.equity_value and previous["equity_value"] else None}
            change["explanation"] = _explain_change(change)
            row["change"] = change
        out.append(row)
        previous = row
    return out


def _pct(now: float, before: float | None) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def _explain_change(change: dict[str, Any]) -> str:
    def move(value: float | None, what: str) -> str:
        if value is None:
            return ""
        if abs(value) < 0.05:
            return f"{what} unchanged"
        return f"{what} {'up' if value > 0 else 'down'} {abs(value):g}%"

    head = move(change["fmv_percent"], "FMV per share")
    parts = [p for p in (move(change["equity_value_percent"], "company value"), move(change["shares_percent"], "shares")) if p]
    if change["equity_value_percent"] is None:
        parts.insert(0, "company value not recorded")
    return f"{head}: {', '.join(parts)}" if head else ", ".join(parts)


# ---- Excel export (a plain .xlsx written with the standard library) ----------------------------------------------

def _col(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _sheet(rows: list[list[Any]], widths: list[int]) -> str:
    """One worksheet. A cell is a value or ("=FORMULA", cached value); row 1 is the header (bold)."""
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>',
           "<cols>" + "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths)) + "</cols>",
           "<sheetData>"]
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row):
            ref = f"{_col(c)}{r}"
            style = ' s="1"' if r == 1 else ""
            formula = None
            if isinstance(value, tuple):
                formula, value = value
            if value is None and formula is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                cells.append(f'<c r="{ref}" t="inlineStr"{style}><is><t>{escape(str(value))}</t></is></c>')
                continue
            if r > 1:
                style = ' s="3"' if formula and "/" in formula else ' s="2"' if isinstance(value, int) or float(value).is_integer() else ' s="4"'
            body = f"<f>{escape(formula[1:])}</f>" if formula else ""
            cells.append(f'<c r="{ref}"{style}>{body}<v>{value}</v></c>')
        out.append(f'<row r="{r}">{"".join(cells)}</row>')
    out.append("</sheetData></worksheet>")
    return "".join(out)


def _xlsx(sheets: list[tuple[str, str]]) -> bytes:
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<numFmts count="1"><numFmt numFmtId="164" formatCode="0.00%"/></numFmts>'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
              '<cellXfs count="5"><xf/><xf fontId="1" applyFont="1"/><xf numFmtId="3" applyNumberFormat="1"/>'
              '<xf numFmtId="164" applyNumberFormat="1"/><xf numFmtId="4" applyNumberFormat="1"/></cellXfs></styleSheet>')
    names = "".join(f'<sheet name="{escape(name)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, (name, _) in enumerate(sheets))
    rels = "".join(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                   f'Target="worksheets/sheet{i + 1}.xml"/>' for i in range(len(sheets)))
    rels += (f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
             'Target="styles.xml"/>')
    overrides = "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(sheets)))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                   f"{overrides}</Types>")
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   "</Relationships>")
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>{names}</sheets>'
                   '<calcPr fullCalcOnLoad="1"/></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f"{rels}</Relationships>")
        z.writestr("xl/styles.xml", styles)
        for i, (_, xml) in enumerate(sheets):
            z.writestr(f"xl/worksheets/sheet{i + 1}.xml", xml)
    return buffer.getvalue()


def captable_xlsx(records: CompanyRecords, company_id: str, company_name: str, as_of: date,
                  include_unallocated_pool: bool = False, detail: str = "full") -> bytes:
    """The cap table on ``as_of`` by class and by stakeholder. Percentages and totals are Excel formulas over the
    share counts, with the computed values cached so the file reads the same in any viewer."""
    ownership = ownership_of(records, company_id, as_of.isoformat(), True, None, include_unallocated_pool)
    classes = ownership["classes"]
    n = len(classes)
    total_row = n + 2
    by_class: list[list[Any]] = [["Class", "Authorized", "Outstanding", "Outstanding %", "Fully diluted", "Fully diluted %", "Raised"]]
    for i, row in enumerate(classes, start=2):
        stock = row["kind"] == "stock"
        by_class.append([row["name"], row["authorized"] or None, row["outstanding"] if stock else None,
                         (f"=C{i}/C{total_row}", row["outstanding_percentage"] / 100) if stock else None,
                         row["fully_diluted"], (f"=E{i}/E{total_row}", row["fully_diluted_percentage"] / 100), row["raised"] or None])
    by_class.append(["Total", None, (f"=SUM(C2:C{total_row - 1})", ownership["total_issued"]), None,
                     (f"=SUM(E2:E{total_row - 1})", ownership["total_fully_diluted"]), None,
                     (f"=SUM(G2:G{total_row - 1})", round(sum(r["raised"] for r in classes), 2))])
    by_class.append([])
    by_class.append([f"{company_name}, as of {as_of.isoformat()}"
                     + ("; fully diluted includes the available pool" if include_unallocated_pool else "")])

    people = ownership["stakeholders"]
    last = len(people) + 1
    by_holder: list[list[Any]] = [["Stakeholder", "Type", "Outstanding", "Options and awards", "As converted", "Fully diluted",
                                   "Fully diluted %", "Vested", "Holdings"]]
    for i, row in enumerate(people, start=2):
        by_holder.append([row["name"], row["type"], row["issued"], row["options"] + row["unvested_units"],
                          row["as_converted"] + row["preferred_conversion"], row["shares"],
                          (f"=F{i}/F{last + 1}", row["percentage"] / 100), row["vested"],
                          ", ".join(f"{k} {v:,}" for k, v in row.get("holdings", {}).items())])
    by_holder.append(["Total", None, (f"=SUM(C2:C{last})", ownership["total_issued"]), None, None,
                      (f"=SUM(F2:F{last})", ownership["total"]), None, None, None])
    if detail == "summary":  # class totals only: what can go to someone who should not see each holder
        return _xlsx([("By class", _sheet(by_class, [38, 14, 14, 14, 16, 16, 16]))])
    return _xlsx([("By class", _sheet(by_class, [38, 14, 14, 14, 16, 16, 16])),
                  ("By stakeholder", _sheet(by_holder, [30, 12, 14, 18, 14, 16, 16, 14, 40]))])
