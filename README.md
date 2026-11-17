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

# Web app
yoraito-captable-web  # opens browser at localhost:17844

# MCP server
yoraito-captable-mcp
```

## Features

- **Stakeholder management** — founders, investors, employees, advisors, board members
- **Share classes** — common, preferred, options, warrants, RSUs, RSAs
- **Equity grants** — ISO, NSO, RSU, RSA, SAR with vesting schedules
- **Vesting calculator** — cliff, linear, milestone, custom schedules
- **SAFE tracking** — pre-money, post-money, cap, discount, MFN
- **Convertible notes** — principal, interest, maturity, conversion
- **409A valuations** — FMV tracking, compliance
- **Dilution modeling** — what-if scenarios, ownership changes
- **Exit waterfall** — proceeds distribution by share class
- **Ownership summary** — issued, vested, fully-diluted percentages
- **DuckDB storage** — local, no database setup
- **Web UI** — create companies, view ownership
- **MCP server** — 9 tools for AI agents
- **CLI** — full command-line interface
- **100% local** — no cloud, no data leaves your machine

## AI Integration

Works with any OpenAI-compatible endpoint (Ollama, OpenAI, Anthropic, etc.):
```bash
export YORAITO_AI_PROVIDER=ollama  # or openai, anthropic, auto
export YORAITO_AI_MODEL=llama3.2
```

## Architecture

- **Backend**: Python (FastAPI)
- **Vesting**: Custom Python (cliff, linear, milestone, custom)
- **Dilution**: Custom Python (ownership modeling, waterfall)
- **Database**: DuckDB (local, on Parquet files)
- **Frontend**: Single-page HTML/JS (no build step)
- **MCP Server**: Python (mcp library), stdio transport
- **AI**: OpenAI-compatible endpoints

## Open-Source Dependencies

- **Shoobx/pyocf** (MIT, Python) — Python bindings for OCF (Open Cap Table Format)
- **Open-Cap-Table-Coalition/Open-Cap-Format-OCF** (OCF standard) — data interchange standard
- **Open-Cap-Table-Coalition/ocx** (Apache-2.0, TypeScript) — OCF to Excel conversion

## Development

```bash
pip install -e ".[dev]"
pytest  # 21+ tests
```

## License

MIT License.
