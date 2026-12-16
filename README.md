# yoraito-captable — Open-Source Cap Table Management

Like Carta but free. Track equity, vesting, SAFEs, dilution modeling, 409A valuations. Local-first, no per-stakeholder fees.

**Status: alpha.** Check every ownership, vesting and compliance output against the signed documents before relying on it.

**New here?** [docs/USER_GUIDE.md](docs/USER_GUIDE.md) walks through setting up a company, issuing equity, statements, fundraising, compliance and reports, in the web app and on the command line.

## Quick Start

```bash
# Install (not on PyPI; yoraito-core comes from its public GitHub repo)
uv tool install git+https://github.com/YoraitoAI/yoraito-captable

# Create company
yoraito-captable company create "Acme Inc" --date 2026-01-01

# Add stakeholder
yoraito-captable stakeholder add <company_id> "Founder A" --type founder

# Add share class
yoraito-captable share-class add <company_id> "Common" --type common

# Issue equity grant (4-year vesting, 1-year cliff)
yoraito-captable grant issue <company_id> <stakeholder_id> <share_class_id> 6000 --type rsa --date 2026-01-01

# Founder stock, an option pool, and a grant drawn from it
yoraito-captable issuance add <company_id> <stakeholder_id> <common_class_id> 8000000 --price 0.0001 --date 2026-01-01 --certificate CS-1
yoraito-captable plan add <company_id> "2026 Plan" 1000000 --share-class <common_class_id>
yoraito-captable grant issue <company_id> <stakeholder_id> <option_class_id> 48000 --type iso --price 0.10 --plan <plan_id>

# A priced round and its preferred stock (price and date default to the round's)
yoraito-captable round add <company_id> "Series A" --date 2026-06-01 --price 1.00 --share-class <series_a_class_id>
yoraito-captable issuance add <company_id> <investor_id> <series_a_class_id> 2000000 --round <round_id>

# Transactions: each is dated and checked against what is vested or held on that date
yoraito-captable exercise <grant_id> 10000 --date 2027-02-01
yoraito-captable cancel <grant_id> --date 2027-06-30            # everything left; --expire for lapsed options
yoraito-captable repurchase <issuance_or_rsa_grant_id> 1000000 --price 0.0001
yoraito-captable transfer <issuance_id> <to_stakeholder_id> 500000 --date 2027-03-01

# Load an existing cap table: one workbook, a sheet per kind of record, rows refer to each other by name.
# Previews unless --commit; nothing is saved unless every row passes.
yoraito-captable import-template cap-table.xlsx
yoraito-captable import <company_id> cap-table.xlsx
yoraito-captable import <company_id> cap-table.xlsx --commit

# ASC 718 stock compensation expense by month, quarter or year (volatility and risk-free rate are inputs)
yoraito-captable asc718 <company_id> --from 2026-01-01 --to 2026-12-31 --volatility 0.6 --rate 0.04 --file asc718-2026.xlsx

# A holder's equity statement (HTML, print to PDF), and a grant's approval and acceptance with the signed documents
yoraito-captable statement <company_id> <stakeholder_id> ana-ruiz.html
yoraito-captable approve <grant_id> --board-date 2026-01-20 --accepted 2026-01-25 --agreement signed.pdf

# Reports as .xlsx on any date: captable, ledger (every security and transaction), vesting (every vesting date), stakeholders
yoraito-captable report <company_id> ledger ledger.xlsx --date 2026-12-31

# Model a priced round on the live cap table (SAFEs and notes convert, pool topped up in the pre-money), and an exit after it
yoraito-captable round-model <company_id> --investment 2000000 --pre-money 8000000 --pool 10 --exit 50000000

# Compliance: ISO $100K limit, Rule 701, 409A age, Form 3921 data
yoraito-captable compliance <company_id>
yoraito-captable form3921 <company_id> 2026 form-3921-2026.xlsx

# Open Cap Table Format 1.2.0: move a cap table between tools (import previews unless --commit)
yoraito-captable ocf export <company_id> cap.ocf.zip
yoraito-captable ocf import <company_id> cap.ocf.zip --commit

# Correct a mistake: edit a holder, class, plan (e.g. top up the pool), round or 409A; delete what was entered by mistake
yoraito-captable edit plans <plan_id> --set authorized_shares=1500000
yoraito-captable delete issuances <issuance_id>

# Issue grants in a draft: load a CSV (names or ids), check it (errors, warnings, before/after), issue all or none
yoraito-captable draft create <company_id> "July hires" --plan <plan_id>
yoraito-captable draft load <draft_id> grants.csv
yoraito-captable draft check <draft_id>
yoraito-captable draft issue <draft_id>
# Read a grant agreement (.docx, .txt; .pdf with pip install yoraito-captable[documents]) into a draft; --ai also asks the model
yoraito-captable draft agreement <draft_id> offer-letter.docx

# View ownership (on a date; --include-pool adds the available pool to fully diluted)
yoraito-captable ownership <company_id>
yoraito-captable ownership <company_id> --date 2027-01-01 --include-pool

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

# List and show what is recorded (every add prints the new id)
yoraito-captable company list
yoraito-captable stakeholder list <company_id>          # also share-class, grant, safe, note, valuation; --json for rows
yoraito-captable company show <company_id>
yoraito-captable grant show <grant_id> --date 2027-01-01

# Web app
yoraito-captable-web  # opens browser at localhost:17844

# MCP server
yoraito-captable-mcp
```

