---
name: yoraito-captable
description: Work with the company's cap table kept on this computer - who holds what on a date, what needs doing, compliance, round and exit models, and proposing grants for a person to issue.
---

# yoraito-captable

Use the `captable_` tools for questions about a company's equity: ownership, grants and vesting, SAFEs and notes,
option pools, 409A valuations, compliance, a priced round or an exit.

## Workflow

1. `captable_list("companies")` gives the company ids.
2. `captable_tasks(company_id)` says what needs doing and gives the snapshot (latest 409A, fully diluted, plan use).
3. Who holds what: `captable_ownership(company_id, as_of_date)`; one person: `captable_stakeholder`.
4. Checks: `captable_health` (code checks, required first) and `captable_compliance` (ISO $100K, Rule 701, Form 3921).
5. Models change nothing: `captable_model_round` (price, conversions, pool top-up, before and after) and
   `captable_waterfall`.
6. Proposing grants: `captable_check_grants` shows errors and the impact without saving; `captable_create_draft`
   saves them as a draft. Only a person issues a draft, in the web app or with `yoraito-captable draft issue`.

## Rules

- Quote numbers from tool results with the company and the as-of date; do not compute them.
- Tools marked as writes change the cap table: say what will change and let the user confirm first.
- The tools never see more than the cap table; they do not send it anywhere.
