"""Issue equity in drafts, as Carta does: put grants in a draft, check them, look at the impact, then issue them all.

A check issues the draft's grants inside a database transaction, runs every check on the result, measures the
cap table before and after, and rolls everything back. Issuing does the same and commits only when no row has an
error, so a draft is issued whole or not at all. Nothing in a draft changes the cap table until it is issued.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any

from . import service
from .checks import compliance_findings
from .records import load_company, ownership_of
from .storage import CapTableStore

FIELDS = ["stakeholder_id", "share_class_id", "grant_type", "quantity", "exercise_price", "grant_date", "vesting",
          "cliff_months", "vesting_months", "vesting_start", "board_approval_date", "expiration_date"]
INTS = {"quantity", "cliff_months", "vesting_months"}
FLOATS = {"exercise_price"}
# Spreadsheet headers people write, mapped to the field they mean.
ALIASES = {
    "stakeholder": "stakeholder", "name": "stakeholder", "holder": "stakeholder", "employee": "stakeholder",
    "stakeholder_id": "stakeholder_id", "share_class": "share_class", "class": "share_class",
    "share_class_id": "share_class_id", "type": "grant_type", "grant_type": "grant_type", "security": "grant_type",
    "quantity": "quantity", "shares": "quantity", "options": "quantity", "exercise_price": "exercise_price",
    "price": "exercise_price", "strike": "exercise_price", "grant_date": "grant_date", "date": "grant_date",
    "vesting": "vesting", "cliff": "cliff_months", "cliff_months": "cliff_months", "vesting_months": "vesting_months",
    "months": "vesting_months", "vesting_start": "vesting_start", "board_approval": "board_approval_date",
    "board_approval_date": "board_approval_date", "board_date": "board_approval_date", "expires": "expiration_date",
    "expiration": "expiration_date", "expiration_date": "expiration_date",
}


@dataclass
class DraftSet:
    id: str
    company_id: str
    name: str
    plan_id: str = ""
    status: str = "in_progress"      # in_progress, issued
    rows: list[dict] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    issued_at: str = ""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _save(store: CapTableStore, draft: DraftSet) -> None:
    store.conn.execute("""
        INSERT INTO draft_sets (id, company_id, name, plan_id, status, rows, created_at, updated_at, issued_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
            name=excluded.name, plan_id=excluded.plan_id, status=excluded.status, rows=excluded.rows,
            updated_at=excluded.updated_at, issued_at=excluded.issued_at
    """, [draft.id, draft.company_id, draft.name, draft.plan_id, draft.status, json.dumps(draft.rows), draft.created_at,
          draft.updated_at, draft.issued_at])
    store.record_change("saved", "draft", draft.id, draft.company_id, asdict(draft))


def _load(row: dict) -> DraftSet:
    rows = row["rows"]
    return DraftSet(id=row["id"], company_id=row["company_id"], name=row["name"], plan_id=row["plan_id"] or "",
                    status=row["status"], rows=json.loads(rows) if isinstance(rows, str) else (rows or []),
                    created_at=row["created_at"] or "", updated_at=row["updated_at"] or "", issued_at=row["issued_at"] or "")


def list_drafts(store: CapTableStore, company_id: str) -> list[DraftSet]:
    service.get_company(store, company_id)
    rows = store.conn.execute("SELECT * FROM draft_sets WHERE company_id = ? ORDER BY updated_at DESC", [company_id]).fetchall()
    cols = [d[0] for d in store.conn.description]
    return [_load(dict(zip(cols, r))) for r in rows]


def get_draft(store: CapTableStore, draft_id: str) -> DraftSet:
    rows = store.conn.execute("SELECT * FROM draft_sets WHERE id = ?", [draft_id]).fetchall()
    if not rows:
        raise service.CapTableError(f"no draft with id {draft_id!r}")
    cols = [d[0] for d in store.conn.description]
    return _load(dict(zip(cols, rows[0])))


def create_draft(store: CapTableStore, company_id: str, name: str = "", plan_id: str = "") -> DraftSet:
    service.get_company(store, company_id)
    if plan_id:
        service.get_plan(store, company_id, plan_id)
    name = " ".join((name or "").split()) or f"Grants {date.today().strftime('%d %b %Y')}"
    draft = DraftSet(id=service.new_id(), company_id=company_id, name=name, plan_id=plan_id or "", created_at=_now(),
                     updated_at=_now())
    _save(store, draft)
    return draft


def normalise_rows(store: CapTableStore, company_id: str, rows: list[dict]) -> list[dict]:
    """Rows as the grant fields, with names resolved to ids and numbers read from text. A value that cannot be read
    is kept as text, so the check reports it against its row instead of the whole draft failing to save."""
    people = {service._key(r["name"]): r["id"] for r in store.get_stakeholders(company_id)}
    classes = {service._key(r["name"]): r["id"] for r in store.get_share_classes(company_id)}
    out = []
    for raw in rows:
        row: dict[str, Any] = {}
        for key, value in raw.items():
            name = ALIASES.get(" ".join(str(key).strip().lower().replace("-", " ").split()).replace(" ", "_"))
            if name is None or value is None or str(value).strip() == "":
                continue
            value = str(value).strip() if not isinstance(value, (int, float)) else value
            if name == "stakeholder":
                row["stakeholder_id"] = people.get(service._key(value), value)
            elif name == "share_class":
                row["share_class_id"] = classes.get(service._key(value), value)
            elif name in INTS:
                try:
                    row[name] = int(str(value).replace(",", "")) if not isinstance(value, int) else value
                except ValueError:
                    row[name] = value
            elif name in FLOATS:
                try:
                    row[name] = float(str(value).replace(",", "").lstrip("$")) if not isinstance(value, float) else value
                except ValueError:
                    row[name] = value
            else:
                row[name] = value.lower() if name in ("grant_type", "vesting") and isinstance(value, str) else value
        if row:
            out.append(row)
    return out


def parse_csv(text: str) -> list[dict]:
    """Rows of a CSV or tab-separated paste with a header row."""
    text = text.strip("﻿\n\r ")
    if not text:
        return []
    dialect = "excel-tab" if "\t" in text.splitlines()[0] else "excel"
    return [dict(row) for row in csv.DictReader(io.StringIO(text), dialect=dialect)]


def delete_draft(store: CapTableStore, draft_id: str) -> DraftSet:
    """Throw away a draft that was not issued (an issued draft is the record of what was issued)."""
    draft = get_draft(store, draft_id)
    if draft.status != "in_progress":
        raise service.CapTableError(f"draft {draft.name!r} was issued; it stays as the record of what was issued")
    store.delete("draft_sets", draft.id, "draft", draft.company_id, asdict(draft))
    return draft


def save_rows(store: CapTableStore, draft_id: str, rows: list[dict], name: str | None = None,
              plan_id: str | None = None) -> DraftSet:
    draft = get_draft(store, draft_id)
    if draft.status != "in_progress":
        raise service.CapTableError(f"draft {draft.name!r} was issued on {draft.issued_at[:10]} and cannot be changed")
    if plan_id is not None:
        if plan_id:
            service.get_plan(store, draft.company_id, plan_id)
        draft.plan_id = plan_id
    if name:
        draft.name = " ".join(name.split())
    draft.rows = normalise_rows(store, draft.company_id, rows)
    draft.updated_at = _now()
    _save(store, draft)
    return draft


def _issue_all(store: CapTableStore, company_id: str, rows: list[dict], plan_id: str) -> tuple[list[dict], list]:
    """Issue each row (inside the caller's transaction). Returns a result per row and the grants issued."""
    results, grants = [], []
    for i, row in enumerate(rows):
        values = {k: v for k, v in row.items() if k in FIELDS}
        missing = [k for k in ("stakeholder_id", "share_class_id", "quantity") if k not in values]
        if missing:
            results.append({"row": i, "errors": [f"missing {', '.join(m.replace('_id', '').replace('_', ' ') for m in missing)}"],
                            "warnings": []})
            continue
        try:
            if not isinstance(values["quantity"], int):
                raise service.CapTableError(f"quantity {values['quantity']!r} is not a whole number")
            if "exercise_price" in values and not isinstance(values["exercise_price"], (int, float)):
                raise service.CapTableError(f"exercise price {values['exercise_price']!r} is not a number")
            grant = service.issue_grant(store, company_id, plan_id=plan_id, **values)
            grants.append(grant)
            results.append({"row": i, "errors": [], "warnings": [], "grant_id": grant.id})
        except (service.CapTableError, TypeError, ValueError) as error:
            results.append({"row": i, "errors": [str(error)], "warnings": []})
    return results, grants


def _impact(before: dict, after: dict) -> dict:
    """Plan pools, fully diluted shares and each holder's fully diluted % before and after."""
    pct_before = {r["id"]: r for r in before["stakeholders"]}
    holders = []
    for row in after["stakeholders"]:
        was = pct_before.get(row["id"], {"percentage": 0.0, "shares": 0})
        if was["percentage"] != row["percentage"] or was["shares"] != row["shares"]:
            holders.append({"id": row["id"], "name": row["name"], "shares_before": was["shares"], "shares_after": row["shares"],
                            "percentage_before": was["percentage"], "percentage_after": row["percentage"]})
    holders.sort(key=lambda h: -abs(h["percentage_after"] - h["percentage_before"]))
    pools_before = {p["plan_id"]: p for p in before["pools"]}
    return {
        "fully_diluted_before": before["total_fully_diluted"], "fully_diluted_after": after["total_fully_diluted"],
        "pools": [{"plan_id": p["plan_id"], "name": p["name"], "available_before": pools_before.get(p["plan_id"], {}).get("available", 0),
                   "available_after": p["available"]} for p in after["pools"]],
        "holders": holders,
    }


def check_rows(store: CapTableStore, company_id: str, rows: list[dict], plan_id: str = "", commit: bool = False) -> dict:
    """Issue the rows in a transaction, check them, measure the impact, then roll back (or commit when ``commit``
    and nothing is wrong). Errors block issuing; warnings (a missing board approval date) do not."""
    service.get_company(store, company_id)
    rows = normalise_rows(store, company_id, rows)
    if not rows:
        raise service.CapTableError("the draft has no rows")
    as_of = max([date.today().isoformat()] + [str(r.get("grant_date", "")) for r in rows if service._is_date(r.get("grant_date"))])
    before = ownership_of(load_company(store, company_id), company_id, as_of)
    store.conn.begin()
    try:
        results, grants = _issue_all(store, company_id, rows, plan_id)
        records = load_company(store, company_id)
        by_grant = {r["grant_id"]: r for r in results if r.get("grant_id")}
        for finding in compliance_findings(records):
            target = by_grant.get(finding.get("grant_id"))
            if target is not None:
                # The grant ids of a check are rolled back, so the message names the row's grant without one.
                message = finding["message"].replace(f" {finding['grant_id']}", "")
                (target["errors"] if finding["severity"] == "error" else target["warnings"]).append(message)
        ok = not any(r["errors"] for r in results)
        after = ownership_of(records, company_id, as_of)
        outcome = {"ok": ok, "rows": results, "impact": _impact(before, after), "as_of_date": as_of,
                   "errors": sum(len(r["errors"]) for r in results), "warnings": sum(len(r["warnings"]) for r in results)}
        if commit and ok:
            store.conn.commit()
            outcome["issued"] = [g.id for g in grants]
        else:
            store.conn.rollback()
        return outcome
    except BaseException:
        store.conn.rollback()
        raise


def check_draft(store: CapTableStore, draft_id: str) -> dict:
    draft = get_draft(store, draft_id)
    return check_rows(store, draft.company_id, draft.rows, draft.plan_id)


def issue_draft(store: CapTableStore, draft_id: str) -> dict:
    """Issue every grant of the draft, or none: a row with an error stops the whole draft."""
    draft = get_draft(store, draft_id)
    if draft.status != "in_progress":
        raise service.CapTableError(f"draft {draft.name!r} was already issued")
    outcome = check_rows(store, draft.company_id, draft.rows, draft.plan_id, commit=True)
    if not outcome["ok"]:
        raise service.CapTableError(f"nothing was issued: {outcome['errors']} error(s) in the draft; check it for details")
    for result in outcome["rows"]:
        draft.rows[result["row"]]["grant_id"] = result["grant_id"]
    draft.status, draft.issued_at, draft.updated_at = "issued", _now(), _now()
    _save(store, draft)
    return outcome
