# PRD: yoraito-captable

## Overview

**Product:** yoraito-captable
**Alternative to:** Carta
**Category:** Cap Table Management
**License:** MIT (open source)
**Status:** Draft
**Target Release:** v1.0.0

## Product Vision

yoraito-captable is an open-source, local-first cap table management tool that handles the full equity lifecycle from first hire to exit. No per-stakeholder fees. No data leaving the machine. No lock-in.

## Primary Value Proposition

- **No Per-Stakeholder Fees:** Free and open source. Carta charges $3,000-13,000/year.
- **Full Data Ownership:** Your equity data stays on your machine. No vendor lock-in.
- **MCP-Native:** AI agents can query and manage cap tables via MCP.
- **Evidence Trail:** Every equity event has source document, approval, calculation, and audit trail.
- **OCTA-Aligned:** Aligned with Open Cap Table Alliance schema for interoperability.
- **AI Integration:** Embedded AI agent works with any model (local or cloud). AI proposes, code executes.

## AI Integration (Embedded AI Agent)

### What is the AI Agent?

The AI agent is the embedded intelligence layer that ships with every Yoraito micro-solution. AI helps users interact with the tool through natural language, proposes actions, explains results, and guides workflows.

### Model Flexibility

The AI agent works with **whatever model the user has configured**:
- **Local models:** Ollama, MLX (Apple Silicon), vLLM, llama.cpp
- **Cloud models:** OpenAI, Anthropic, Google, OpenRouter, or any OpenAI-compatible endpoint
- **No model lock-in:** The user chooses. AI adapts to the model's capabilities.

### AI Boundary (Non-Negotiable)

- **AI proposes, code executes.** The AI agent never calculates numbers.
- **No AI-generated numbers.** Every number comes from code/SQL, not the LLM.
- **Human approval for writes.** AI can propose writes but a human must approve.
- **Evidence trail.** Every AI action is logged with input, proposed action, approval status, execution result.
- **Fallback:** If no model is configured, AI features are disabled but the app works normally.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         YORAITO-CAPTABLE ARCHITECTURE                       │
└─────────────────────────────────────────────────────────────────────────────┘

  ┌───────────────────────┐
  │ Equity Documents      │
  │ (SAFEs, grants, etc.) │
  └───────────┬───────────┘
              │ Upload / Manual entry
              ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│               LOCAL RUNTIME (Node.js + React)                               │
│                                                                             │
│ ┌───────────────────┐    ┌────────────────────┐    ┌─────────────────────┐ │
│ │ Equity Engine     │    │ Vesting Calculator │    │ Scenario Modeler    │ │
│ │ (grants, SAFEs)   │    │ (cliff, linear)    │    │ (dilution, exit)    │ │
│ └───────────────────┘    └────────────────────┘    └─────────────────────┘ │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                                        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         LOCAL STORAGE (DuckDB on Parquet)                   │
│ path: ~/.yoraito-captable/data/                                             │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                                        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                         MCP SERVER (localhost)                              │
│ Exposes cap table operations as MCP tools with skills                       │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                    ┌───────────────────┴───────────────────┐
                    ▼                                       ▼
