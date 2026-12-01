"""Open Cap Table Format (OCF) 1.2.0: export a company, and import an OCF package into one.

OCF describes a cap table as objects (issuer, stakeholders, stock classes, stock plans, valuations) and a list of
transactions on securities. A security is never changed in place: a transfer, repurchase or cancellation of part of
a stock security consumes it and issues new securities for what moved (``resulting_security_ids``) and what stayed
(``balance_security_id``). The export does that; the import maps those securities back to the issuance they came
from, so a package this module writes reads back to the same cap table (``tests/test_ocf.py`` checks it).

Mapping:

* stock issuances and restricted stock (RSA grants, with their vesting as ``vestings``) -> ``TX_STOCK_ISSUANCE``;
* options, RSUs and SARs -> ``TX_EQUITY_COMPENSATION_ISSUANCE`` with ``vestings``; exercises, cancellations and
  expirations (a cancellation with the reason "Expired") on them;
* SAFEs and notes -> ``TX_CONVERTIBLE_ISSUANCE`` with a SAFE or note conversion mechanism;
* transfers, repurchases and cancellations of stock -> the stock transactions, with resulting and balance securities.

Option, RSU and warrant classes are not stock classes in OCF; grants in them point at the class issued on exercise.
What OCF has no field for (a vesting start other than the grant date, a note's maturity date) travels in
``comments`` as ``yoraito:<field>=<value>``.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from . import service
from .models import GrantType, ShareClassType, StakeholderType, TransactionKind
from .ownership import dec
from .records import CompanyRecords, load_company, ownership_of
from .storage import CapTableStore
from .vesting import calculate_vested, parse_date

OCF_VERSION = "1.2.0"
FILES = {
    "stakeholders_files": ("Stakeholders.ocf.json", "OCF_STAKEHOLDERS_FILE"),
    "stock_classes_files": ("StockClasses.ocf.json", "OCF_STOCK_CLASSES_FILE"),
    "stock_plans_files": ("StockPlans.ocf.json", "OCF_STOCK_PLANS_FILE"),
    "stock_legend_templates_files": ("StockLegends.ocf.json", "OCF_STOCK_LEGEND_TEMPLATES_FILE"),
    "vesting_terms_files": ("VestingTerms.ocf.json", "OCF_VESTING_TERMS_FILE"),
    "valuations_files": ("Valuations.ocf.json", "OCF_VALUATIONS_FILE"),
    "transactions_files": ("Transactions.ocf.json", "OCF_TRANSACTIONS_FILE"),
}
RELATIONSHIP = {StakeholderType.FOUNDER: "FOUNDER", StakeholderType.EMPLOYEE: "EMPLOYEE", StakeholderType.ADVISOR: "ADVISOR",
                StakeholderType.INVESTOR: "INVESTOR", StakeholderType.BOARD: "BOARD_MEMBER"}
FROM_RELATIONSHIP = {"FOUNDER": "founder", "EMPLOYEE": "employee", "EXECUTIVE": "employee", "OFFICER": "employee",
                     "NON_US_EMPLOYEE": "employee", "EX_EMPLOYEE": "employee", "ADVISOR": "advisor", "CONSULTANT": "advisor",
                     "EX_ADVISOR": "advisor", "EX_CONSULTANT": "advisor", "INVESTOR": "investor", "BOARD_MEMBER": "board"}
COMPENSATION = {GrantType.ISO: "OPTION_ISO", GrantType.NSO: "OPTION_NSO", GrantType.RSU: "RSU", GrantType.SAR: "SSAR"}
# Transactions that do not change who holds what: read and counted, not stored.
NO_EFFECT = {"TX_STOCK_ACCEPTANCE", "TX_EQUITY_COMPENSATION_ACCEPTANCE", "TX_CONVERTIBLE_ACCEPTANCE", "TX_WARRANT_ACCEPTANCE",
             "TX_PLAN_SECURITY_ACCEPTANCE", "TX_ISSUER_AUTHORIZED_SHARES_ADJUSTMENT", "TX_STOCK_CLASS_AUTHORIZED_SHARES_ADJUSTMENT",
             "CE_STAKEHOLDER_RELATIONSHIP", "CE_STAKEHOLDER_STATUS"}
FROM_COMPENSATION = {"OPTION_ISO": "iso", "OPTION_NSO": "nso", "OPTION": "nso", "RSU": "rsu", "SSAR": "sar", "CSAR": "sar"}


def num(value: Any) -> str:
    """An OCF Numeric: a fixed-point string with at most 10 decimal places."""
    text = format(dec(value).quantize(Decimal("1e-10")), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def money(value: Any) -> dict:
    return {"amount": num(value or 0), "currency": "USD"}


def _add_months(start: date, months: int) -> date:
    year, month = divmod(start.month - 1 + months, 12)
    year += start.year
    month += 1
    for day in (start.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError(start)


def _months(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0)


def _vestings(grant, schedule) -> list[dict]:
    """Each date on which shares vest and how many, from the grant's schedule (none when it has no schedule)."""
    if schedule is None:
        return []
    start = parse_date(grant.vesting_start or grant.grant_date)
    out, before = [], 0
    for month in range(1, (schedule.vesting_months or 0) + 1):
        on = _add_months(start, month)
        vested = calculate_vested(grant, schedule, on.isoformat()).vested
        if vested > before:
            out.append({"date": on.isoformat(), "amount": str(vested - before)})
            before = vested
    return out


