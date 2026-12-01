# yoraito-captable user guide

This guide follows the jobs people come to a cap table to do, in the order a company meets them. Each section says where
the job is in the web app and how to do it from the command line. The README lists every feature and command.

Start the web app with `yoraito-captable-web`; it opens on http://localhost:17844. Everything is kept in a data folder
on your computer (`~/.yoraito/captable`). Nothing is sent anywhere unless you use an AI model that runs elsewhere (section 11). The **As of**
date at the top of every page sets the date for every number on it.

## 1. Set up a company

The first page asks for the company's name, incorporation date and jurisdiction. Only US companies are supported for now: the compliance checks (409A, ISO limits, Rule 701, Form 3921) and the amounts in US dollars follow US rules. The dashboard then shows a setup
checklist, in this order:

1. **Share classes.** "Add Common and Options" covers most companies. Add a preferred class when you raise a priced
   round; its original issue price, preference multiple and conversion ratio drive the cap table and the exit waterfall.
2. **Stakeholders.** Add the founders first, then investors, employees and advisors. Names must be unique.
3. **What they hold.** Use "Issue stock" for founder stock and preferred bought in a round, with the price paid and the
   certificate number. Grants, SAFEs and notes are on the same Securities page.
4. **The equity plan** (option pool), with its authorized shares. Grants drawn from it cannot exceed what it has left.
5. **The latest 409A valuation.** Option grants need one on or before their grant date.
6. **No required fixes** in the health checks.

Steps 4 and 5 are optional until the company has options.

**Already have a cap table?** Download the template from **Import**, fill one sheet per kind of record (rows refer to
each other by name), and preview it. The preview lists every problem by sheet and row and saves nothing; **Import**
saves everything at once, or nothing. A cap table kept in another tool comes in as an Open Cap Table Format (OCF) export,
on the same page.

```
yoraito-captable import-template cap-table.xlsx
yoraito-captable import <company_id> cap-table.xlsx            # preview
yoraito-captable import <company_id> cap-table.xlsx --commit
yoraito-captable ocf import <company_id> from-carta.ocf.zip --commit
```

## 2. The daily look

The **Dashboard** has two parts:

- **Tasks:** what needs doing, most urgent first. For example: a 409A that is stale or older than the last round,
  grants without a board approval date, grants the holder has not accepted, required health fixes, ISOs over the $100K
  limit, Rule 701 limits, Form 3921 in January, a plan nearly used up, and drafts in progress. Each task links to where
  you fix it.
- **Snapshot:** the latest 409A and its age, fully diluted shares, how much of the plan is used, stakeholders and the
  amount raised. Each number links to its detail.

**Go to…** (Ctrl+K) jumps to any page or any person by name.

## 3. Look at the cap table

**Cap table** has two views:

- **By class:** authorized, outstanding and fully diluted shares with their percentages, and cash raised. Options per
  plan, the available pool and SAFEs and notes as converted are listed below the classes.
- **By stakeholder:** each holder with chips for what they hold, outstanding and fully diluted shares, and vested.

The two counts work like this:
- **Outstanding** counts shares issued on the as-of date.
- **Fully diluted** adds options, unvested RSUs, and SAFEs and notes as if they converted, and counts preferred at its
  conversion ratio.