┌──────────────────────────────────────┐┌─────────────────────────────────────┐
│ Web UI (React + Tailwind)            ││ CLI / MCP Client                    │
│ (Browser-based, local)               ││ (Claude, Cursor, OpenCode)          │
└──────────────────────────────────────┘└─────────────────────────────────────┘
```

## User Journeys

### Journey 1: Set up a new cap table
1. Founder creates new company in yoraito-captable
2. Adds founders as stakeholders with initial share allocation
3. Defines share classes (common, preferred)
4. Records initial equity grants with vesting schedules
5. Views ownership summary (founder percentages)
6. Exports cap table to PDF/Excel

### Journey 2: Record a funding round
1. Founder creates new round (e.g., "Series A")
2. Adds investors as stakeholders
3. Records SAFE/convertible note conversions
4. Issues preferred shares to investors
5. System calculates dilution (founder % decreases)
6. Views updated ownership (founders, investors, option pool)
7. Generates investor update with ownership summary

### Journey 3: Issue employee equity
1. HR/Finance creates equity grant for new employee
2. Selects grant type (ISO, NSO, RSU)
3. Sets quantity, exercise price, vesting schedule (4-year, 1-year cliff)
4. Routes for board approval
5. Board approves grant
6. System tracks vesting over time
7. Employee views their equity in stakeholder portal

### Journey 4: Model a scenario
1. CFO opens scenario modeler
2. Creates "Series B" scenario
3. Adjusts: new investment amount, pre-money valuation, option pool expansion
4. System calculates: new ownership percentages, dilution impact
5. Compares base vs. Series B side-by-side
6. Exports scenario comparison for board meeting

### Journey 5: 409A valuation
1. Company receives 409A valuation from provider
2. Finance enters valuation: date, FMV per share, provider, methodology
3. System updates FMV for all share classes
4. System flags grants issued below new FMV (409A compliance check)
5. Generates 409A compliance report

### Journey 6: Exit waterfall
1. Company receives acquisition offer
2. Finance enters exit terms: price, structure, preferences
3. System calculates proceeds distribution by share class
4. Shows: liquidation preference, participation, conversion
5. Exports waterfall analysis for board/investors

---

## Existing Open-Source to Extend (VERIFIED)

| Project | License | Stars | Last Updated | What it does | Usable? |
|---|---|---|---|---|---|
| OpenCap Stack | Apache-2.0 | 25 | Oct 2026 | Cap table (no verified MCP) | Study only |
| Open-Cap-Format-OCF | Other | 195 | Nov 2026 | Open Cap Format standard (OCF) | Study (standard, not code) |
| Hanzo Cap Table | AGPL-3.0 | 0 | N/A | AGPL - cannot fork for commercial use | No |

### Build approach
Build from scratch. Study OpenCap Stack's data model. Use OCF standard for data interchange. Do not fork.

---

## Core Functional Requirements

### 1. Stakeholder Management (from Carta)
- Founders, investors, employees, advisors, board members
- Contact info, role, entity affiliation
- Stakeholder portal (read-only view with magic link access)
- Bulk import from CSV/Excel
- Stakeholder groups and permissions

### 2. Share Classes (from Carta)
- Common, preferred, options, warrants, RSUs, RSAs
- Par value, liquidation preference, conversion ratio
- Dividend rights, voting rights
- Anti-dilution provisions
- Multiple share classes per company

### 3. Equity Grants (from Carta)
- Stock options (ISO, NSO, RSU, RSA, SAR, CBU)
- Vesting schedules (cliff, linear, custom, milestone-based)
- Exercise tracking (exercise date, price, quantity)
- Expiration tracking (10-year rule, 90-day post-termination)
- 83(b) election tracking
- Grant modification and cancellation

### 4. SAFE/Convertible Notes (from Carta)
- SAFE (pre-money, post-money, cap, discount, MFN)
- Convertible notes (interest, maturity, conversion terms)
- Conversion modeling (what happens at next round)
- Pro-rata rights tracking
- SAFE fundraising workflows and closings

### 5. Dilution Modeling (from Carta)
- What-if scenarios (new round, new option pool, secondary sale)
- Waterfall analysis (exit proceeds distribution)
- Ownership percentage tracking over time
- Fully-diluted share count
- Priced round modeling
- Deal Pro Forma

### 6. 409A Valuation (from Carta)
- Valuation tracking (date, value, provider, methodology)
- FMV per share by share class
- 409A compliance reminders (annual refresh)
- Valuation history
- Automated 409A drafting (AI-assisted)

### 7. Investor Reporting (from Carta)
- Ownership summary (current, fully-diluted)
- Cap table export (PDF, Excel, CSV)
- Investor updates (quarterly/annual)
- Data room (document sharing with access controls)
- Board consent workflows
- Tender offer modeling

### 8. Compensation (from Carta)
- Compensation benchmarks (salary, equity, total cash)
- Role classification (job leveling)
- Market data by industry, stage, size
- Equity plan management (create, amend, terminate)

### 9. Tax & Compliance (from Carta)
- ASC 718 reporting (automated, audit-defensible)
- IFRS audit support
- QSBS attestation
- Tax withholding on exercise

### 10. Evidence
- Every equity event has: source document, approval, calculation, audit trail
- Exportable evidence pack (JSON/ZIP) for due diligence
- Hash of every record for integrity verification

## Technical Architecture Specifications

### Technology Stack

- **Base:** Build from scratch — Node.js + React + DuckDB
- **Database:** DuckDB (local, on Parquet files)
- **Frontend:** React + Tailwind
- **MCP Server:** Node.js
- **Desktop Wrapper (Optional):** Tauri v2

### Data Schema

```sql
CREATE TABLE stakeholders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT,
    type TEXT NOT NULL,
    entity_id TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE share_classes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    par_value DECIMAL(18,6),
    liquidation_pref DECIMAL(18,6),
    conversion_ratio DECIMAL(18,6) DEFAULT 1.0,
    dividend_rate DECIMAL(18,6),
    voting_rights BOOLEAN DEFAULT true
);