def _meta(comments: list[str]) -> dict[str, str]:
    out = {}
    for comment in comments or []:
        if isinstance(comment, str) and comment.startswith("yoraito:") and "=" in comment:
            key, value = comment[len("yoraito:"):].split("=", 1)
            out[key] = value
    return out


# ---- export ---------------------------------------------------------------------------------------------------------

@dataclass
class _Ledger:
    """Stock securities as OCF sees them: each (root security, holder) holds a list of [security id, quantity]."""
    held: dict[tuple[str, str], list[list]] = field(default_factory=lambda: defaultdict(list))
    count: int = 0

    def new_id(self, base: str) -> str:
        self.count += 1
        return f"{base}-{self.count}"


def export_ocf(records: CompanyRecords, company) -> dict[str, dict]:
    """The OCF files of a company as {file name: JSON}, the manifest included."""
    stock_classes = [c for c in records.share_classes if c.type in (ShareClassType.COMMON, ShareClassType.PREFERRED)]
    common = next((c for c in stock_classes if c.type == ShareClassType.COMMON), None)
    stock_ids = {c.id for c in stock_classes}
    plan_by_id = {p.id: p for p in records.plans}
    if (records.grants or records.valuations or records.plans) and common is None:
        raise service.CapTableError("OCF needs a common stock class for options and 409As to refer to; add one first")

    def stock_class_for(grant) -> str:
        plan = plan_by_id.get(grant.plan_id or "")
        if grant.share_class_id in stock_ids:
            return grant.share_class_id
        if plan and plan.share_class_id in stock_ids:
            return plan.share_class_id
        return common.id

    stakeholders = []
    for s in records.stakeholders:
        item = {"object_type": "STAKEHOLDER", "id": s.id, "name": {"legal_name": s.name},
                "stakeholder_type": "INSTITUTION" if s.type == StakeholderType.INVESTOR else "INDIVIDUAL",
                "current_relationship": RELATIONSHIP.get(s.type, "OTHER"), "comments": []}
        if s.email:
            item["contact_info"] = {"emails": [{"email_type": "BUSINESS", "email_address": s.email}]}
        stakeholders.append(item)

    classes = []
    for seniority, c in enumerate(sorted(stock_classes, key=lambda c: c.type != ShareClassType.COMMON), start=1):
        item = {"object_type": "STOCK_CLASS", "id": c.id, "name": c.name, "class_type": c.type.value.upper(),
                "default_id_prefix": "CS-" if c.type == ShareClassType.COMMON else "PS-",
                "initial_shares_authorized": num(c.authorized_shares) if c.authorized_shares else "UNLIMITED",
                "votes_per_share": "1" if c.voting_rights else "0", "par_value": money(c.par_value),
                "seniority": "1" if c.type == ShareClassType.COMMON else str(seniority),
                "comments": [f"yoraito:anti_dilution={c.anti_dilution}"] if c.anti_dilution not in ("", "none") else []}
        if c.type == ShareClassType.PREFERRED:
            item["price_per_share"] = money(c.issue_price)
            item["liquidation_preference_multiple"] = num(c.liquidation_pref)
            if common is not None:
                item["conversion_rights"] = [{"type": "STOCK_CLASS_CONVERSION_RIGHT", "converts_to_stock_class_id": common.id,
                                              "conversion_mechanism": {"type": "RATIO_CONVERSION", "conversion_price": money(c.issue_price),
                                                                       "ratio": {"numerator": num(c.conversion_ratio), "denominator": "1"},
                                                                       "rounding_type": "NORMAL"}}]
        classes.append(item)

    plans = [{"object_type": "STOCK_PLAN", "id": p.id, "plan_name": p.name, "initial_shares_reserved": num(p.authorized_shares),
              "default_cancellation_behavior": "RETURN_TO_POOL",
              "stock_class_ids": [p.share_class_id if p.share_class_id in stock_ids else common.id],
              **({"board_approval_date": p.board_approval_date} if p.board_approval_date else {}), "comments": []}
             for p in records.plans]
    valuations = [{"object_type": "VALUATION", "id": v.id, "price_per_share": money(v.fmv_per_share), "effective_date": v.date,
                   "valuation_type": "409A", "stock_class_id": common.id, **({"provider": v.provider} if v.provider else {}),
                   "comments": ([f"yoraito:methodology={v.methodology}"] if v.methodology else [])
                   + ([f"yoraito:shares_valued={v.shares_valued}"] if v.shares_valued else [])
                   + ([f"yoraito:equity_value={v.equity_value:g}"] if v.equity_value else [])} for v in records.valuations]

    ledger = _Ledger()
    txs: list[dict] = []

    def stock_issuance(security_id, holder, class_id, quantity, price, on, custom, extra=None, tx_id=None):
        item = {"object_type": "TX_STOCK_ISSUANCE", "id": tx_id or f"tx-{security_id}", "security_id": security_id, "date": on,
                "stakeholder_id": holder, "custom_id": custom, "stock_class_id": class_id, "share_price": money(price),
                "quantity": num(quantity), "security_law_exemptions": [], "stock_legend_ids": [], **(extra or {})}
        txs.append(item)
        return item

    issuance_class = {}
    for i in records.issuances:
        stock_issuance(i.id, i.stakeholder_id, i.share_class_id, i.quantity, i.price_per_share, i.issue_date, i.certificate or i.id,
                       {**({"board_approval_date": i.board_approval_date} if i.board_approval_date else {}),
                        **({"comments": [f"yoraito:round_id={i.round_id}"]} if i.round_id else {})})
        ledger.held[(i.id, i.stakeholder_id)].append([i.id, i.quantity])
        issuance_class[i.id] = (i.share_class_id, i.price_per_share, i.certificate or i.id)

    for g in records.grants:
        schedule = records.vesting_schedules.get(g.vesting_schedule_id) if g.vesting_schedule_id else None
        comments = [f"yoraito:vesting_start={g.vesting_start}"] if g.vesting_start and g.vesting_start != g.grant_date else []
        approvals = {"board_approval_date": g.board_approval_date} if g.board_approval_date else {}
        if g.grant_type == GrantType.RSA:
            stock_issuance(g.id, g.stakeholder_id, stock_class_for(g), g.quantity, g.exercise_price, g.grant_date, g.id,
                           {"vestings": _vestings(g, schedule), "comments": comments + ["yoraito:grant=rsa"], **approvals})
            ledger.held[(g.id, g.stakeholder_id)].append([g.id, g.quantity])
            issuance_class[g.id] = (stock_class_for(g), g.exercise_price, g.id)
        elif g.grant_type in COMPENSATION:
            item = {"object_type": "TX_EQUITY_COMPENSATION_ISSUANCE", "id": f"tx-{g.id}", "security_id": g.id, "date": g.grant_date,
                    "stakeholder_id": g.stakeholder_id, "custom_id": g.id, "compensation_type": COMPENSATION[g.grant_type],
                    "quantity": num(g.quantity), "stock_class_id": stock_class_for(g), "vestings": _vestings(g, schedule),
                    "expiration_date": g.expiration_date or None, "termination_exercise_windows": [], "security_law_exemptions": [],
                    "comments": comments, **approvals}
            if g.plan_id:
                item["stock_plan_id"] = g.plan_id
            if g.grant_type == GrantType.SAR:
                item["base_price"] = money(g.exercise_price)
            elif g.grant_type != GrantType.RSU:
                item["exercise_price"] = money(g.exercise_price)
            txs.append(item)

    for g in records.grants:
        if g.accepted_date and (g.grant_type == GrantType.RSA or g.grant_type in COMPENSATION):
            kind = "TX_STOCK_ACCEPTANCE" if g.grant_type == GrantType.RSA else "TX_EQUITY_COMPENSATION_ACCEPTANCE"
            txs.append({"object_type": kind, "id": f"tx-accept-{g.id}", "security_id": g.id, "date": g.accepted_date, "comments": []})

    for s in records.safes:
        mechanism = {"type": "SAFE_CONVERSION", "conversion_mfn": bool(s.mfn),
                     "conversion_timing": "POST_MONEY" if s.type.value == "post_money" else "PRE_MONEY"}
        if s.cap:
            mechanism["conversion_valuation_cap"] = money(s.cap)
        if s.discount:
            mechanism["conversion_discount"] = num(s.discount)
        txs.append({"object_type": "TX_CONVERTIBLE_ISSUANCE", "id": f"tx-{s.id}", "security_id": s.id, "date": s.date,
                    "stakeholder_id": s.investor_id, "custom_id": s.id, "convertible_type": "SAFE", "investment_amount": money(s.amount),
                    "conversion_triggers": [{"trigger_id": f"{s.id}-conversion", "type": "UNSPECIFIED",
                                             "conversion_right": {"type": "CONVERTIBLE_CONVERSION_RIGHT", "conversion_mechanism": mechanism,
                                                                  "converts_to_future_round": True}}],
                    "seniority": 1, "security_law_exemptions": [], "comments": []})
    for n in records.notes:
        mechanism = {"type": "CONVERTIBLE_NOTE_CONVERSION", "interest_rates": [{"rate": num(n.interest_rate), "accrual_start_date": n.issue_date}],
                     "day_count_convention": "ACTUAL_365", "interest_payout": "DEFERRED", "interest_accrual_period": "DAILY",
                     "compounding_type": "SIMPLE"}
        if n.conversion_cap:
            mechanism["conversion_valuation_cap"] = money(n.conversion_cap)
        if n.conversion_discount:
            mechanism["conversion_discount"] = num(n.conversion_discount)
        txs.append({"object_type": "TX_CONVERTIBLE_ISSUANCE", "id": f"tx-{n.id}", "security_id": n.id, "date": n.issue_date,
                    "stakeholder_id": n.investor_id, "custom_id": n.id, "convertible_type": "NOTE", "investment_amount": money(n.principal),
                    "conversion_triggers": [{"trigger_id": f"{n.id}-conversion", "type": "UNSPECIFIED",
                                             "conversion_right": {"type": "CONVERTIBLE_CONVERSION_RIGHT", "conversion_mechanism": mechanism,
                                                                  "converts_to_future_round": True}}],
                    "seniority": 1, "security_law_exemptions": [],
                    "comments": [f"yoraito:maturity_date={n.maturity_date}"] if n.maturity_date else []})

    grants = {g.id: g for g in records.grants}
    issuances = {i.id: i for i in records.issuances}
    for t in sorted(records.transactions, key=lambda t: (t.date, t.created_at or "")):
        if t.security_id in grants and grants[t.security_id].grant_type != GrantType.RSA:
            g = grants[t.security_id]
            if t.kind == TransactionKind.EXERCISE:
                shares = f"{t.id}-shares"
                txs.append({"object_type": "TX_EQUITY_COMPENSATION_EXERCISE", "id": f"tx-{t.id}", "security_id": g.id, "date": t.date,
                            "quantity": num(t.quantity), "resulting_security_ids": [shares], "comments": []})
                stock_issuance(shares, g.stakeholder_id, stock_class_for(g), t.quantity, t.price_per_share, t.date, shares,
                               {"comments": ["yoraito:from_exercise"]})
            else:
                txs.append({"object_type": "TX_EQUITY_COMPENSATION_CANCELLATION", "id": f"tx-{t.id}", "security_id": g.id, "date": t.date,
                            "quantity": num(t.quantity), "reason_text": "Expired" if t.kind == TransactionKind.EXPIRE else (t.note or "Cancelled"),
                            "comments": []})
            continue
        root = t.security_id
        owner = issuances[root].stakeholder_id if root in issuances else grants[root].stakeholder_id
        holder = t.from_stakeholder_id or owner
        class_id, price, custom = issuance_class[root]
        left = t.quantity
        securities = ledger.held[(root, holder)]
        while left > 0 and securities:
            security, quantity = securities[0]
            used = min(left, quantity)
            left -= used
            securities.pop(0)
            base = {"id": ledger.new_id(f"tx-{t.id}"), "security_id": security, "date": t.date, "quantity": num(used), "comments": []}
            if used < quantity:
                balance = ledger.new_id(f"{security}-balance")
                stock_issuance(balance, holder, class_id, quantity - used, price, t.date, f"{custom}-B", {"comments": ["yoraito:balance"]})
                base["balance_security_id"] = balance
                securities.insert(0, [balance, quantity - used])
            if t.kind == TransactionKind.TRANSFER:
                result = ledger.new_id(f"{security}-to")
                stock_issuance(result, t.to_stakeholder_id, class_id, used, t.price_per_share or price, t.date, f"{custom}-T",
                               {"comments": ["yoraito:transfer"]})
                ledger.held[(root, t.to_stakeholder_id)].append([result, used])
                txs.append({"object_type": "TX_STOCK_TRANSFER", **base, "resulting_security_ids": [result],
                            **({"consideration_text": f"{num(t.price_per_share)} USD per share"} if t.price_per_share else {})})
            elif t.kind == TransactionKind.REPURCHASE:
                txs.append({"object_type": "TX_STOCK_REPURCHASE", **base, "price": money(t.price_per_share)})
            else:
                txs.append({"object_type": "TX_STOCK_CANCELLATION", **base, "reason_text": t.note or "Cancelled"})

    issuer_date = company.incorporation_date or (company.created_at or date.today().isoformat())[:10]
    country = {"UK": "GB"}.get((company.jurisdiction or "US").upper(), (company.jurisdiction or "US").upper()[:2])
    files = {
        "stakeholders_files": stakeholders, "stock_classes_files": classes, "stock_plans_files": plans,
        "stock_legend_templates_files": [], "vesting_terms_files": [], "valuations_files": valuations,
        "transactions_files": sorted(txs, key=lambda t: (t["date"], 0 if "ISSUANCE" in t["object_type"] else 1)),
    }
    out: dict[str, dict] = {}
    manifest = {"ocf_version": OCF_VERSION, "file_type": "OCF_MANIFEST_FILE",
                "issuer": {"object_type": "ISSUER", "id": company.id, "legal_name": company.name, "formation_date": issuer_date,
                           "country_of_formation": country, "comments": [] if company.incorporation_date else
                           ["yoraito:formation_date_not_recorded"]},
                "as_of": date.today().isoformat(), "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    for key, (name, file_type) in FILES.items():
        out[name] = {"file_type": file_type, "items": files[key]}
        manifest[key] = [{"filepath": f"./{name}", "md5": hashlib.md5(_dump(out[name])).hexdigest()}]
    out["Manifest.ocf.json"] = manifest
    return out


def _dump(data: dict) -> bytes:
    return json.dumps(data, indent=2).encode("utf-8")


def export_zip(store: CapTableStore, company_id: str) -> bytes:
    company = service.get_company(store, company_id)
    files = export_ocf(load_company(store, company_id), company)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, _dump(data))
    return buffer.getvalue()