To try it without real data, `examples/` has a made-up company's cap table workbook (and one with two mistakes for the
import preview to catch), grants as CSV, an offer letter to read into a draft, signed PDFs to attach and an OCF package
from another tool. `examples/README.md` says what to do with each file and what you should see.

## Features

- **Stakeholder management** — founders, investors, employees, advisors, board members
- **Share classes** — common, preferred, options, warrants, RSUs, RSAs
- **Equity grants** — ISO, NSO, RSU, RSA, SAR with vesting schedules (cliff, linear, milestone, custom)
- **Vesting calculator** — cliff, linear, milestone, custom schedules
- **SAFE tracking** — pre-money and post-money, cap, discount; converted at their own terms (the MFN flag is stored, not applied)
- **Convertible notes** — principal plus simple interest from the issue date, cap, discount
- **409A valuations** — FMV tracking; option grants checked against them
- **Round modeling** — a priced round on the live cap table:
  - SAFEs and notes convert at their cap or discount;
  - the pool is topped up to a % of post-money;
  - everything is solved in the pre-money;
  - each holder is shown before and after, plus the waterfall after the round.

  This is on the Scenarios page, with saved scenarios, `round-model` and MCP `captable_model_round`.
- **Dilution modeling** — priced rounds with the new option pool in the pre-money
- **Exit waterfall** — non-participating liquidation preferences (pari passu), conversion when it pays more, options net of exercise price
- **Ownership summary** — issued and fully diluted shares, vested shares, on any date (grants, issuances and transactions after it are left out)
- **Stock issuances and rounds** — shares issued outright with the price paid and certificate number, grouped by priced round
- **Equity plans** — the option pool: authorized, granted, exercised, returned and available; grants cannot draw more than is left
- **Transactions** — exercise, cancel, expire, repurchase and transfer, each dated; cancelling stops vesting and returns plan shares to the pool
- **Compliance trackers** (US):
  - ISO $100,000 yearly limit, per person, year and grant;
  - Rule 701 largest 12-month total, against $1M, 15% of shares outstanding and the $10M disclosure threshold;
  - 409A age;
  - Form 3921 data for each year's ISO exercises.

  These are on the Compliance page, the dashboard tasks, the CLI and MCP. They are checks to act on, not legal advice.
