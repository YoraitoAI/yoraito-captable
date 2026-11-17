---
name: yoraito-captable
description: Manage cap tables, equity grants, SAFEs, dilution modeling, and 409A valuations. Use when tracking ownership, modeling funding rounds, or running exit waterfalls.
---

# yoraito-captable Skill

## When to Use

- User wants to manage a cap table
- User needs to track equity grants, vesting, SAFEs
- User wants to model dilution scenarios
- User needs exit waterfall analysis
- User wants ownership summaries

## Available MCP Tools

### captable_create_company
Create a new company.

### captable_add_stakeholder
Add a stakeholder (founder, investor, employee, advisor, board).

### captable_add_share_class
Add a share class (common, preferred, option, warrant, rsu, rsa).

### captable_issue_grant
Issue an equity grant with vesting schedule.

### captable_add_safe
Record a SAFE investment.

### captable_track_valuation
Record a 409A valuation.

### captable_ownership
Get ownership summary for a company.

### captable_scenario
Model a dilution scenario.

### captable_waterfall
Run exit waterfall analysis.

### captable_suggest_grant
AI suggests an equity grant size.

### captable_check_compliance
AI checks 409A and ASC 718 compliance.

### captable_detect_anomalies
AI detects unusual patterns in the cap table.

### captable_explain_scenario
AI explains a dilution scenario in plain English.

## Workflow

1. **Create company**: `captable_create_company(name="Acme Inc")`
2. **Add stakeholders**: `captable_add_stakeholder(company_id, name, type)`
3. **Add share classes**: `captable_add_share_class(company_id, name, type)`
4. **Issue grants**: `captable_issue_grant(company_id, stakeholder_id, share_class_id, quantity)`
5. **Track valuations**: `captable_track_valuation(company_id, fmv_per_share)`
6. **Check ownership**: `captable_ownership(company_id)`
7. **Model scenarios**: `captable_scenario(company_id, name, investment, pre_money)`
8. **Exit waterfall**: `captable_waterfall(company_id, exit_price)`

## AI Boundary

- AI proposes, code executes. AI never calculates numbers.
- No AI-generated numbers. Every number comes from code.
- Human approval for writes.
- Evidence trail for every action.