CREATE TABLE equity_grants (
    id TEXT PRIMARY KEY,
    stakeholder_id TEXT,
    share_class_id TEXT,
    quantity INTEGER NOT NULL,
    grant_date DATE NOT NULL,
    exercise_price DECIMAL(18,6),
    vesting_schedule TEXT,
    vesting_start DATE,
    cliff_months INTEGER,
    vesting_months INTEGER,
    status TEXT DEFAULT 'active',
    source_document TEXT
);

CREATE TABLE safes (
    id TEXT PRIMARY KEY,
    investor_id TEXT,
    amount DECIMAL(18,2) NOT NULL,
    cap DECIMAL(18,2),
    discount DECIMAL(5,4),
    date DATE NOT NULL,
    type TEXT NOT NULL,
    mfn BOOLEAN DEFAULT false,
    status TEXT DEFAULT 'outstanding',
    source_document TEXT
);

CREATE TABLE convertible_notes (
    id TEXT PRIMARY KEY,
    investor_id TEXT,
    principal DECIMAL(18,2) NOT NULL,
    interest_rate DECIMAL(5,4) NOT NULL,
    maturity_date DATE NOT NULL,
    conversion_cap DECIMAL(18,2),
    conversion_discount DECIMAL(5,4),
    status TEXT DEFAULT 'outstanding'
);

CREATE TABLE valuations (
    id TEXT PRIMARY KEY,
    date DATE NOT NULL,
    fmv_per_share DECIMAL(18,6) NOT NULL,
    provider TEXT,
    methodology TEXT,
    type TEXT NOT NULL
);

CREATE TABLE scenarios (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    parameters JSON NOT NULL,
    results JSON,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

### Data Flow

```
[ Equity Document (SAFE, grant, etc.) ]
       │
       │ 1. Upload or manual entry
       ▼
[ Equity Engine ]
       │
       │ 2. Parse terms, calculate vesting, model dilution
       ▼
[ Approval Router ]
       │
       │ 3. Board approval for grants, investor consent for SAFEs
       ▼
[ DuckDB on Parquet Storage ]
       │
       │ 4. Store equity event + audit trail
       ▼
[ MCP Server ]
       │
       │ 5. Expose as MCP tools for AI agents
       ▼
[ Evidence Export ]
       │
       │ 6. JSON/ZIP with source docs + audit trail
```

## Security & Data Compliance

- **Local-First:** Equity data stays on your machine. No cloud upload.
- **Zero Telemetry:** No usage data collected or transmitted.
- **No Cloud Dependency:** Works fully offline.
- **Data Ownership:** Parquet files are the single source of truth.
- **AI Boundary:** AI proposes equity actions. Code calculates. No AI-generated numbers.

## MCP Tools

- `captable.add_stakeholder` — add founder/investor/employee/advisor
- `captable.issue_grant` — issue equity grant with vesting schedule
- `captable.add_safe` — record SAFE investment
- `captable.add_note` — record convertible note
- `captable.track_valuation` — record 409A valuation
- `captable.model_scenario` — run dilution scenario
- `captable.waterfall` — run exit waterfall analysis
- `captable.report` — generate ownership summary
- `captable.export` — export cap table (PDF/Excel/CSV)
- `captable.lineage` — query equity event lineage

## Skills

- `yoraito-captable.md` — teaches AI agent the cap table workflow: add stakeholder → issue grant → model scenario → report → export

## Development Roadmap

### Phase 1: Core
- [ ] Data model + DuckDB schema
- [ ] Stakeholder management
- [ ] Share class management
- [ ] Equity grant issuance with vesting

### Phase 2: Equity Instruments
- [ ] SAFE tracking and conversion modeling
- [ ] Convertible note tracking
- [ ] Dilution modeling (what-if scenarios)
- [ ] Waterfall analysis

### Phase 3: Valuation & Reporting
- [ ] 409A valuation tracking
- [ ] Investor reporting (ownership summary, exports)
- [ ] Compensation benchmarks
- [ ] Data room (document sharing)

### Phase 4: Polish & Launch
- [ ] Evidence export (JSON/ZIP)
- [ ] MCP server + skills
- [ ] Web UI (React + Tailwind)
- [ ] README + documentation
- [ ] Demo video
- [ ] Blog post
- [ ] Publish to GitHub + npm

## Success Metrics
- 500 GitHub stars in first month
- 50 active users (startups using it for real cap tables)
- 5 blog posts / demo videos / community mentions

## What We're NOT Building
- No 409A valuation service (use existing providers)
- No legal document generation (use existing tools)
- No payment processing
- No ERP integration (that's yoraito-erp's job)
- No AI that calculates numbers (AI proposes, code executes)
- No real-time collaboration (single-user first, multi-tenant in v2)
- No mobile app (responsive web first)
- No e-signing (use existing e-sign tools)
- No tax filing (use existing tax tools)