- **Compliance and anomaly checks** — done by code: options without a current 409A or below FMV, ISOs to non-employees, missing board approvals, expired grants still active, SAFEs without terms
- **DuckDB storage** — local, no database setup (`~/.yoraito/captable/data.duckdb`); one process writes at a time
- **Web UI** (`yoraito-captable-web`, localhost only):
  - **Setup checklist** for a new company, in the order Carta's onboarding follows: share classes (Common and Options in one click), stakeholders, what they hold (or import a spreadsheet), plan, 409A, and a health check with no required fixes. Each step opens the form it needs.
  - **Dashboard:** tasks (409A missing, due or stale; grants without board approval; required fixes; a plan nearly used up) and a snapshot (FMV and its age, fully diluted, plan use, stakeholders, raised).
  - **Cap table** by class and by stakeholder on any date, optionally with the available pool, and an Excel export with formulas.
  - **Stakeholder pages** with vesting, cost to exercise and transactions.
  - **Forms** for every record: grants, stock, SAFEs, notes, exercises, transfers, valuations, classes, plans and rounds. They go through the same checks as the CLI.
  - **Health checks** split into required and recommended. Integrity checks catch data saved before every write was checked: duplicate names, records pointing at missing holders, classes or plans, and transactions taking more than was held.
  - **Go to (Ctrl+K)** jumps to any page or person. The cap table can also be exported as class totals only.
  - **Import** of the workbook template, with a preview listing errors by sheet and row. OCF export and import are on the same page.
  - **Issue equity** in drafts:
    - a grid you can paste a spreadsheet into;
    - Check for errors, per row;
    - an impact panel: plan available, fully diluted, and each holder's % before and after;
    - Issue, which issues every grant or none.
  - **Change log.**
  - **Corrections:**
    - Edit holders, classes, plans (including topping up the pool), rounds and 409As, through the same checks as adding them.
    - Delete a record entered by mistake. This is refused, with the reason, while anything refers to it; issued securities with transactions are corrected with a cancellation or repurchase instead.
    - Every edit and delete is in the change log.
  - **Equity statements** per holder: holdings, vesting, cost to exercise, spread at the 409A, the next 12 months of vesting. An HTML page to print or send; nothing is hosted.
  - **Approval and acceptance** per grant: board date and consent, acceptance date and signed agreement, kept in the local data folder. Grants not yet accepted are a dashboard task, and acceptances travel through OCF.
  - **Reports:** the cap table, securities ledger, vesting schedule and stakeholders, as .xlsx on any date.
  - **ASC 718 expense** on the Reports page:
    - fair value at grant: Black-Scholes with the simplified-method term for options; FMV for RSUs and restricted stock;
    - straight line over vesting, never below the vested share;
    - forfeitures only on unvested shares;
    - by period, with an .xlsx of each grant's inputs.
  - Light and dark themes, and nothing loaded from the internet.
- **MCP server** — 30 `captable_` tools for AI agents (listed under "MCP tools" below); tools that change the cap table are marked as writes
- **CLI** — full command-line interface
- **Yoraito AI in the web app** (optional) — ask about the cap table in your own words, from any page (Ask AI, Ctrl+J), the dashboard's ask bar, "Ask about" on a holder's page or "Ask AI to explain this round" on Scenarios:
  - it answers through the app's own calculations (the cap table on a date, a holder's grants, tasks, health and compliance checks, a round, an exit), and lists what it read with links to those pages;
  - every number in an answer is checked against what it read, and any that is not there is shown;
  - asked for grants, it proposes them checked (errors, warnings, the pool and fully diluted shares before and after) and saves nothing; **Apply** puts them in a new draft, which you issue as any other;
  - it runs on Ollama on your computer by itself; with a model elsewhere, names are sent as labels.
- **AI notes** (optional) — grant-size proposals, extra compliance and anomaly notes, scenario explanations
- **BYOAI** — OpenAI, Anthropic, Ollama, any OpenAI-compatible endpoint
- **Local data** — the cap table stays on your machine. The optional AI notes send it to the model you configure, with stakeholder names and emails replaced by labels; with Ollama nothing leaves the machine

## Money

- **Calculated in Decimal where it decides an answer.** SAFE and note conversion prices and shares, note interest, and waterfall payouts are computed in Decimal. Shares are rounded down only at the end, and payouts are whole cents that add up to the amount paid out.
- **Amounts are checked.** SAFE amounts, caps, note principal and pre-money valuations are read through yoraito-core's money parsing and kept to 4 decimal places. NaN, infinity and amounts of $100 billion or more are refused, and so is NaN or infinity anywhere else.
- **Storage.** Amounts are stored as DOUBLE, which holds 4 decimal places exactly below $100 billion, and are read back through their shortest text form.

