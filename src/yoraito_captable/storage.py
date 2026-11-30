"""DuckDB storage for yoraito-captable."""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

import duckdb

from .models import (
    Company, Stakeholder, ShareClass, EquityGrant, VestingSchedule,
    SAFE, ConvertibleNote, Valuation, Scenario, EquityPlan, FinancingRound, StockIssuance, Transaction,
)


class CapTableStore:
    """DuckDB-backed storage for cap table data."""

    def __init__(self, db_path: str | None = None, source: str | None = None):
        # Which surface wrote a change (cli, web, mcp); kept in the change log with every write.
        self.source = source or os.environ.get("YORAITO_CAPTABLE_SOURCE") or "unknown"
        if db_path is None:
            from yoraito_core.paths import app_dir
            db_path = str(app_dir("captable") / "data.duckdb")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        try:
            self.conn = duckdb.connect(db_path)
        except duckdb.IOException as error:
            text = str(error).lower()
            # Linux and macOS say "Could not set lock on file"; Windows says the file "is being used by another
            # process" and "is already open in" that process.
            if "lock" in text or "already open" in text or "used by another process" in text:
                raise RuntimeError(
                    f"The cap table database {db_path} is open in another yoraito-captable process (the web app, the "
                    "MCP server or a CLI command). DuckDB lets one process write at a time; close the other one, or "
                    "use it instead.") from error
            raise
        self._ensure_schema()

    def _ensure_schema(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS companies (
                id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL,
                incorporation_date VARCHAR, jurisdiction VARCHAR DEFAULT 'US',
                created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS stakeholders (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                name VARCHAR NOT NULL, email VARCHAR DEFAULT '',
                type VARCHAR NOT NULL, entity_id VARCHAR,
                created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS share_classes (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                name VARCHAR NOT NULL, type VARCHAR NOT NULL,
                par_value DOUBLE DEFAULT 0.0001, liquidation_pref DOUBLE DEFAULT 1.0,
                conversion_ratio DOUBLE DEFAULT 1.0, dividend_rate DOUBLE DEFAULT 0.0,
                voting_rights BOOLEAN DEFAULT true, anti_dilution VARCHAR DEFAULT 'none',
                created_at TIMESTAMP, issue_price DOUBLE DEFAULT 0.0
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS vesting_schedules (
                id VARCHAR PRIMARY KEY, type VARCHAR NOT NULL,
                cliff_months INTEGER DEFAULT 12, vesting_months INTEGER DEFAULT 48,
                milestone_description VARCHAR DEFAULT '', custom_schedule JSON
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS equity_grants (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                stakeholder_id VARCHAR NOT NULL, share_class_id VARCHAR NOT NULL,
                grant_type VARCHAR NOT NULL, quantity INTEGER NOT NULL,
                grant_date VARCHAR NOT NULL, exercise_price DOUBLE DEFAULT 0.0,
                vesting_schedule_id VARCHAR, vesting_start VARCHAR DEFAULT '',
                status VARCHAR DEFAULT 'active', expiration_date VARCHAR DEFAULT '',
                source_document VARCHAR DEFAULT '', board_approval_date VARCHAR DEFAULT '',
                election_83b BOOLEAN DEFAULT false, created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS safes (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                investor_id VARCHAR NOT NULL, amount DOUBLE NOT NULL,
                cap DOUBLE, discount DOUBLE, date VARCHAR NOT NULL,
                type VARCHAR NOT NULL, mfn BOOLEAN DEFAULT false,
                status VARCHAR DEFAULT 'outstanding', source_document VARCHAR DEFAULT '',
                created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS convertible_notes (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                investor_id VARCHAR NOT NULL, principal DOUBLE NOT NULL,
                interest_rate DOUBLE NOT NULL, maturity_date VARCHAR NOT NULL,
                conversion_cap DOUBLE, conversion_discount DOUBLE,
                status VARCHAR DEFAULT 'outstanding', source_document VARCHAR DEFAULT '',
                created_at TIMESTAMP, issue_date VARCHAR DEFAULT ''
            )
        """)
        # Databases created before these columns existed.
        self.conn.execute("ALTER TABLE share_classes ADD COLUMN IF NOT EXISTS issue_price DOUBLE DEFAULT 0.0")
        self.conn.execute("ALTER TABLE convertible_notes ADD COLUMN IF NOT EXISTS issue_date VARCHAR DEFAULT ''")
        self.conn.execute("ALTER TABLE equity_grants ADD COLUMN IF NOT EXISTS plan_id VARCHAR")
        for column in ("accepted_date", "board_consent_document", "agreement_document"):
            self.conn.execute(f"ALTER TABLE equity_grants ADD COLUMN IF NOT EXISTS {column} VARCHAR DEFAULT ''")
        self.conn.execute("ALTER TABLE share_classes ADD COLUMN IF NOT EXISTS authorized_shares BIGINT DEFAULT 0")
        # Each stakeholder's protection from dilution (models.HolderTerms); one row per stakeholder.
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS holder_terms (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, stakeholder_id VARCHAR NOT NULL,
                pro_rata BOOLEAN DEFAULT FALSE, anti_dilution VARCHAR DEFAULT 'none',
                fixed_percentage DOUBLE DEFAULT 0.0, fixed_until_raised DOUBLE DEFAULT 0.0,
                lock_up_until VARCHAR DEFAULT '', note VARCHAR DEFAULT '', created_at TIMESTAMP
            )
        """)
        # Grants being prepared (drafts.py): nothing here is on the cap table until the draft is issued.
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS draft_sets (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, name VARCHAR NOT NULL, plan_id VARCHAR DEFAULT '',
                status VARCHAR NOT NULL, rows JSON, created_at VARCHAR, updated_at VARCHAR, issued_at VARCHAR DEFAULT ''
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS equity_plans (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, name VARCHAR NOT NULL,
                authorized_shares BIGINT NOT NULL, share_class_id VARCHAR DEFAULT '',
                board_approval_date VARCHAR DEFAULT '', created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS financing_rounds (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, name VARCHAR NOT NULL,
                close_date VARCHAR DEFAULT '', price_per_share DOUBLE DEFAULT 0.0, pre_money DOUBLE DEFAULT 0.0,
                share_class_id VARCHAR DEFAULT '', created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS stock_issuances (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, stakeholder_id VARCHAR NOT NULL,
                share_class_id VARCHAR NOT NULL, quantity BIGINT NOT NULL, price_per_share DOUBLE DEFAULT 0.0,
                issue_date VARCHAR NOT NULL, certificate VARCHAR DEFAULT '', round_id VARCHAR DEFAULT '',
                board_approval_date VARCHAR DEFAULT '', created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL, kind VARCHAR NOT NULL,
                security_id VARCHAR NOT NULL, quantity BIGINT NOT NULL, date VARCHAR NOT NULL,
                price_per_share DOUBLE DEFAULT 0.0, from_stakeholder_id VARCHAR DEFAULT '',
                to_stakeholder_id VARCHAR DEFAULT '', note VARCHAR DEFAULT '', created_at TIMESTAMP
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS valuations (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                date VARCHAR NOT NULL, fmv_per_share DOUBLE NOT NULL,
                provider VARCHAR DEFAULT '', methodology VARCHAR DEFAULT '',
                type VARCHAR DEFAULT '409a', created_at TIMESTAMP
            )
        """)
        # Databases created before these columns existed.
        self.conn.execute("ALTER TABLE valuations ADD COLUMN IF NOT EXISTS shares_valued BIGINT DEFAULT 0")
        self.conn.execute("ALTER TABLE valuations ADD COLUMN IF NOT EXISTS equity_value DOUBLE DEFAULT 0.0")
        # Every write, in order, with what was written and by which surface. Nothing is updated or deleted here.
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS changes (
                id VARCHAR PRIMARY KEY, changed_at TIMESTAMP NOT NULL, source VARCHAR NOT NULL,
                action VARCHAR NOT NULL, entity VARCHAR NOT NULL, entity_id VARCHAR NOT NULL,
                company_id VARCHAR, data JSON
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS scenarios (
                id VARCHAR PRIMARY KEY, company_id VARCHAR NOT NULL,
                name VARCHAR NOT NULL, description VARCHAR DEFAULT '',
                parameters JSON, results JSON, created_at TIMESTAMP
            )
        """)

    def record_change(self, action: str, entity: str, entity_id: str, company_id: str | None, data: Any = None) -> None:
        """Append one entry to the change log."""
        def plain(value):
            return value.value if isinstance(value, Enum) else str(value)
        payload = json.dumps(asdict(data) if hasattr(data, "__dataclass_fields__") else data, default=plain)
        self.conn.execute(
            "INSERT INTO changes (id, changed_at, source, action, entity, entity_id, company_id, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [uuid.uuid4().hex, datetime.now(), self.source, action, entity, entity_id, company_id, payload])

    def delete(self, table: str, record_id: str, entity: str, company_id: str | None, data: Any = None) -> None:
        """Remove one row; the change log keeps what it was."""
        self.conn.execute(f"DELETE FROM {table} WHERE id = ?", [record_id])
        self.record_change("deleted", entity, record_id, company_id, data)

    def get_changes(self, company_id: str | None = None, limit: int = 200):
        """The latest changes first, for one company or all."""
        if company_id:
            rows = self.conn.execute("SELECT * FROM changes WHERE company_id = ? ORDER BY changed_at DESC LIMIT ?", [company_id, limit]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM changes ORDER BY changed_at DESC LIMIT ?", [limit]).fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def save_company(self, c: Company):
        self.conn.execute("""
            INSERT INTO companies (id, name, incorporation_date, jurisdiction, created_at)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                name=?, incorporation_date=?, jurisdiction=?
        """, [c.id, c.name, c.incorporation_date, c.jurisdiction, c.created_at or None,
              c.name, c.incorporation_date, c.jurisdiction])
        self.record_change("saved", "company", c.id, c.id, c)

    def save_stakeholder(self, s: Stakeholder):
        self.conn.execute("""
            INSERT INTO stakeholders (id, company_id, name, email, type, entity_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, name=?, email=?, type=?, entity_id=?
        """, [s.id, s.company_id, s.name, s.email, s.type.value, s.entity_id, s.created_at or None,
              s.company_id, s.name, s.email, s.type.value, s.entity_id])
        self.record_change("saved", "stakeholder", s.id, s.company_id, s)

    def save_share_class(self, sc: ShareClass):
        self.conn.execute("""
            INSERT INTO share_classes (id, company_id, name, type, par_value, liquidation_pref, conversion_ratio, dividend_rate, voting_rights, anti_dilution, created_at, issue_price)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, name=?, type=?, par_value=?, liquidation_pref=?, conversion_ratio=?, dividend_rate=?, voting_rights=?, anti_dilution=?, issue_price=?
        """, [sc.id, sc.company_id, sc.name, sc.type.value, sc.par_value, sc.liquidation_pref,
              sc.conversion_ratio, sc.dividend_rate, sc.voting_rights, sc.anti_dilution, sc.created_at or None, sc.issue_price,
              sc.company_id, sc.name, sc.type.value, sc.par_value, sc.liquidation_pref,
              sc.conversion_ratio, sc.dividend_rate, sc.voting_rights, sc.anti_dilution, sc.issue_price])
        self.conn.execute("UPDATE share_classes SET authorized_shares = ? WHERE id = ?", [sc.authorized_shares, sc.id])
        self.record_change("saved", "share_class", sc.id, sc.company_id, sc)

    def save_grant(self, g: EquityGrant):
        self.conn.execute("""
            INSERT INTO equity_grants (id, company_id, stakeholder_id, share_class_id, grant_type, quantity, grant_date, exercise_price, vesting_schedule_id, vesting_start, status, expiration_date, source_document, board_approval_date, election_83b, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, stakeholder_id=?, share_class_id=?, grant_type=?, quantity=?, grant_date=?, exercise_price=?, vesting_schedule_id=?, vesting_start=?, status=?, expiration_date=?, source_document=?, board_approval_date=?, election_83b=?
        """, [g.id, g.company_id, g.stakeholder_id, g.share_class_id, g.grant_type.value, g.quantity,
              g.grant_date, g.exercise_price, g.vesting_schedule_id, g.vesting_start, g.status.value,
              g.expiration_date, g.source_document, g.board_approval_date, g.election_83b, g.created_at or None,
              g.company_id, g.stakeholder_id, g.share_class_id, g.grant_type.value, g.quantity,
              g.grant_date, g.exercise_price, g.vesting_schedule_id, g.vesting_start, g.status.value,
              g.expiration_date, g.source_document, g.board_approval_date, g.election_83b])
        self.conn.execute("UPDATE equity_grants SET plan_id = ?, accepted_date = ?, board_consent_document = ?, agreement_document = ? "
                          "WHERE id = ?", [g.plan_id, g.accepted_date, g.board_consent_document, g.agreement_document, g.id])
        self.record_change("saved", "grant", g.id, g.company_id, g)

    def save_safe(self, s: SAFE):
        self.conn.execute("""
            INSERT INTO safes (id, company_id, investor_id, amount, cap, discount, date, type, mfn, status, source_document, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, investor_id=?, amount=?, cap=?, discount=?, date=?, type=?, mfn=?, status=?, source_document=?
        """, [s.id, s.company_id, s.investor_id, s.amount, s.cap, s.discount, s.date, s.type.value,
              s.mfn, s.status.value, s.source_document, s.created_at or None,
              s.company_id, s.investor_id, s.amount, s.cap, s.discount, s.date, s.type.value,
              s.mfn, s.status.value, s.source_document])
        self.record_change("saved", "safe", s.id, s.company_id, s)

    def save_valuation(self, v: Valuation):
        self.conn.execute("""
            INSERT INTO valuations (id, company_id, date, fmv_per_share, provider, methodology, type, created_at,
                                    shares_valued, equity_value)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, date=?, fmv_per_share=?, provider=?, methodology=?, type=?, shares_valued=?, equity_value=?
        """, [v.id, v.company_id, v.date, v.fmv_per_share, v.provider, v.methodology, v.type, v.created_at or None,
              v.shares_valued or 0, v.equity_value or 0.0,
              v.company_id, v.date, v.fmv_per_share, v.provider, v.methodology, v.type, v.shares_valued or 0,
              v.equity_value or 0.0])
        self.record_change("saved", "valuation", v.id, v.company_id, v)

    def save_vesting_schedule(self, vs: VestingSchedule):
        custom = json.dumps(vs.custom_schedule or [])
        self.conn.execute("""
            INSERT INTO vesting_schedules (id, type, cliff_months, vesting_months, milestone_description, custom_schedule)
            VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                type=?, cliff_months=?, vesting_months=?, milestone_description=?, custom_schedule=?
        """, [vs.id, vs.type.value, vs.cliff_months, vs.vesting_months, vs.milestone_description, custom,
              vs.type.value, vs.cliff_months, vs.vesting_months, vs.milestone_description, custom])
        self.record_change("saved", "vesting_schedule", vs.id, None, vs)

    def save_note(self, n: ConvertibleNote):
        self.conn.execute("""
            INSERT INTO convertible_notes (id, company_id, investor_id, principal, interest_rate, maturity_date, conversion_cap, conversion_discount, status, source_document, created_at, issue_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                company_id=?, investor_id=?, principal=?, interest_rate=?, maturity_date=?, conversion_cap=?, conversion_discount=?, status=?, source_document=?, issue_date=?
        """, [n.id, n.company_id, n.investor_id, n.principal, n.interest_rate, n.maturity_date, n.conversion_cap,
              n.conversion_discount, n.status.value, n.source_document, n.created_at or None, n.issue_date,
              n.company_id, n.investor_id, n.principal, n.interest_rate, n.maturity_date, n.conversion_cap,
              n.conversion_discount, n.status.value, n.source_document, n.issue_date])
        self.record_change("saved", "note", n.id, n.company_id, n)

    def _insert(self, table: str, record, entity: str) -> None:
        """Insert or replace one record of the newer tables, whose columns are the dataclass fields."""
        values = {key: (value.value if isinstance(value, Enum) else value) for key, value in asdict(record).items()}
        if not values.get("created_at"):
            values["created_at"] = None
        columns = list(values)
        updates = ", ".join(f"{col}=excluded.{col}" for col in columns if col not in ("id", "created_at"))
        self.conn.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)}) "
            f"ON CONFLICT (id) DO UPDATE SET {updates}", [values[col] for col in columns])
        self.record_change("saved", entity, record.id, record.company_id, record)

    def save_scenario(self, sc: Scenario):
        self.conn.execute("""
            INSERT INTO scenarios (id, company_id, name, description, parameters, results, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
                name=excluded.name, description=excluded.description, parameters=excluded.parameters, results=excluded.results
        """, [sc.id, sc.company_id, sc.name, sc.description, json.dumps(sc.parameters), json.dumps(sc.results), sc.created_at or None])
        self.record_change("saved", "scenario", sc.id, sc.company_id, sc)

    def save_holder_terms(self, terms):
        self._insert("holder_terms", terms, "holder_terms")

    def get_holder_terms(self, company_id: str = None):
        return self._rows("holder_terms", company_id)

    def save_plan(self, plan: EquityPlan):
        self._insert("equity_plans", plan, "plan")

    def save_round(self, round_: FinancingRound):
        self._insert("financing_rounds", round_, "round")

    def save_issuance(self, issuance: StockIssuance):
        self._insert("stock_issuances", issuance, "issuance")

    def save_transaction(self, transaction: Transaction):
        self._insert("transactions", transaction, "transaction")

    def _rows(self, table: str, company_id: str | None, order: str = "created_at"):
        if company_id:
            rows = self.conn.execute(f"SELECT * FROM {table} WHERE company_id = ? ORDER BY {order}", [company_id]).fetchall()
        else:
            rows = self.conn.execute(f"SELECT * FROM {table} ORDER BY {order}").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_plans(self, company_id: str = None):
        return self._rows("equity_plans", company_id)

    def get_rounds(self, company_id: str = None):
        return self._rows("financing_rounds", company_id)

    def get_issuances(self, company_id: str = None):
        return self._rows("stock_issuances", company_id, "issue_date, created_at")

    def get_transactions(self, company_id: str = None):
        """In the order they happened: by date, then by when they were recorded."""
        return self._rows("transactions", company_id, "date, created_at")

    def get_vesting_schedules(self, ids=None):
        if ids is None:
            rows = self.conn.execute("SELECT * FROM vesting_schedules").fetchall()
        else:
            ids = list(ids)
            if not ids:
                return []
            rows = self.conn.execute(
                f"SELECT * FROM vesting_schedules WHERE id IN ({', '.join('?' for _ in ids)})", ids).fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_notes(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM convertible_notes WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM convertible_notes").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_companies(self):
        rows = self.conn.execute("SELECT * FROM companies").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_stakeholders(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM stakeholders WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM stakeholders").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_share_classes(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM share_classes WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM share_classes").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_grants(self, company_id: str = None, stakeholder_id: str = None):
        query = "SELECT * FROM equity_grants"
        params = []
        conditions = []
        if company_id:
            conditions.append("company_id = ?")
            params.append(company_id)
        if stakeholder_id:
            conditions.append("stakeholder_id = ?")
            params.append(stakeholder_id)
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        rows = self.conn.execute(query, params).fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_safes(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM safes WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM safes").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_valuations(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM valuations WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM valuations").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def get_scenarios(self, company_id: str = None):
        if company_id:
            rows = self.conn.execute("SELECT * FROM scenarios WHERE company_id = ?", [company_id]).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM scenarios").fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

    def close(self):
        self.conn.close()

    def query(self, sql: str):
        """Any SQL, for scripts and tests on the user's own machine. Not exposed through MCP or the web app."""
        rows = self.conn.execute(sql).fetchall()
        cols = [d[0] for d in self.conn.description]
        return [dict(zip(cols, r)) for r in rows]

