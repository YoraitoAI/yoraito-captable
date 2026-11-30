"""Load an existing cap table from a spreadsheet: one sheet per kind of record, rows referring to each other by name.

``preview`` runs the whole import inside a transaction, through the same checks as every other write, reports
each row's errors and the resulting cap table, and rolls back. ``run`` does the same and commits only when no row
has an error, so an import lands whole or not at all. The template is ``template_xlsx``.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, timedelta
from typing import Any, Callable
from xml.etree import ElementTree

from . import service
from .records import load_company, ownership_of
from .storage import CapTableStore

# (sheet, columns as (header, argument, kind, required)); kind: text, int, number, date.
SHEETS: list[tuple[str, list[tuple[str, str, str, bool]]]] = [
    ("Share classes", [("Name", "name", "text", True), ("Type", "type", "text", False), ("Authorized", "authorized_shares", "int", False),
                       ("Issue price", "issue_price", "number", False), ("Preference multiple", "liquidation_pref", "number", False),
                       ("Conversion ratio", "conversion_ratio", "number", False), ("Par value", "par_value", "number", False)]),
    ("Stakeholders", [("Name", "name", "text", True), ("Type", "type", "text", False), ("Email", "email", "text", False)]),
    ("Equity plans", [("Name", "name", "text", True), ("Authorized", "authorized_shares", "int", True),
                      ("Class", "share_class", "text", False), ("Board approval", "board_approval_date", "date", False)]),
    ("Valuations", [("Date", "valuation_date", "date", True), ("FMV per share", "fmv_per_share", "number", True),
                    ("Provider", "provider", "text", False), ("Method", "methodology", "text", False)]),
    ("Rounds", [("Name", "name", "text", True), ("Close date", "close_date", "date", False), ("Price per share", "price_per_share", "number", False),
                ("Pre-money", "pre_money", "number", False), ("Class", "share_class", "text", False)]),
    ("Stock", [("Stakeholder", "stakeholder", "text", True), ("Class", "share_class", "text", True), ("Quantity", "quantity", "int", True),
               ("Price per share", "price_per_share", "number", False), ("Issue date", "issue_date", "date", False),
               ("Certificate", "certificate", "text", False), ("Round", "round", "text", False),
               ("Board approval", "board_approval_date", "date", False)]),
    ("Grants", [("Stakeholder", "stakeholder", "text", True), ("Class", "share_class", "text", True), ("Type", "grant_type", "text", False),
                ("Quantity", "quantity", "int", True), ("Exercise price", "exercise_price", "number", False),
                ("Grant date", "grant_date", "date", False), ("Vesting", "vesting", "text", False),
                ("Cliff months", "cliff_months", "int", False), ("Vesting months", "vesting_months", "int", False),
                ("Vesting start", "vesting_start", "date", False), ("Plan", "plan", "text", False),
                ("Board approval", "board_approval_date", "date", False), ("Expires", "expiration_date", "date", False)]),
    ("SAFEs", [("Investor", "investor", "text", True), ("Amount", "amount", "number", True), ("Cap", "cap", "number", False),
               ("Discount", "discount", "number", False), ("Type", "type", "text", False), ("Date", "safe_date", "date", False)]),
    ("Notes", [("Investor", "investor", "text", True), ("Principal", "principal", "number", True), ("Interest rate", "interest_rate", "number", False),
               ("Issue date", "issue_date", "date", False), ("Maturity date", "maturity_date", "date", False),
               ("Cap", "cap", "number", False), ("Discount", "discount", "number", False)]),
]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower().replace("*", "")).strip()


def _sheet_for(name: str) -> str | None:
    wanted = _norm(name)
    for sheet, _ in SHEETS:
        if _norm(sheet) == wanted or _norm(sheet).rstrip("s") == wanted.rstrip("s"):
            return sheet
    return None


# ---- reading .xlsx with the standard library ----------------------------------------------------------------------

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref).group(0)
    index = 0
    for ch in letters:
        index = index * 26 + ord(ch) - 64
    return index - 1


def read_xlsx(data: bytes) -> dict[str, list[list[Any]]]:
    """Every sheet's rows as lists of cell values (text, or float for numbers). Formulas give their cached value."""
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise service.CapTableError("the file is not an .xlsx workbook") from None
    with book:
        names = set(book.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        rels = {r.get("Id"): r.get("Target") for r in ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels")).findall("p:Relationship", _NS)}
        sheets: dict[str, list[list[Any]]] = {}
        for sheet in ElementTree.fromstring(book.read("xl/workbook.xml")).find("m:sheets", _NS):
            target = rels[sheet.get(f"{{{_NS['r']}}}id")].lstrip("/")
            path = target if target.startswith("xl/") else "xl/" + target
            rows: list[list[Any]] = []
            for row in ElementTree.fromstring(book.read(path)).iter(f"{{{_NS['m']}}}row"):
                values: list[Any] = []
                for cell in row.findall("m:c", _NS):
                    i = _col_index(cell.get("r"))
                    kind = cell.get("t")
                    v = cell.find("m:v", _NS)
                    if kind == "s":
                        value: Any = shared[int(v.text)] if v is not None else ""
                    elif kind == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(f"{{{_NS['m']}}}t"))
                    elif kind in ("str", "e"):
                        value = v.text if v is not None else ""
                    elif kind == "b":
                        value = v is not None and v.text == "1"
                    else:
                        value = float(v.text) if v is not None and v.text not in (None, "") else ""
                    values.extend([""] * (i - len(values)))
                    values.append(value)
                rows.append(values)
            sheets[sheet.get("name")] = rows
        return sheets


def read_csv(text: str, sheet: str) -> dict[str, list[list[Any]]]:
    text = text.lstrip("﻿")
    dialect = "excel-tab" if "\t" in text.splitlines()[0] else "excel"
    return {sheet: [row for row in csv.reader(io.StringIO(text), dialect=dialect)]}


# ---- turning rows into writes ---------------------------------------------------------------------------------------

def _value(raw: Any, kind: str, header: str) -> Any:
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return None
    if kind == "date":
        if isinstance(raw, float):  # an Excel date: days since 1899-12-30
            return (date(1899, 12, 30) + timedelta(days=int(raw))).isoformat()
        return str(raw).strip()
    if kind in ("int", "number"):
        if isinstance(raw, float):
            number = raw
        else:
            text = str(raw).strip().replace(",", "").lstrip("$")
            percent = text.endswith("%")
            try:
                number = float(text.rstrip("%")) / (100 if percent else 1)
            except ValueError:
                raise service.CapTableError(f"{header} {raw!r} is not a number") from None
        if kind == "int":
            if number != int(number):
                raise service.CapTableError(f"{header} {raw!r} is not a whole number")
            return int(number)
        return round(number, 10)
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))  # a certificate typed as 12 in Excel is stored as 12.0
    return str(raw).strip()