## MCP tools

Run `yoraito-captable-mcp` for a stdio MCP server of its own. Its instructions carry the Yoraito AI boundary, and every call is logged to `~/.yoraito/captable/mcp_tool_calls.jsonl` (yoraito-core's hash-chained tool log).

Installed next to **yoraito-mcp**, the same tools join its shared server through the `yoraito.mcp_packs` entry point (`captable`), with the workflow as the `yoraito-captable` skill.

| Group | Tools | Writes? |
|---|---|---|
| Look up | `captable_list`, `captable_ownership`, `captable_stakeholder`, `captable_changes`, `captable_export_ocf` | no |
| What needs doing | `captable_tasks`, `captable_health`, `captable_compliance`, `captable_check_compliance`, `captable_detect_anomalies` | no |
| Model | `captable_model_round`, `captable_waterfall`, `captable_scenario`, `captable_explain_scenario`, `captable_asc718`, `captable_suggest_grant`, `captable_check_grants` | no |
| Record | `captable_create_company`, `captable_add_stakeholder`, `captable_add_share_class`, `captable_add_plan`, `captable_add_round`, `captable_issue_shares`, `captable_issue_grant`, `captable_add_safe`, `captable_add_note`, `captable_track_valuation`, `captable_record_transaction`, `captable_record_acceptance` | yes |
| Propose grants | `captable_create_draft` (a draft only; a person issues it) | yes |

## Share class terms

- **Conversion ratio** is applied: fully diluted counts preferred stock as the common it converts into (shares x ratio), and so does the exit waterfall when preferred converts.
- **Anti-dilution and dividend rate** are stored with the class but not applied yet: no ratchet or weighted-average adjustment, and no accrued dividends in the waterfall.

## AI Integration

In the web or desktop app, open **AI settings** in the sidebar to choose a provider: local Ollama, OpenAI / OpenAI-compatible or Anthropic, with an optional model and API key. Settings are saved only on this computer (`ai-settings.json`); the API key is never shown again. AI stays off until you select a provider (or a local Ollama is found in Auto mode).

For the CLI/MCP, environment variables also work:
```bash
export YORAITO_AI_PROVIDER=ollama  # or openai, anthropic, auto
export YORAITO_AI_MODEL=llama3.2   # or gpt-4o, claude-sonnet-4-20250514
export YORAITO_AI_BASE_URL=http://localhost:11434/v1
```

With nothing set, a running Ollama is found by itself and its first model is used; set `YORAITO_AI_MODEL` to choose
one (Yoraito AI was tried with `qwen3.5:4b`, about 10 seconds an answer on a laptop GPU). Ollama is called through its
own API, so it needs no extra package; `YORAITO_AI_CONTEXT` sets its context window (default 16384 tokens). All
providers use plain HTTP, so the packaged app needs no extra SDK packages. `GET /api/assistant` says which model is in
use, never the key; `GET /api/ai/settings` and `POST /api/ai/settings` read and save the local settings.

## AI boundary

- **Code calculates.** Ownership, conversions, dilution, waterfalls and the compliance and anomaly findings come from code. The model adds notes on top and is told not to compute numbers.
- **Yoraito AI answers from tools and is checked.** In the web app's assistant the model has no data of its own: it calls the app's calculations, the answer lists each one it used, and every number it writes is compared with what they returned (a number written rounded, such as 46% for 46.06%, counts; a sum it worked out does not, and is shown as not in the data).
- **AI proposes; nothing changes until a person applies it** (the rule of Yoraito's AI layer). Yoraito AI's grant proposals are checked in a rolled-back transaction and saved only when the person clicks Apply, through the web app's normal draft endpoints; the draft is then issued by the person.
- **A grant-size suggestion is an AI proposal**, returned marked as one ("AI proposal", with a note to review it), and never recorded by itself.
- **Agreements are read by rules first.** Uploading an agreement to a draft finds the holder, type, shares, prices, dates and vesting, each with the words they came from. A model is asked only when the person ticks the box. Names of known stakeholders are replaced by labels before the text is sent, but other names in the document are sent as written, and the page says so. A value the model gives is kept only if the text it quotes is in the document word for word, and it is marked "AI proposal". Nothing is issued until the draft is.
- **No names or emails reach the model.** Stakeholders are sent as "Stakeholder 1 (employee)" and the names are put back locally. A cap table too large for one request is refused, not cut short.
- **Failures are said.** With no model configured, or a model error, the code's findings are still returned with `ai_error` explaining why there are no notes.
- **Writes are marked.** MCP tools that change the cap table carry write annotations, so AI clients ask the user before calling them. The CLI and web app act on the user's own commands.
- **Writes are checked.** The CLI, MCP and the web app (company create, with more forms to come) refuse a grant, SAFE or note whose stakeholder or share class is not in the same company, a duplicate name (company, stakeholder or share class, ignoring case and spaces), a date not written as YYYY-MM-DD, and a quantity or amount of zero or less. The refusal says why.
- **Writes are logged.** Every write is kept in a change log with what was written, when, and whether it came from the CLI, the web app or MCP (`yoraito-captable changes <company_id>`, `GET /api/changes/<company_id>`, MCP `captable_changes`).

## Open-Source Dependencies

- **yoraito-core** — shared paths (the data folder)

Considered, not used yet: Shoobx/pyocf and the Open Cap Table Format (OCF) for import and export, and OCF's ocx for Excel export. captableinc/captable (AGPL-3.0) is for study only.

## Architecture

- **Backend**: Python (FastAPI)
- **Vesting**: Custom Python (cliff, linear, milestone, custom)
- **Dilution**: Custom Python (ownership modeling, waterfall)
- **Database**: DuckDB (one local file)
- **Frontend**: Single-page HTML/JS (no build step)
- **MCP Server**: Python (mcp library), stdio transport
- **AI**: OpenAI-compatible endpoints

## Open Cap Table Format

`ocf.py` writes and reads OCF 1.2.0. Every record and transaction is exported; transfers, repurchases and cancellations of part of a stock security issue balance and resulting securities, as OCF requires. A package written here reads back to the same cap table, which `tests/test_ocf.py` checks.

To validate against the official schema, check out the OCF repository at tag v1.2.0 and run `OCF_SCHEMA_DIR=<repo>/schema pytest tests/test_ocf.py`.

**What does not carry over:**
- **Rounds:** OCF 1.2.0 has no financing object, so issuances keep their round only as a comment.
- **Fields stored as comments:** a vesting start other than the grant date, and a note's maturity date, travel as `yoraito:` comments.
- **Imports from other tools:** a transaction type this tool does not model (warrants, stock conversions, retractions, vesting events) stops the import with its name. Acceptances and authorized-share changes are counted and skipped.

## Development

```bash
uv sync --extra ai       # yoraito-core comes from GitHub (pinned in uv.lock); you need access to YoraitoAI
uv run pytest            # each test uses its own YORAITO_HOME
```

## MCP server in the desktop install

The Windows installer also ships `yoraito-captable-mcp.exe` at
`%LOCALAPPDATA%\Programs\Yoraito Cap Table\resources\mcp\yoraito-captable-mcp.exe`. The release page carries the same
binary and its SHA-256. Add it as a local stdio MCP server.

It reads and writes the same `~/.yoraito/captable` data as the app. The Claude suite serves the
same tools through `yoraito-mcp`; this standalone binary is for YoraitoWork, Cursor and other
MCP clients.

## License

AGPL-3.0-only.

## Yoraito Core

Pin `7f1ef75`. Move `storage.py` to `yoraito_core.storage` and `mcp_server.py` to `yoraito_core.mcp`. Keep the cap table maths and the CLI. See `yoraito-core/docs/ADOPTION.md` and `docs/GENERICITY.md`.
