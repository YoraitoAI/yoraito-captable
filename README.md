# yoraito-captable — Open-Source Cap Table Management

Like Carta but free. Track equity, vesting, SAFEs, dilution modeling, 409A valuations. Local-first, no per-stakeholder fees.

## Quick Start

```bash
# Install
pip install yoraito-captable

# Create company
yoraito-captable company create "Acme Inc" --date 2026-01-01

# Add stakeholder
yoraito-captable stakeholder add <company_id> "Founder A" --type founder

# Add share class
yoraito-captable share-class add <company_id> "Common" --type common

# Issue equity grant (4-year vesting, 1-year cliff)
yoraito-captable grant issue <company_id> <stakeholder_id> <share_class_id> 6000 --type rsa --date 2026-01-01

# View ownership
yoraito-captable ownership <company_id>

# Model dilution scenario
yoraito-captable scenario <company_id> "Series A" --investment 5000000 --pre-money 10000000 --option-pool 10

# Exit waterfall
yoraito-captable waterfall <company_id> 50000000

# Check vesting status
yoraito-captable vesting <grant_id> --date 2027-01-01

# SAFE
yoraito-captable safe add <company_id> <investor_id> 100000 --cap 5000000 --discount 0.2 --date 2026-06-01

# 409A Valuation
yoraito-captable valuation add <company_id> 1.50 --date 2026-06-01 --provider "Valuation Co"

# Web app
yoraito-captable-web  # opens browser at localhost:17844

# MCP server
yoraito-captable-mcp
```

## Features

- **Stakeholder management** — founders, investors, employees, advisors, board members
- **Share classes** — common, preferred, options, warrants, RSUs, RSAs
- **Equity grants** — ISO, NSO, RSU, RSA, SAR with vesting schedules (cliff, linear, milestone, custom)
- **Vesting calculator** — cliff, linear, milestone, custom schedules
- **SAFE tracking** — pre-money, post-money, cap, discount, MFN
- **Convertible notes** — principal, interest, maturity, conversion
- **409A valuations** — FMV tracking, compliance
- **Dilution modeling** — what-if scenarios, ownership changes
- **Exit waterfall** — proceeds distribution by share class
- **Ownership summary** — issued, vested, fully-diluted percentages
- **DuckDB storage** — local, no database setup (uses ~/.yoraito/captable/)
- **Web UI** — create companies, view ownership
- **MCP server** — 13 tools for AI agents
- **CLI** — full command-line interface
- **AI integration** — grant suggestions, compliance checks, anomaly detection, scenario explanations
- **BYOAI** — OpenAI, Anthropic, Ollama, any OpenAI-compatible endpoint
- **100% local** — no cloud, no data leaves your machine

## AI Integration

Works with any OpenAI-compatible endpoint (Ollama, OpenAI, Anthropic, etc.):
```bash
export YORAITO_AI_PROVIDER=ollama  # or openai, anthropic, auto
export YORAITO_AI_MODEL=llama3.2   # or gpt-4o, claude-sonnet-4-20250514
export YORAITO_AI_BASE_URL=http://localhost:11434/v1
```

AI proposes, code executes. AI never calculates numbers.

## AI Boundary (Non-Negotiable)

- AI proposes equity actions. Code calculates. No AI-generated numbers.
- No AI-generated numbers. Every number comes from code.
- Human approval for writes.
- Evidence trail for every action.

## Open-Source Dependencies

- **yoraito-core** — shared paths, money handling, DuckDB storage patterns
- **Shoobx/pyocf** (MIT, Python) — Python bindings for OCF (Open Cap Table Format)
- **Open-Cap-Table-Coalition/Open-Cap-Format-OCF** (OCF standard) — data interchange standard
- **Open-Cap-Table-Coalition/ocx** (Apache-2.0, TypeScript) — OCF to Excel conversion
- **captableinc/captable** (AGPL-3.0, TypeScript) — Study only (AGPL, cannot fork)

## Architecture

- **Backend**: Python (FastAPI)
- **Vesting**: Custom Python (cliff, linear, milestone, custom)
- **Dilution**: Custom Python (ownership modeling, waterfall)
- **Database**: DuckDB (local, on Parquet files)
- **Frontend**: Single-page HTML/JS (no build step)
- **MCP Server**: Python (mcp library), stdio transport
- **AI**: OpenAI-compatible endpoints

## Development

```bash
pip install -e ".[dev,ai]"
pytest  # 25+ tests
```

## License

MIT License.