SAFEs and notes are contracts for future shares. Fully diluted counts them as converted, and the list under the cap table says how sure each one's shares are: **Fixed %** (a post-money SAFE owns amount / cap of the company), **Estimate** (a pre-money cap over today's shares; the final count depends on the round) or **Not counted** (no cap: it converts at the next round's price). Whether a SAFE is a liability or equity in the accounts is for the company's accountant (ASC 480 and ASC 815-40); the cap table does not decide it.

Tick "Count the available pool" to include the unissued plan shares. Change the **As of** date to see the cap table on
any past date.

**Export .xlsx** writes the view with formulas. **Export class totals** writes only the class sheet, for someone who
should not see each holder.

## 4. Issue equity

Grants are prepared in a **draft** and issued together:

1. **Issue equity → New draft**: name it and pick the plan.
2. Fill the grid. You can type rows, paste rows from a spreadsheet, or use **Upload agreement**. Upload reads a signed
   grant agreement (.docx, .txt, or .pdf with `pip install yoraito-captable[documents]`) and shows each value next to the
   words it came from. An AI model is asked only if you tick the box; names of existing stakeholders are replaced by
   labels first, and its values must quote the document.
3. **Check for errors.** Each row gets its errors and warnings, for example an exercise price below the 409A, an ISO to
   an advisor, or more shares than the pool has left. The **Impact** panel shows the plan's available shares, fully
   diluted shares and every holder's percentage, before and after. Nothing is saved by a check.
4. **Issue grants.** Every grant is issued, or none if a row has an error. The draft is then kept as the record of what
   was issued.

```
yoraito-captable draft create <company_id> "July hires" --plan <plan_id>
yoraito-captable draft load <draft_id> grants.csv
yoraito-captable draft agreement <draft_id> offer-letter.docx
yoraito-captable draft check <draft_id>
yoraito-captable draft issue <draft_id>
```

To record the board approval and the holder's acceptance, use **Approval** under the grant on the holder's page. Enter
the dates and attach the signed consent and agreement; the files are kept in your data folder.

## 5. When things happen to a grant or to shares

On a holder's page, under each grant:

- **Exercise:** vested options become shares at the exercise price. The quantity cannot be more than is vested and not
  yet exercised on that date.
- **Cancel:** what is left of the grant, for example the unvested part when someone leaves. Vesting stops on that
  date and the shares return to the plan.

On **Securities → Transactions**: transfers of issued stock to another holder, repurchases, and options that expired.
Every transaction is dated and checked against what was held on that date.

## 6. Correct a mistake

- **Edit** a holder (name, type, email), a class, a plan (raising its authorized shares tops up the pool), a round or a
  409A. Edits go through the same checks as adding.
- **Delete** a record entered by mistake. It is refused, with the reason, while anything refers to it.
- A grant or issuance with transactions is not deleted. Record a cancellation or a repurchase instead, so the history
  stays true.

**Activity** lists every change with what it was and whether it came from the web app, the command line or an AI client.

```
yoraito-captable edit plans <plan_id> --set authorized_shares=1500000
yoraito-captable delete issuances <issuance_id>
```

## 7. Employees and investors: statements

A holder's page shows each grant's vesting chart, vested and unvested shares, the cost to exercise and the spread at
the 409A. **Equity statement** opens the same information as one page to print to PDF and send, with the next 12
months of vesting. Nothing is hosted; you send the file.

```
yoraito-captable statement <company_id> <stakeholder_id> mira.html
```

## 8. The 409A

**Valuations** lists every 409A with its age. A valuation is due at 9 months and stale at 12 months, or after a priced
round. The latest 409A on or before a grant date is the lowest exercise price for an option, and the exercise price on
a new grant defaults to it.

## 9. Fundraising and exits

**Scenarios → Priced round:** enter the new money, the pre-money valuation and the pool you want after the round.

- SAFEs and notes convert at their cap or discount.
- The pool is topped up in the pre-money, so the top-up dilutes today's holders, not the new investor.
- The page shows the price per share, the new shares, the top-up, and each holder before and after.
- Save a scenario by name to come back to it; it is recalculated from the live cap table.

**Who dilutes.** Everyone dilutes equally, in proportion to what they hold, unless their terms protect them. Set a
holder's terms on their stakeholder page (**Terms → Edit terms**); the stakeholder list marks them **Protected**.

- **Pro-rata right:** they buy their fully diluted percentage of the round at the round price, out of the round, so
  the new investor gets that many fewer shares and puts in that much less.
- **Anti-dilution** (broad-based or narrow-based weighted average, or full ratchet) is usually a term of the preferred
  series, written in its charter: set it on the class (**Share classes, plans and rounds**, Anti-dilution), and
  every holder of the series gets it. It is tested series by series, against each series' own original issue price:
  a round priced below the Series A price but above the Seed price adjusts the Series A only. The series' shares
  then convert into more common. A holder's own anti-dilution term (a side letter) replaces the series' provision
  for that holder's shares. The round lists each series it adjusted, with its new conversion price.
- **Fixed percentage:** top-up shares keep them at that percentage, until the company has raised the amount you
  set (empty: no limit).
- **Lock-up date** and **where the terms come from** are shown on their page.

The round shows what applied under each protected holder's name. Untick **Apply holders' terms** to see everyone
diluted equally. Shares from anti-dilution and top-ups are issued on top of the round, so they dilute everyone else,
the new investor included.

```
yoraito-captable terms <company_id> <stakeholder_id> --pro-rata --anti-dilution broad_weighted_average --note "Seed SPA s.4"
yoraito-captable round-model <company_id> --investment 2000000 --pre-money 8000000 --pool 10 --no-terms
```

**Scenarios → Exit waterfall:** enter an exit value to see who gets what, today or after the round. Preferred takes its
preference or converts, whichever pays more, and options are paid net of their exercise price.

```
yoraito-captable round-model <company_id> --investment 2000000 --pre-money 8000000 --pool 10 --exit 50000000
```

## 10. Compliance and reports

- **Compliance:** ISOs over the $100,000 yearly limit (the excess is NSO), Rule 701's 12-month totals, the 409A, and
  each year's ISO exercises for Form 3921, with a download. These are checks to act on, not legal or tax advice.
- **Health checks:**
  - required fixes, recommended fixes and notes;
  - integrity checks for data that did not go through the app's checks, such as duplicate names, records pointing at
    missing holders, and transactions taking more than was held;
  - optional notes from your AI model, which sees labels instead of names.
- **Reports:**
  - the cap table, securities ledger, vesting schedule and stakeholders, as Excel files on any date;
  - ASC 718 stock compensation expense by period, with each grant's fair value inputs for your auditors;
  - the whole cap table as OCF, for another tool.

## 11. Yoraito AI: ask in your own words

**Ask AI** (Ctrl+J), on every page, opens Yoraito AI beside the page. You can also type in the ask bar on the
dashboard, use **Ask about** on a holder's page, or **Ask AI to explain this round** after modelling a round.

- Ask what you would ask a person who knows the cap table: who owns the most, what has Mira vested and what would it
  cost her to exercise, what needs doing, what the founders keep after a $5M round at $25M, who gets what in a $120M
  exit.
- Under each answer, **Looked at** lists what it read, with links to the same pages. A green line says every number in
  the answer is in that data; an amber line lists any number that is not (for example a total it added up itself), so
  you know what to check.
- Ask for grants ("Grant Ana Ruiz 30,000 ISOs") and it proposes them, checked like a draft: errors such as a stale
  409A, warnings, and the pool and fully diluted shares before and after. Nothing is saved. **Apply** puts them in a
  new draft; you check and issue it as any other.
- It needs a model. Ollama on your computer is found by itself, and then nothing leaves it. With a model elsewhere,
  stakeholder names are sent as labels and put back on your screen. The top of the panel says which model is in use.

The **AI notes** on Health checks and **Also ask the configured model** when reading an agreement use the same model.

## 12. AI clients (MCP)

`yoraito-captable-mcp` gives an AI client 30 `captable_` tools:
- to look up the cap table;
- to see what needs doing and run the checks;
- to model rounds and exits;
- to record changes, each marked as a write so the client asks you first;
- to propose grants as a draft that only a person can issue.

Every call is logged to `~/.yoraito/captable/mcp_tool_calls.jsonl`. Installed next to yoraito-mcp, the same tools join
its shared server. The README lists the tools.