# ---- import ---------------------------------------------------------------------------------------------------------

def read_package(data: bytes) -> dict[str, dict]:
    """The OCF files in a .zip (or a single manifest-less .json file) as {file name: JSON}."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return {name.rsplit("/", 1)[-1]: json.loads(z.read(name)) for name in z.namelist() if name.endswith(".json")}
    except zipfile.BadZipFile:
        try:
            return {"package.json": json.loads(data)}
        except ValueError:
            raise service.CapTableError("the file is neither an OCF .zip nor OCF JSON") from None


def _items(files: dict[str, dict], file_type: str) -> list[dict]:
    out = []
    for data in files.values():
        if isinstance(data, dict) and data.get("file_type") == file_type:
            out.extend(data.get("items", []))
    return out


def _vesting_args(issued_on: str, vestings: list[dict], comments: list[str]) -> dict:
    """Our schedule from OCF ``vestings``: monthly after a cliff (or none), measured from the vesting start."""
    if not vestings:
        return {"vesting": "immediate"}
    start = parse_date(_meta(comments).get("vesting_start") or issued_on)
    dates = sorted(parse_date(v["date"]) for v in vestings)
    first, last = _months(start, dates[0]), _months(start, dates[-1])
    args = {"vesting": "4y1c" if first > 1 else "4y", "cliff_months": first if first > 1 else 0, "vesting_months": last}
    if _meta(comments).get("vesting_start"):
        args["vesting_start"] = start.isoformat()
    return args


def _apply(store: CapTableStore, company_id: str, files: dict[str, dict]) -> dict:
    ids: dict[str, str] = {}                     # OCF id -> our id
    counts: dict[str, int] = defaultdict(int)
    skipped: dict[str, int] = defaultdict(int)
    problems: list[str] = []

    def attempt(label: str, action):
        try:
            result = action()
            counts[label] += 1
            return result
        except KeyError as error:
            problems.append(f"{label}: unknown id {error.args[0]!r}")
            return None
        except (service.CapTableError, TypeError, ValueError) as error:
            problems.append(f"{label}: {error}")
            return None

    for s in _items(files, "OCF_STAKEHOLDERS_FILE"):
        relationship = s.get("current_relationship") or (s.get("current_relationships") or [None])[0]
        kind = FROM_RELATIONSHIP.get(relationship or "", "investor" if s.get("stakeholder_type") == "INSTITUTION" else "employee")
        email = next((e["email_address"] for e in (s.get("contact_info") or {}).get("emails", [])), "")
        made = attempt("stakeholder", lambda s=s, kind=kind, email=email: service.add_stakeholder(store, company_id, s["name"]["legal_name"], kind, email))
        if made:
            ids[s["id"]] = made.id
    classes = _items(files, "OCF_STOCK_CLASSES_FILE")
    for c in classes:
        ratio = 1.0
        for right in c.get("conversion_rights") or []:
            mechanism = right.get("conversion_mechanism") or {}
            if mechanism.get("type") == "RATIO_CONVERSION":
                ratio = float(Decimal(mechanism["ratio"]["numerator"]) / Decimal(mechanism["ratio"]["denominator"]))
        authorized = c.get("initial_shares_authorized")
        made = attempt("stock class", lambda c=c, ratio=ratio, authorized=authorized: service.add_share_class(
            store, company_id, c["name"], c["class_type"].lower(), float((c.get("par_value") or {}).get("amount", 0.0001)),
            float((c.get("price_per_share") or {}).get("amount", 0)), float(c.get("liquidation_preference_multiple") or 1), ratio,
            int(Decimal(authorized)) if authorized not in (None, "UNLIMITED", "NOT APPLICABLE") else 0,
            _meta(c.get("comments")).get("anti_dilution", "none")))
        if made:
            ids[c["id"]] = made.id
    for p in _items(files, "OCF_STOCK_PLANS_FILE"):
        class_id = ids.get((p.get("stock_class_ids") or [p.get("stock_class_id")])[0] or "", "")
        made = attempt("stock plan", lambda p=p, class_id=class_id: service.add_plan(
            store, company_id, p["plan_name"], int(Decimal(p["initial_shares_reserved"])), class_id, p.get("board_approval_date", "")))
        if made:
            ids[p["id"]] = made.id
    for v in _items(files, "OCF_VALUATIONS_FILE"):
        meta = _meta(v.get("comments"))
        attempt("valuation", lambda v=v, meta=meta: service.add_valuation(
            store, company_id, float(v["price_per_share"]["amount"]), v["effective_date"], v.get("provider", ""),
            meta.get("methodology", ""), int(meta.get("shares_valued") or 0), float(meta.get("equity_value") or 0)))

    txs = _items(files, "OCF_TRANSACTIONS_FILE")
    stock_by_security = {t["security_id"]: t for t in txs if t["object_type"] == "TX_STOCK_ISSUANCE"}
    derived = set()
    for t in txs:
        derived.update(t.get("resulting_security_ids") or [])
        if t.get("balance_security_id"):
            derived.add(t["balance_security_id"])
    award_classes: dict[str, str] = {}

    def award_class(kind: str) -> str:
        name, class_type = ("RSUs", "rsu") if kind == "rsu" else ("Options", "option")
        if name not in award_classes:
            existing = next((r["id"] for r in store.get_share_classes(company_id) if service._key(r["name"]) == service._key(name)), None)
            award_classes[name] = existing or service.add_share_class(store, company_id, name, class_type).id
        return award_classes[name]

    where: dict[str, tuple[str, str]] = {}       # OCF stock security -> (our issuance or RSA grant id, holder)
    order = {"TX_STOCK_ISSUANCE": 0, "TX_EQUITY_COMPENSATION_ISSUANCE": 0, "TX_PLAN_SECURITY_ISSUANCE": 0, "TX_CONVERTIBLE_ISSUANCE": 0}
    for t in sorted(txs, key=lambda t: (t["date"], order.get(t["object_type"], 1))):
        kind = t["object_type"]
        comments = t.get("comments") or []
        if kind == "TX_STOCK_ISSUANCE":
            if t["security_id"] in derived:
                continue
            holder = ids.get(t["stakeholder_id"], t["stakeholder_id"])
            class_id = ids.get(t["stock_class_id"], t["stock_class_id"])
            if t.get("vestings") or "yoraito:grant=rsa" in comments:
                made = attempt("restricted stock", lambda t=t, holder=holder, class_id=class_id: service.issue_grant(
                    store, company_id, holder, class_id, int(Decimal(t["quantity"])), "rsa", t["date"], float(t["share_price"]["amount"]),
                    board_approval_date=t.get("board_approval_date", ""), **_vesting_args(t["date"], t.get("vestings"), comments)))
            else:
                made = attempt("stock issuance", lambda t=t, holder=holder, class_id=class_id: service.issue_shares(
                    store, company_id, holder, class_id, int(Decimal(t["quantity"])), float(t["share_price"]["amount"]), t["date"],
                    t.get("custom_id", "") if t.get("custom_id") != t["security_id"] else "", "", t.get("board_approval_date", "")))
            if made:
                where[t["security_id"]] = (made.id, holder)
        elif kind in ("TX_EQUITY_COMPENSATION_ISSUANCE", "TX_PLAN_SECURITY_ISSUANCE"):
            grant_type = FROM_COMPENSATION.get(t.get("compensation_type") or t.get("plan_security_type", ""), "nso")
            price = (t.get("exercise_price") or t.get("base_price") or {}).get("amount", 0)
            made = attempt("equity grant", lambda t=t, grant_type=grant_type, price=price: service.issue_grant(
                store, company_id, ids.get(t["stakeholder_id"], t["stakeholder_id"]), award_class(grant_type), int(Decimal(t["quantity"])),
                grant_type, t["date"], float(price), board_approval_date=t.get("board_approval_date", ""),
                expiration_date=t.get("expiration_date") or "", plan_id=ids.get(t.get("stock_plan_id") or "", ""),
                **_vesting_args(t["date"], t.get("vestings"), comments)))
            if made:
                ids[t["security_id"]] = made.id
        elif kind == "TX_CONVERTIBLE_ISSUANCE":
            mechanism = ((t.get("conversion_triggers") or [{}])[0].get("conversion_right") or {}).get("conversion_mechanism") or {}
            cap = float(mechanism["conversion_valuation_cap"]["amount"]) if mechanism.get("conversion_valuation_cap") else None
            discount = float(mechanism["conversion_discount"]) if mechanism.get("conversion_discount") else None
            investor = ids.get(t["stakeholder_id"], t["stakeholder_id"])
            amount = float(t["investment_amount"]["amount"])
            if t.get("convertible_type") == "NOTE":
                rate = (mechanism.get("interest_rates") or [{}])[0]
                attempt("note", lambda: service.add_note(store, company_id, investor, amount, float(rate.get("rate", 0)),
                                                          rate.get("accrual_start_date") or t["date"], _meta(comments).get("maturity_date", ""),
                                                          cap, discount))
            else:
                timing = "pre_money" if mechanism.get("conversion_timing") == "PRE_MONEY" else "post_money"
                attempt("SAFE", lambda: service.add_safe(store, company_id, investor, amount, cap, discount, t["date"], timing))
        elif kind in ("TX_EQUITY_COMPENSATION_EXERCISE", "TX_PLAN_SECURITY_EXERCISE"):
            attempt("exercise", lambda t=t: service.exercise(store, ids[t["security_id"]], int(Decimal(t["quantity"])), t["date"]))
        elif kind in ("TX_EQUITY_COMPENSATION_CANCELLATION", "TX_PLAN_SECURITY_CANCELLATION"):
            expired = (t.get("reason_text") or "").strip().lower() == "expired"
            attempt("cancellation", lambda t=t, expired=expired: service.cancel(
                store, ids[t["security_id"]], int(Decimal(t["quantity"])), t["date"], "" if expired else t.get("reason_text", ""), expired))
        elif kind in ("TX_STOCK_TRANSFER", "TX_STOCK_REPURCHASE", "TX_STOCK_CANCELLATION"):
            if t["security_id"] not in where:
                problems.append(f"{kind} on unknown security {t['security_id']!r}")
                continue
            root, holder = where[t["security_id"]]
            quantity = int(Decimal(t["quantity"]))
            if kind == "TX_STOCK_TRANSFER":
                for result in t.get("resulting_security_ids") or []:
                    target = stock_by_security.get(result)
                    if target is None:
                        problems.append(f"transfer result {result!r} has no stock issuance")
                        continue
                    receiver = ids.get(target["stakeholder_id"], target["stakeholder_id"])
                    done = attempt("transfer", lambda target=target, receiver=receiver: service.transfer(
                        store, root, receiver, int(Decimal(target["quantity"])), t["date"],
                        float(target["share_price"]["amount"]) if target.get("share_price") else 0.0, holder))
                    if done:
                        where[result] = (root, receiver)
            elif kind == "TX_STOCK_REPURCHASE":
                attempt("repurchase", lambda: service.repurchase(store, root, quantity, float((t.get("price") or {}).get("amount", 0)),
                                                                 t["date"], holder))
            else:
                attempt("stock cancellation", lambda: service.cancel(store, root, quantity, t["date"], t.get("reason_text", ""),
                                                                     from_stakeholder_id=holder))
            if t.get("balance_security_id"):
                where[t["balance_security_id"]] = (root, holder)
        elif kind in ("TX_STOCK_ACCEPTANCE", "TX_EQUITY_COMPENSATION_ACCEPTANCE") and (
                ids.get(t["security_id"]) or where.get(t["security_id"], ("", ""))[0]) in {g["id"] for g in store.get_grants(company_id)}:
            from .statements import record_approval
            grant_id = ids.get(t["security_id"]) or where[t["security_id"]][0]
            attempt("acceptance", lambda grant_id=grant_id, t=t: record_approval(store, grant_id, accepted_date=t["date"]))
        elif kind in NO_EFFECT:
            skipped[kind] += 1
        else:
            problems.append(f"{kind} is not imported, so the cap table would be wrong without it")
    return {"added": dict(counts), "problems": problems, "skipped": dict(skipped)}


def preview(store: CapTableStore, company_id: str, files: dict[str, dict], commit: bool = False) -> dict:
    """Import inside a transaction; roll back, or commit when ``commit`` and nothing went wrong."""
    service.get_company(store, company_id)
    manifest = next((f for f in files.values() if isinstance(f, dict) and f.get("file_type") == "OCF_MANIFEST_FILE"), None)
    version = (manifest or {}).get("ocf_version") or next((f.get("ocf_version") for f in files.values() if isinstance(f, dict)), None)
    store.conn.begin()
    try:
        outcome = _apply(store, company_id, files)
        outcome.update({"ok": not outcome["problems"], "ocf_version": version,
                        "issuer": ((manifest or {}).get("issuer") or {}).get("legal_name")})
        if outcome["ok"]:
            cap = ownership_of(load_company(store, company_id), company_id)
            outcome["result"] = {"fully_diluted": cap["total_fully_diluted"], "outstanding": cap["total_issued"],
                                 "stakeholders": len(cap["stakeholders"])}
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