def _lookup(store: CapTableStore, company_id: str) -> Callable[[str, str], str]:
    def find(kind: str, name: str) -> str:
        rows = {"stakeholder": store.get_stakeholders, "class": store.get_share_classes, "plan": store.get_plans,
                "round": store.get_rounds}[kind](company_id)
        match = next((r["id"] for r in rows if service._key(r["name"]) == service._key(name) or r["id"] == name), None)
        if match is None:
            label = {"class": "share class", "plan": "equity plan"}.get(kind, kind)
            raise service.CapTableError(f"no {label} named {name!r} (add it on its own sheet, above)")
        return match
    return find


def _write(store: CapTableStore, company_id: str, sheet: str, values: dict, find) -> Any:
    v = dict(values)
    if "share_class" in v:
        v["share_class_id"] = find("class", v.pop("share_class"))
    if "stakeholder" in v:
        v["stakeholder_id"] = find("stakeholder", v.pop("stakeholder"))
    if "investor" in v:
        v["investor_id"] = find("stakeholder", v.pop("investor"))
    if "plan" in v:
        v["plan_id"] = find("plan", v.pop("plan"))
    if "round" in v:
        v["round_id"] = find("round", v.pop("round"))
    function = {"Share classes": service.add_share_class, "Stakeholders": service.add_stakeholder, "Equity plans": service.add_plan,
                "Valuations": service.add_valuation, "Rounds": service.add_round, "Stock": service.issue_shares,
                "Grants": service.issue_grant, "SAFEs": service.add_safe, "Notes": service.add_note}[sheet]
    return function(store, company_id, **v)


