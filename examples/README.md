# Sample files

A made-up company, Birchway Labs, and a second one, Northwind Robotics, to try every part of yoraito-captable without
real data. The demo video uses these files in this order. `tests/test_examples.py` runs each one through the same
checks, so they keep working as the app changes.

| File | What to do with it | What you should see |
|---|---|---|
| `Birchway Labs cap table (with two mistakes).xlsx` | **Import**, then **Preview** | 2 errors, nothing saved: Stock row 3 has a quantity of 3,500,000.5, and Grants row 2 names "Mira Patell", who is not a stakeholder |
| `Birchway Labs cap table.xlsx` | **Import**, **Preview**, then **Import** | 3 classes, 9 stakeholders, the 2025 Stock Plan, a 409A, the Series Seed round, 4 stock issuances, 3 option grants, a SAFE and a note. 10,500,000 shares outstanding, 10,620,000 fully diluted (10,855,552 with the SAFE and the note counted as converted) |
| `November grants.csv` | In a draft: **Paste from a spreadsheet** (or `yoraito-captable draft load`) | Two option grants. After a 409A of $0.45 on 2026-11-01, **Check for errors** stops Mira's $0.20 price |
| `Offer letter - Ana Ruiz.docx` | In a draft: **Upload agreement** (add Ana Ruiz as a stakeholder first) | Holder, type, 30,000 shares, $0.45, grant, approval and expiry dates and vesting, each with the sentence it came from. The class is the company's only options class |
| `Board consent - November 2026 grants.pdf`, `Signed option agreement - Ana Ruiz.pdf` | **Approval** under Ana's grant, on her page | The files are kept with the grant in the data folder |
| `Northwind Robotics (OCF 1.2.0).zip` | In a new company: **Import**, Open Cap Table Format, **Preview**, then **Import** | 7 stakeholders, 2 classes, a plan, a 409A, 3 stock issuances, 3 grants, a SAFE and an exercise |

From the command line, with the company's id from `yoraito-captable company list`:

```
yoraito-captable import <company_id> "examples/Birchway Labs cap table.xlsx" --commit
yoraito-captable draft create <company_id> "November grants" --plan <plan_id>
yoraito-captable draft load <draft_id> "examples/November grants.csv"
yoraito-captable draft agreement <draft_id> "examples/Offer letter - Ana Ruiz.docx"
yoraito-captable draft check <draft_id>
yoraito-captable ocf import <other_company_id> "examples/Northwind Robotics (OCF 1.2.0).zip" --commit
```

The PDFs are one-page placeholders for signed documents. Reading a PDF agreement needs
`pip install yoraito-captable[documents]`; the .docx needs nothing extra.
