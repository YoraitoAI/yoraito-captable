"""Reports as Excel workbooks, on any as-of date: the securities ledger, the vesting schedule, and stakeholders.
(The cap table itself is ``views.captable_xlsx``.) Every number comes from the same calculators as the screens."""

from __future__ import annotations

from datetime import date
from typing import Any

from .compliance import vesting_events
from .ownership import note_amount, positions
from .records import CompanyRecords, ownership_of
from .views import _sheet, _xlsx

REPORTS = {
    "captable": ("Cap table", "By class and by stakeholder, with totals and percentages as formulas."),
    "ledger": ("Securities ledger", "Every stock issuance, grant, SAFE, note, transaction and 409A, with every field and what is outstanding."),
    "vesting": ("Vesting schedule", "Every vesting date of every grant, with what has vested by the as-of date and what vests next."),
    "stakeholders": ("Stakeholders", "Each holder with contact, holdings by class, outstanding and fully diluted shares and %."),
}


def _names(records: CompanyRecords) -> tuple[dict, dict, dict]:
    return ({s.id: s.name for s in records.stakeholders}, {c.id: c.name for c in records.share_classes},
            {p.id: p.name for p in records.plans})


def ledger_xlsx(records: CompanyRecords, company_name: str, as_of: date) -> bytes:
    people, classes, plans = _names(records)
    moves, holdings = positions(records.grants, records.issuances, records.transactions, as_of)
    stock = [["Issuance", "Holder", "Class", "Quantity issued", "Price per share", "Paid", "Issue date", "Certificate", "Round",
              "Board approval", f"Held by the holder on {as_of.isoformat()}"]]
    for i in records.issuances:
        stock.append([i.id, people.get(i.stakeholder_id, i.stakeholder_id), classes.get(i.share_class_id, ""), i.quantity,
                      i.price_per_share, round(i.quantity * i.price_per_share, 2), i.issue_date, i.certificate,
                      next((r.name for r in records.rounds if r.id == i.round_id), ""), i.board_approval_date,
                      holdings.get(i.id, {}).get(i.stakeholder_id, 0)])
    grants = [["Grant", "Holder", "Type", "Class", "Plan", "Quantity", "Exercise price", "Grant date", "Vesting start", "Cliff months",
               "Vesting months", "Expires", "Board approval", "Status", "Vested", "Exercised", "Cancelled or expired", "Repurchased",
               "Outstanding"]]
    for g in records.grants:
        schedule = records.vesting_schedules.get(g.vesting_schedule_id) if g.vesting_schedule_id else None
        move = moves.get(g.id, {"exercised": 0, "cancelled": 0, "repurchased": 0})
        kept = g.quantity - move["cancelled"] - move["repurchased"]
        vested = sum(n for on, n in vesting_events(g, schedule) if on <= as_of) if g.grant_date and g.grant_date <= as_of.isoformat() else 0
        grants.append([g.id, people.get(g.stakeholder_id, g.stakeholder_id), g.grant_type.value.upper(), classes.get(g.share_class_id, ""),
                       plans.get(g.plan_id or "", ""), g.quantity, g.exercise_price, g.grant_date, g.vesting_start or g.grant_date,
                       schedule.cliff_months if schedule else 0, schedule.vesting_months if schedule else 0, g.expiration_date,
                       g.board_approval_date, g.status.value, min(vested, kept), move["exercised"], move["cancelled"], move["repurchased"],
                       kept - move["exercised"]])
    convertibles = [["Security", "Kind", "Investor", "Amount", "Cap", "Discount", "Type", "Date", "Interest rate",
                     f"Principal and interest on {as_of.isoformat()}", "Maturity", "Status"]]
    for s in records.safes:
        convertibles.append([s.id, "SAFE", people.get(s.investor_id, s.investor_id), s.amount, s.cap, s.discount, s.type.value, s.date,
                             None, s.amount, None, s.status.value])
    for n in records.notes:
        convertibles.append([n.id, "Note", people.get(n.investor_id, n.investor_id), n.principal, n.conversion_cap, n.conversion_discount,
                             "", n.issue_date, n.interest_rate, note_amount(n, as_of)[0], n.maturity_date, n.status.value])
    txs = [["Transaction", "Date", "Kind", "Security", "Quantity", "Price per share", "From", "To", "Note"]]
    for t in sorted(records.transactions, key=lambda t: (t.date, t.created_at or "")):
        txs.append([t.id, t.date, t.kind.value, t.security_id, t.quantity, t.price_per_share, people.get(t.from_stakeholder_id, ""),
                    people.get(t.to_stakeholder_id, ""), t.note])
    values = [["Valuation", "Date", "FMV per share", "Provider", "Method"]]
    for v in sorted(records.valuations, key=lambda v: v.date):
        values.append([v.id, v.date, v.fmv_per_share, v.provider, v.methodology])
    note = [[], [f"{company_name}: securities ledger as of {as_of.isoformat()}."]]
    return _xlsx([("Stock", _sheet(stock + note, [10, 24, 22, 14, 14, 14, 12, 12, 14, 14, 18])),
                  ("Grants", _sheet(grants, [10, 24, 6, 16, 18, 12, 12, 12, 12, 8, 8, 12, 12, 10, 12, 12, 12, 12, 12])),
                  ("SAFEs and notes", _sheet(convertibles, [10, 8, 24, 14, 14, 10, 12, 12, 10, 18, 12, 12])),
                  ("Transactions", _sheet(txs, [10, 12, 12, 10, 12, 12, 22, 22, 30])),
                  ("409A valuations", _sheet(values, [10, 12, 14, 26, 20]))])