def _apply(store: CapTableStore, company_id: str, workbook: dict[str, list[list[Any]]]) -> dict:
    find = _lookup(store, company_id)
    unknown = [name for name in workbook if _sheet_for(name) is None and _norm(name) != "read me" and any(any(str(c).strip() for c in r) for r in workbook[name])]
    sheets_out = []
    by_kind = {_sheet_for(name): rows for name, rows in workbook.items() if _sheet_for(name)}
    for sheet, columns in SHEETS:
        rows = by_kind.get(sheet)
        if not rows:
            continue
        header = [_norm(h) for h in rows[0]]
        positions: dict[str, int] = {}
        problems: list[dict] = []
        for title, arg, kind, required in columns:
            if _norm(title) in header:
                positions[arg] = header.index(_norm(title))
            elif required:
                problems.append({"row": 1, "errors": [f"the column {title!r} is missing"]})
        added = 0
        if not problems:
            for number, row in enumerate(rows[1:], start=2):
                if not any(str(c).strip() for c in row):
                    continue
                try:
                    values = {}
                    for title, arg, kind, required in columns:
                        if arg not in positions:
                            continue
                        raw = row[positions[arg]] if positions[arg] < len(row) else ""
                        value = _value(raw, kind, title)
                        if value is None:
                            if required:
                                raise service.CapTableError(f"{title} is required")
                            continue
                        values[arg] = value
                    _write(store, company_id, sheet, values, find)
                    added += 1
                except (service.CapTableError, TypeError, ValueError) as error:
                    problems.append({"row": number, "errors": [str(error)]})
        sheets_out.append({"sheet": sheet, "rows": sum(1 for r in rows[1:] if any(str(c).strip() for c in r)), "added": added,
                           "problems": problems})
    return {"sheets": sheets_out, "unknown_sheets": unknown,
            "errors": sum(len(p["errors"]) for s in sheets_out for p in s["problems"])}


def preview(store: CapTableStore, company_id: str, workbook: dict[str, list[list[Any]]], commit: bool = False) -> dict:
    """Import inside a transaction and report what would be added, each row's errors and the resulting totals; roll
    back, or commit when ``commit`` and no row has an error."""
    service.get_company(store, company_id)
    if not any(_sheet_for(name) for name in workbook):
        raise service.CapTableError("no sheet has a known name; use the template's sheet names: "
                                    + ", ".join(sheet for sheet, _ in SHEETS))
    store.conn.begin()
    try:
        outcome = _apply(store, company_id, workbook)
        outcome["ok"] = outcome["errors"] == 0
        if outcome["ok"]:
            cap = ownership_of(load_company(store, company_id), company_id)
            outcome["result"] = {"fully_diluted": cap["total_fully_diluted"], "outstanding": cap["total_issued"],
                                 "safes_and_notes_if_converted": cap["convertibles_as_converted"],
                                 "stakeholders": len(cap["stakeholders"]),
                                 "classes": [{"name": c["name"], "outstanding": c["outstanding"], "fully_diluted": c["fully_diluted"]}
                                             for c in cap["classes"]]}
        if commit and outcome["ok"]:
            store.conn.commit()
            outcome["imported"] = True
        else:
            store.conn.rollback()
            outcome["imported"] = False
        return outcome
    except BaseException:
        store.conn.rollback()
        raise


def template_xlsx() -> bytes:
    """A workbook with one sheet per kind of record and a sheet explaining the columns."""
    from .views import _sheet, _xlsx
    readme = [["Sheet", "Columns (* required)", "Notes"]]
    notes = {
        "Share classes": "Type: common, preferred, option, rsu, rsa or warrant. Preference and conversion apply to preferred.",
        "Stakeholders": "Type: founder, employee, advisor, investor or board.",
        "Equity plans": "Class: the class issued on exercise (usually Common).",
        "Valuations": "409A valuations.",
        "Rounds": "Stock issued in a round can name it; its price and date are then the defaults.",
        "Stock": "Shares issued outright: founder stock, a round's preferred.",
        "Grants": "Type: iso, nso, rsu, rsa or sar. Vesting: 4y1c (default), 4y or immediate. Plan: draws from that plan's pool.",
        "SAFEs": "Discount as a fraction (0.2) or a percent (20%). Type: post_money (default) or pre_money.",
        "Notes": "Interest is simple and annual: 0.08 or 8%.",
    }
    for sheet, columns in SHEETS:
        readme.append([sheet, ", ".join(t + ("*" if r else "") for t, _, _, r in columns), notes[sheet]])
    readme.append([])
    readme.append(["Rows refer to each other by name (a grant's Stakeholder, Class and Plan), so fill the sheets in this order. "
                   "Dates are YYYY-MM-DD or Excel dates."])
    sheets = [("Read me", _sheet(readme, [16, 90, 90]))]
    for sheet, columns in SHEETS:
        sheets.append((sheet, _sheet([[t + ("*" if r else "") for t, _, _, r in columns]], [18] * len(columns))))
    return _xlsx(sheets)
