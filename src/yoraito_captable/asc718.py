"""ASC 718 stock compensation expense: fair value at grant, recognised over the vesting period.

* **Fair value per share at grant.** Options and SARs: Black-Scholes, with the stock price the latest 409A on or
  before the grant date, the exercise price, the expected term by the simplified method (the average of the vesting
  term and the contractual term, as SAB Topic 14 allows for plain options), the volatility and risk-free rate given,
  and no dividends. RSUs: the 409A FMV. Restricted stock: the FMV less the price paid.
* **Recognition.** Straight line over the vesting period of each grant, and never less than the share of the grant
  already vested (ASC 718-10-35-8). A grant with no vesting is expensed on its grant date.
* **Forfeitures** are accounted for when they happen: when unvested shares are cancelled, the expense taken on them
  is reversed in that period. Shares that had vested keep their expense.

The inputs and the method are on every export; a company's auditors may want a different term or volatility, which
are parameters, not constants.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any

from .compliance import vesting_events
from .models import GrantType, TransactionKind
from .ocf import _add_months
from .records import CompanyRecords
from .vesting import parse_date


def _n(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def black_scholes(stock: float, strike: float, years: float, volatility: float, rate: float, dividend: float = 0.0) -> float:
    """The value of a call option per share."""
    if stock <= 0:
        return 0.0
    if strike <= 0:
        return stock * math.exp(-dividend * years)
    if years <= 0 or volatility <= 0:
        return max(stock - strike, 0.0)
    d1 = (math.log(stock / strike) + (rate - dividend + volatility ** 2 / 2) * years) / (volatility * math.sqrt(years))
    d2 = d1 - volatility * math.sqrt(years)
    return stock * math.exp(-dividend * years) * _n(d1) - strike * math.exp(-rate * years) * _n(d2)


def _fmv_on(records: CompanyRecords, on: str) -> float | None:
    dated = sorted((v for v in records.valuations if v.date and v.date <= on), key=lambda v: v.date)
    return dated[-1].fmv_per_share if dated else None


def grant_values(records: CompanyRecords, volatility: float, rate: float, contractual_years: float = 10.0) -> list[dict[str, Any]]:
    """Fair value at grant of every equity grant, with its inputs."""
    names = {s.id: s.name for s in records.stakeholders}
    out = []
    for g in sorted(records.grants, key=lambda g: g.grant_date):
        if g.grant_type == GrantType.CBU:
            continue
        schedule = records.vesting_schedules.get(g.vesting_schedule_id) if g.vesting_schedule_id else None
        fmv = _fmv_on(records, g.grant_date)
        row: dict[str, Any] = {"grant_id": g.id, "holder": names.get(g.stakeholder_id, g.stakeholder_id), "type": g.grant_type.value.upper(),
                               "grant_date": g.grant_date, "quantity": g.quantity, "exercise_price": g.exercise_price, "fmv": fmv}
        if fmv is None:
            row.update({"fair_value_per_share": None, "fair_value": None, "problem": "no 409A on or before the grant date"})
            out.append(row)
            continue
        if g.grant_type in (GrantType.ISO, GrantType.NSO, GrantType.SAR):
            contractual = contractual_years
            if g.expiration_date:
                contractual = max((parse_date(g.expiration_date) - parse_date(g.grant_date)).days / 365.25, 0.0)
            events = vesting_events(g, schedule)
            start = parse_date(g.grant_date)
            # Weighted-average vesting term of the tranches, in years.
            vest_years = sum(n * (on - start).days / 365.25 for on, n in events) / g.quantity if g.quantity else 0.0
            term = (max(vest_years, 0.0) + contractual) / 2
            per_share = black_scholes(fmv, g.exercise_price, term, volatility, rate)
            row.update({"expected_term_years": round(term, 4), "volatility": volatility, "risk_free_rate": rate, "method": "Black-Scholes"})
        else:
            per_share = max(fmv - (g.exercise_price if g.grant_type == GrantType.RSA else 0.0), 0.0)
            row.update({"method": "FMV at grant" + (" less price paid" if g.grant_type == GrantType.RSA else "")})
        per_share = round(per_share, 6)  # the total is the per-share value shown times the shares, as an auditor recomputes it
        row.update({"fair_value_per_share": per_share, "fair_value": round(per_share * g.quantity, 2), "problem": ""})
        out.append(row)
    return out


def _recognised(records: CompanyRecords, grant, value: float, on: date) -> float:
    """Cumulative expense of one grant up to and including ``on``.

    Only unvested shares are forfeited: each cancellation, expiry or repurchase takes first from what had not vested
    by its date, and the expense on those shares is reversed. Vested options that later expire keep their expense."""
    if on < parse_date(grant.grant_date) or not grant.quantity:
        return 0.0
    schedule = records.vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
    events = vesting_events(grant, schedule)

    def vested_by(day: date) -> int:
        return sum(n for d, n in events if d <= day)

    forfeited = 0
    for t in sorted((t for t in records.transactions if t.security_id == grant.id
                     and t.kind in (TransactionKind.CANCEL, TransactionKind.EXPIRE, TransactionKind.REPURCHASE)), key=lambda t: t.date):
        when = parse_date(t.date)
        if when > on:
            break
        unvested_then = grant.quantity - vested_by(when) - forfeited
        forfeited += max(min(t.quantity, unvested_then), 0)
    kept = grant.quantity - forfeited
    if schedule is None or not events:
        straight = 1.0
    else:
        begin = parse_date(grant.vesting_start or grant.grant_date)
        finish = max(d for d, _ in events)
        straight = min(max((on - begin).days / max((finish - begin).days, 1), 0.0), 1.0)
    return value / grant.quantity * min(kept, max(straight * kept, vested_by(on)))


def _periods(start: date, end: date, period: str) -> list[tuple[date, date]]:
    months = {"month": 1, "quarter": 3, "year": 12}[period]
    first = date(start.year, 1 if period == "year" else ((start.month - 1) // months) * months + 1, 1)
    out = []
    while first <= end:
        nxt = _add_months(first, months)
        out.append((first, nxt - timedelta(days=1)))
        first = nxt
    return out


def expense(records: CompanyRecords, start: str, end: str, period: str = "quarter", volatility: float = 0.6, rate: float = 0.04,
            contractual_years: float = 10.0) -> dict[str, Any]:
    """Expense by period from ``start`` to ``end`` (YYYY-MM-DD), per grant and in total."""
    if period not in ("month", "quarter", "year"):
        raise ValueError("period is month, quarter or year")
    if not 0 < volatility < 5 or not -0.05 < rate < 0.5:
        raise ValueError("volatility is a fraction (0.6 for 60%) and the risk-free rate a fraction (0.04 for 4%)")
    first, last = parse_date(start), parse_date(end)
    if last < first:
        raise ValueError("the end date is before the start date")
    values = grant_values(records, volatility, rate, contractual_years)
    grants = {g.id: g for g in records.grants}
    spans = _periods(first, last, period)
    rows = []
    totals = [0.0] * len(spans)
    for v in values:
        if not v["fair_value"]:
            continue
        g = grants[v["grant_id"]]
        amounts = []
        for i, (a, b) in enumerate(spans):
            amount = _recognised(records, g, v["fair_value"], b) - _recognised(records, g, v["fair_value"], a - timedelta(days=1))
            amounts.append(round(amount, 2))
            totals[i] += amount
        rows.append({"grant_id": g.id, "holder": v["holder"], "type": v["type"], "fair_value": v["fair_value"], "by_period": amounts,
                     "to_date": round(_recognised(records, g, v["fair_value"], last), 2)})
    return {"periods": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in spans], "grants": values, "expense": rows,
            "totals": [round(t, 2) for t in totals], "inputs": {"volatility": volatility, "risk_free_rate": rate,
                                                                 "contractual_years": contractual_years, "period": period},
            "problems": [f"{v['holder']} {v['type']} {v['grant_id']}: {v['problem']}" for v in values if v["problem"]]}


def expense_xlsx(records: CompanyRecords, company_name: str, report: dict) -> bytes:
    from .views import _sheet, _xlsx
    inputs = [["Grant", "Holder", "Type", "Grant date", "Quantity", "Exercise price", "409A FMV at grant", "Method", "Expected term (years)",
               "Volatility", "Risk-free rate", "Fair value per share", "Fair value", "Problem"]]
    for v in report["grants"]:
        inputs.append([v["grant_id"], v["holder"], v["type"], v["grant_date"], v["quantity"], v["exercise_price"], v["fmv"], v.get("method"),
                       v.get("expected_term_years"), v.get("volatility"), v.get("risk_free_rate"), v["fair_value_per_share"],
                       v["fair_value"], v["problem"]])
    i = report["inputs"]
    inputs += [[], [f"{company_name}. Options: Black-Scholes, simplified-method term, no dividends, volatility {i['volatility']}, "
                    f"risk-free rate {i['risk_free_rate']}, contractual term {i['contractual_years']} years unless the grant expires sooner. "
                    "Straight line over vesting, never below the vested share; forfeitures when they happen."]]
    head = ["Grant", "Holder", "Type", "Fair value"] + [p["end"] for p in report["periods"]] + ["Total"]
    rows = [head]
    cols = len(report["periods"])
    for r_i, r in enumerate(report["expense"], start=2):
        last_col = chr(ord("E") + cols - 1) if cols <= 22 else None
        total = (f"=SUM(E{r_i}:{last_col}{r_i})", round(sum(r["by_period"]), 2)) if last_col else round(sum(r["by_period"]), 2)
        rows.append([r["grant_id"], r["holder"], r["type"], r["fair_value"], *r["by_period"], total])
    rows.append(["Total", None, None, None, *report["totals"], round(sum(report["totals"]), 2)])
    return _xlsx([("Expense by period", _sheet(rows, [10, 24, 6, 14] + [14] * (cols + 1))),
                  ("Grant fair values", _sheet(inputs, [10, 24, 6, 12, 12, 12, 14, 22, 14, 10, 12, 16, 14, 30]))])