def vesting_rows(records: CompanyRecords, as_of: date) -> list[dict[str, Any]]:
    people, _, _ = _names(records)
    moves, _ = positions(records.grants, records.issuances, records.transactions, as_of)
    ended = {}
    for t in records.transactions:
        if t.kind.value in ("cancel", "expire") and t.security_id not in ended:
            ended[t.security_id] = t.date
    rows = []
    for g in sorted(records.grants, key=lambda g: (people.get(g.stakeholder_id, ""), g.grant_date)):
        schedule = records.vesting_schedules.get(g.vesting_schedule_id) if g.vesting_schedule_id else None
        cumulative = 0
        for on, shares in vesting_events(g, schedule):
            if g.id in ended and on.isoformat() > ended[g.id]:
                break
            cumulative += shares
            rows.append({"holder": people.get(g.stakeholder_id, g.stakeholder_id), "grant": g.id, "type": g.grant_type.value.upper(),
                         "date": on.isoformat(), "shares": shares, "cumulative": cumulative, "of": g.quantity,
                         "status": "vested" if on <= as_of else "upcoming"})
    return rows


def vesting_xlsx(records: CompanyRecords, company_name: str, as_of: date) -> bytes:
    rows = [["Holder", "Grant", "Type", "Vesting date", "Shares", "Vested to date", "Of", f"On {as_of.isoformat()}"]]
    for r in vesting_rows(records, as_of):
        rows.append([r["holder"], r["grant"], r["type"], r["date"], r["shares"], r["cumulative"], r["of"], r["status"]])
    rows += [[], [f"{company_name}: vesting dates; cancelled grants stop at their cancellation."]]
    return _xlsx([("Vesting schedule", _sheet(rows, [24, 10, 6, 12, 12, 14, 12, 14]))])


def stakeholders_xlsx(records: CompanyRecords, company_name: str, as_of: date) -> bytes:
    cap = ownership_of(records, "", as_of.isoformat())
    emails = {s.id: s.email for s in records.stakeholders}
    rows = [["Stakeholder", "Type", "Email", "Holdings", "Outstanding", "Fully diluted", "Fully diluted %", "Vested"]]
    last = len(cap["stakeholders"]) + 1
    for i, r in enumerate(cap["stakeholders"], start=2):
        rows.append([r["name"], r["type"], emails.get(r["id"], ""), ", ".join(f"{k} {v:,}" for k, v in (r.get("holdings") or {}).items()),
                     r["issued"], r["shares"], (f"=F{i}/F{last + 1}", r["percentage"] / 100), r["vested"]])
    rows.append(["Total", None, None, None, (f"=SUM(E2:E{last})", cap["total_issued"]), (f"=SUM(F2:F{last})", cap["total"]), None, None])
    rows += [[], [f"{company_name}: stakeholders as of {as_of.isoformat()}."]]
    return _xlsx([("Stakeholders", _sheet(rows, [26, 12, 28, 40, 14, 14, 14, 14]))])


def report_xlsx(name: str, records: CompanyRecords, company_id: str, company_name: str, as_of: date,
                include_unallocated_pool: bool = False) -> bytes:
    if name == "captable":
        from .views import captable_xlsx
        return captable_xlsx(records, company_id, company_name, as_of, include_unallocated_pool)
    if name == "ledger":
        return ledger_xlsx(records, company_name, as_of)
    if name == "vesting":
        return vesting_xlsx(records, company_name, as_of)
    if name == "stakeholders":
        return stakeholders_xlsx(records, company_name, as_of)
    raise ValueError(f"no report named {name!r}; choose one of {', '.join(REPORTS)}")
