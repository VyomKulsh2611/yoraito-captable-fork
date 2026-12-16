"""MCP server for yoraito-captable, and its pack for yoraito-mcp.

Run on its own (``yoraito-captable-mcp``), the server carries the Yoraito AI boundary as its instructions and logs
every tool call to ``~/.yoraito/captable/mcp_tool_calls.jsonl`` (yoraito-core's hash-chained ``ToolAudit``).
Installed next to yoraito-mcp, the same tools join its shared server through the ``yoraito.mcp_packs`` entry point
(``register``), with the workflow as the ``yoraito-captable`` skill.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations
from yoraito_core.mcp import ToolAudit, audited, server_instructions

from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant, SAFE, Valuation, StakeholderType, ShareClassType, GrantType, SAFEType
from yoraito_captable.vesting import calculate_vested
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.dilution import calculate_dilution, DilutionScenario, waterfall_analysis

WORKFLOW = """\
The company's cap table, kept on this computer: stakeholders, share classes, stock, option and RSU grants, SAFEs and
notes, plans (option pools), rounds, transactions and 409A valuations.
Start with captable_list("companies"), then captable_tasks for what needs doing and captable_ownership for who holds
what on a date. captable_health lists the checks done by code; captable_compliance the ISO, Rule 701 and Form 3921
trackers; captable_stakeholder one holder's grants, vesting and cost to exercise.
To propose grants, use captable_check_grants (nothing saved) or captable_create_draft (a draft a person reviews);
grants in a draft are issued only by a person, in the web app (Issue equity) or with `yoraito-captable draft issue`.
captable_model_round and captable_waterfall model a round and an exit without changing anything."""

from yoraito_captable import __version__  # noqa: E402

# The version goes in the server's hello, so a client (YoraitoWork, Claude Desktop) can tell which build it reached.
mcp = MCPServer(name="yoraito-captable", version=__version__,
                instructions=server_instructions("yoraito-captable: cap table management.", WORKFLOW))

# Writes change the cap table; AI clients use these hints to ask the user before calling one.
READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

# Every tool, for the standalone server and for yoraito-mcp's ``register``. The module-level functions stay plain, so
# Python callers (and tests) get CapTableError/ValueError; the servers get the audited copies.
TOOLS: list[tuple[Callable, ToolAnnotations]] = []
AUDIT = ToolAudit(Path(os.devnull))  # main() points it at the real log; nothing is written while imported


def tool(annotations: ToolAnnotations) -> Callable[[Callable], Callable]:
    def add(fn: Callable) -> Callable:
        TOOLS.append((fn, annotations))
        mcp.tool(name=fn.__name__, annotations=annotations)(audited(AUDIT, fn.__name__)(fn))
        return fn
    return add


def _write(action):
    """Run a service write with a store marked as MCP; a refused write raises with its reason."""
    from yoraito_captable import service
    store = CapTableStore(source="mcp")
    try:
        return action(service, store)
    finally:
        store.close()


@tool(WRITE)
def captable_create_company(name: str, incorporation_date: str = "", jurisdiction: str = "US") -> str:
    """Create a new company in the cap table. Names are unique. jurisdiction is "US", the only one supported for
    now (the compliance checks and amounts follow US rules); others are refused."""
    company = _write(lambda service, store: service.create_company(store, name, incorporation_date, jurisdiction))
    return json.dumps({"id": company.id, "name": company.name}, indent=2)


@tool(WRITE)
def captable_add_stakeholder(company_id: str, name: str, type: str = "employee", email: str = "") -> str:
    """Add a stakeholder (founder, investor, employee, advisor, board). Names are unique within a company."""
    sh = _write(lambda service, store: service.add_stakeholder(store, company_id, name, type, email))
    return json.dumps({"id": sh.id, "name": sh.name, "type": sh.type.value}, indent=2)


@tool(WRITE)
def captable_add_share_class(company_id: str, name: str, type: str = "common", par_value: float = 0.0001,
                             issue_price: float = 0.0, liquidation_pref: float = 1.0, conversion_ratio: float = 1.0,
                             authorized_shares: int = 0) -> str:
    """Add a share class (common, preferred, option, warrant, rsu, rsa). For preferred stock give the original
    issue_price per share, the liquidation_pref multiple and the conversion_ratio (common per preferred share); the exit
    waterfall pays shares x issue_price x multiple."""
    sc = _write(lambda service, store: service.add_share_class(store, company_id, name, type, par_value, issue_price,
                                                                 liquidation_pref, conversion_ratio, authorized_shares))
    return json.dumps({"id": sc.id, "name": sc.name, "type": sc.type.value}, indent=2)


@tool(WRITE)
def captable_issue_grant(company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                         grant_type: str = "iso", grant_date: str = "", exercise_price: float = 0.0,
                         vesting: str = "4y1c", cliff_months: int = 12, vesting_months: int = 48,
                         vesting_start: str = "", board_approval_date: str = "", expiration_date: str = "",
                         plan_id: str = "") -> str:
    """Issue an equity grant. vesting: "4y1c" (monthly over vesting_months after a cliff_months cliff),
    "4y" (monthly over vesting_months, no cliff), or "immediate"/"none" (fully vested when issued). The stakeholder and
    share class must belong to the company. plan_id draws the grant from an equity plan's pool, which must have
    enough shares left."""
    grant = _write(lambda service, store: service.issue_grant(store, company_id, stakeholder_id, share_class_id, quantity,
                                                                grant_type, grant_date, exercise_price, vesting, cliff_months,
                                                                vesting_months, vesting_start, board_approval_date, expiration_date,
                                                                plan_id))
    return json.dumps({"id": grant.id, "quantity": grant.quantity, "type": grant.grant_type.value,
                       "vesting_schedule_id": grant.vesting_schedule_id}, indent=2)


@tool(WRITE)
def captable_add_safe(company_id: str, investor_id: str, amount: float, cap: float = 0.0,
                      discount: float = 0.0, date: str = "", type: str = "post_money") -> str:
    """Record a SAFE investment. discount is a fraction (0.2 for 20%)."""
    safe = _write(lambda service, store: service.add_safe(store, company_id, investor_id, amount, cap if cap > 0 else None,
                                                            discount if discount > 0 else None, date, type))
    return json.dumps({"id": safe.id, "amount": safe.amount, "type": safe.type.value}, indent=2)


@tool(WRITE)
def captable_add_note(company_id: str, investor_id: str, principal: float, interest_rate: float = 0.0,
                      issue_date: str = "", maturity_date: str = "", cap: float = 0.0, discount: float = 0.0) -> str:
    """Record a convertible note. interest_rate is simple annual interest as a fraction (0.08 for 8%), accrued from
    issue_date (YYYY-MM-DD); cap and discount (a fraction) set its conversion price."""
    note = _write(lambda service, store: service.add_note(store, company_id, investor_id, principal, interest_rate, issue_date,
                                                            maturity_date, cap if cap > 0 else None, discount if discount > 0 else None))
    return json.dumps({"id": note.id, "principal": note.principal, "issue_date": note.issue_date}, indent=2)


@tool(WRITE)
def captable_track_valuation(company_id: str, fmv_per_share: float, date: str = "", provider: str = "",
                             methodology: str = "", shares_valued: int = 0, equity_value: float = 0.0) -> str:
    """Record a 409A valuation. shares_valued (the fully diluted shares the report valued) and equity_value (the value
    it concluded for all equity) are optional and tell an FMV change from a share count change."""
    val = _write(lambda service, store: service.add_valuation(store, company_id, fmv_per_share, date, provider, methodology,
                                                              shares_valued, equity_value))
    return json.dumps({"id": val.id, "fmv_per_share": val.fmv_per_share, "date": val.date,
                       "shares_valued": val.shares_valued, "equity_value": val.equity_value}, indent=2)


@tool(WRITE)
def captable_add_plan(company_id: str, name: str, authorized_shares: int, share_class_id: str = "",
                      board_approval_date: str = "") -> str:
    """Add an equity plan (option pool) with its authorized shares. Grants given its id as plan_id draw from it."""
    plan = _write(lambda service, store: service.add_plan(store, company_id, name, authorized_shares, share_class_id,
                                                            board_approval_date))
    return json.dumps({"id": plan.id, "name": plan.name, "authorized_shares": plan.authorized_shares}, indent=2)


@tool(WRITE)
def captable_add_round(company_id: str, name: str, close_date: str = "", price_per_share: float = 0.0,
                       pre_money: float = 0.0, share_class_id: str = "") -> str:
    """Add a priced financing round; issue its shares with captable_issue_shares and its round_id."""
    round_ = _write(lambda service, store: service.add_round(store, company_id, name, close_date, price_per_share, pre_money,
                                                               share_class_id))
    return json.dumps({"id": round_.id, "name": round_.name, "close_date": round_.close_date}, indent=2)


@tool(WRITE)
def captable_issue_shares(company_id: str, stakeholder_id: str, share_class_id: str, quantity: int,
                          price_per_share: float = 0.0, issue_date: str = "", certificate: str = "", round_id: str = "",
                          board_approval_date: str = "") -> str:
    """Issue stock outright (founder common, a round's preferred) with the price paid and certificate number. In a
    round, the price and date default to the round's."""
    issuance = _write(lambda service, store: service.issue_shares(store, company_id, stakeholder_id, share_class_id, quantity,
                                                                    price_per_share, issue_date, certificate, round_id,
                                                                    board_approval_date))
    return json.dumps({"id": issuance.id, "quantity": issuance.quantity, "price_per_share": issuance.price_per_share,
                       "issue_date": issuance.issue_date}, indent=2)


@tool(WRITE)
def captable_record_transaction(kind: str, security_id: str, quantity: int = 0, date: str = "",
                                price_per_share: float = 0.0, to_stakeholder_id: str = "", from_stakeholder_id: str = "",
                                note: str = "") -> str:
    """Record a change to a grant or stock issuance. kind: "exercise" (vested ISO/NSO options become shares),
    "cancel" (what is left of a grant, or issued shares; quantity 0 means all), "expire" (unexercised options),
    "repurchase" (restricted stock or issued shares, at price_per_share), "transfer" (issued shares to
    to_stakeholder_id). Quantities are checked against what is vested or held on the date."""
    kind = (kind or "").strip().lower()

    def run(service, store):
        if kind == "exercise":
            return service.exercise(store, security_id, quantity, date, note)
        if kind in ("cancel", "expire"):
            return service.cancel(store, security_id, quantity, date, note, kind == "expire", from_stakeholder_id)
        if kind == "repurchase":
            return service.repurchase(store, security_id, quantity, price_per_share, date, from_stakeholder_id, note)
        if kind == "transfer":
            return service.transfer(store, security_id, to_stakeholder_id, quantity, date, price_per_share,
                                    from_stakeholder_id, note)
        raise service.CapTableError(f"kind must be exercise, cancel, expire, repurchase or transfer, not {kind!r}")

    transaction = _write(run)
    return json.dumps({"id": transaction.id, "kind": transaction.kind.value, "security_id": transaction.security_id,
                       "quantity": transaction.quantity, "date": transaction.date}, indent=2)


@tool(READ)
def captable_check_grants(company_id: str, rows: list[dict], plan_id: str = "") -> str:
    """Check proposed grants without issuing them: each row (stakeholder or stakeholder_id, share_class or
    share_class_id, grant_type, quantity, exercise_price, grant_date, vesting, board_approval_date) gets its errors
    and warnings, and the result shows the plan pool and each holder's fully diluted % before and after. Nothing is
    saved; a person issues grants from a draft in the web app or the CLI."""
    from yoraito_captable import drafts, service
    store = CapTableStore(source="mcp")
    try:
        return json.dumps(drafts.check_rows(store, company_id, rows, plan_id), indent=2, default=str)
    except service.CapTableError as error:
        raise ValueError(str(error)) from None
    finally:
        store.close()


@tool(READ)
def captable_compliance(company_id: str, as_of_date: str = "") -> str:
    """Compliance trackers from the cap table: ISOs over the $100,000 yearly limit (by person, year and grant), the
    largest 12-month Rule 701 total against its limits, the 409A's age, and last year's ISO exercises for Form 3921."""
    from datetime import date
    from yoraito_captable.compliance import tracker
    from yoraito_captable.vesting import parse_date
    return json.dumps(tracker(_records(company_id), parse_date(as_of_date) if as_of_date else date.today()), indent=2, default=str)


@tool(READ)
def captable_model_round(company_id: str, investment: float, pre_money: float, pool_percent: float = 0.0,
                         exit_value: float = 0.0, as_of_date: str = "", apply_terms: bool = True) -> str:
    """Model a priced round on the live cap table: the price per share (SAFEs and notes converting at their cap or
    discount, and the pool topped up to pool_percent of the post-money shares, all in the pre-money), the new shares,
    each holder's fully diluted % before and after, and with exit_value the waterfall after the round. Holders dilute
    equally unless their terms protect them (pro rata, anti-dilution in a down round, a fixed percentage); each
    holder's protection lists what applied. apply_terms=false dilutes everyone equally. Nothing is saved."""
    from yoraito_captable.rounds import model_round, waterfall
    records = _records(company_id)
    result = model_round(records, investment, pre_money, pool_percent, as_of_date, apply_terms=apply_terms)
    if exit_value:
        result["waterfall"] = waterfall(records, exit_value, as_of_date, result)
    return json.dumps(result, indent=2, default=str)


@tool(WRITE)
def captable_set_holder_terms(company_id: str, stakeholder_id: str, pro_rata: bool | None = None,
                              anti_dilution: str | None = None, fixed_percentage: float | None = None,
                              fixed_until_raised: float | None = None, lock_up_until: str | None = None,
                              note: str | None = None) -> str:
    """Set what protects a stakeholder from dilution; fields left out keep their value. pro_rata: may buy their
    percentage of a new round. anti_dilution: none, broad_weighted_average, narrow_weighted_average or full_ratchet
    (applies in a down round). fixed_percentage: kept at this % of fully diluted by top-ups, until fixed_until_raised
    has been raised (0: no limit). lock_up_until: YYYY-MM-DD. note: where the terms come from."""
    from dataclasses import asdict
    terms = _write(lambda service, store: service.set_holder_terms(store, company_id, stakeholder_id, pro_rata, anti_dilution,
                                                                   fixed_percentage, fixed_until_raised, lock_up_until, note))
    return json.dumps({**asdict(terms), "protected": terms.protected}, indent=2, default=str)


@tool(READ)
def captable_asc718(company_id: str, start: str, end: str, period: str = "quarter", volatility: float = 0.6,
                    rate: float = 0.04, contractual_years: float = 10.0) -> str:
    """ASC 718 stock compensation expense from start to end (YYYY-MM-DD) by month, quarter or year: each grant's fair
    value at grant (Black-Scholes for options with the simplified-method term; FMV for RSUs and restricted stock),
    straight-line over vesting, forfeitures when they happen. volatility and rate are fractions (0.6, 0.04)."""
    from yoraito_captable.asc718 import expense
    return json.dumps(expense(_records(company_id), start, end, period, volatility, rate, contractual_years), indent=2, default=str)


@tool(READ)
def captable_list(what: str, company_id: str = "") -> str:
    """List records: what is companies, stakeholders, share-classes, grants, safes, notes, valuations, plans (with
    pool usage), rounds, issuances or transactions (all but companies need company_id)."""
    from yoraito_captable import service
    store = CapTableStore(source="mcp")
    try:
        rows = service.listing(store, what, company_id or None)
    finally:
        store.close()
    return json.dumps(rows, indent=2, default=str)


@tool(READ)
def captable_ownership(company_id: str, as_of_date: str = "", fully_diluted: bool = True,
                       round_price_per_share: float = 0.0, include_unallocated_pool: bool = False) -> str:
    """Ownership on a fully diluted or issued basis, on as_of_date (grants, issuances and transactions after it are
    left out). SAFEs and notes convert at their cap (or, with round_price_per_share, the lower of the cap price and the
    discounted round price). include_unallocated_pool adds each plan's unissued pool to the fully diluted total."""
    from yoraito_captable.records import load_company
    store = CapTableStore(source="mcp")
    try:
        records = load_company(store, company_id)
    finally:
        store.close()
    from yoraito_captable.records import ownership_of
    result = ownership_of(records, company_id, as_of_date, fully_diluted, round_price_per_share or None,
                          include_unallocated_pool)
    return json.dumps(result, indent=2)


def _records(company_id: str):
    from yoraito_captable.records import load_company
    store = CapTableStore(source="mcp")
    try:
        return load_company(store, company_id)
    finally:
        store.close()


@tool(READ)
def captable_scenario(company_id: str, name: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """Model a priced round on the fully diluted cap table. option_pool is the new pool as a percentage of the
    post-money shares, created in the pre-money."""
    from yoraito_captable.records import scenario_holders
    holders, total = scenario_holders(_records(company_id))
    result = calculate_dilution(DilutionScenario(name=name, pre_money_valuation=pre_money, investment_amount=investment,
                                                 new_option_pool_pct=option_pool, existing_shares=total), holders)
    return json.dumps({
        "scenario": result.scenario_name,
        "pre_money": result.pre_money_valuation,
        "investment": result.investment_amount,
        "post_money": result.post_money_valuation,
        "price_per_share": result.price_per_share,
        "new_shares": result.new_shares_issued,
        "new_option_pool_shares": result.new_option_pool_shares,
        "ownership_before": result.ownership_before,
        "ownership_after": result.ownership_after,
        "dilution_impact": result.dilution_impact,
    }, indent=2)


@tool(READ)
def captable_waterfall(company_id: str, exit_price: float) -> str:
    """Exit waterfall: preferred stock takes its liquidation preference or converts when that pays more; options are
    paid net of their exercise price; SAFEs and notes take their amount or convert."""
    from yoraito_captable.records import waterfall_holders
    return json.dumps(waterfall_analysis(exit_price, waterfall_holders(_records(company_id))), indent=2)


@tool(READ)
def captable_suggest_grant(role: str, level: str, stage: str) -> str:
    """An AI model's proposal for a grant size (role, level, company stage). It is an opinion marked as such, not a
    calculation, and nothing is recorded."""
    from yoraito_captable.ai import suggest_grant_size
    return json.dumps(suggest_grant_size(role, level, stage), indent=2)


@tool(READ)
def captable_check_compliance(company_id: str) -> str:
    """409A and approval findings computed from the cap table (options without a current 409A, below FMV, ISOs to
    non-employees, missing board approvals), plus an AI model's notes when one is configured. The model sees no
    names or emails."""
    from yoraito_captable.ai import check_compliance
    return json.dumps(check_compliance(_records(company_id)), indent=2)


@tool(READ)
def captable_detect_anomalies(company_id: str) -> str:
    """Unusual patterns found by code (very large grants, expired grants still active, SAFEs without terms, duplicate
    grants, concentration), plus an AI model's notes when one is configured. The model sees no names or emails."""
    from yoraito_captable.ai import detect_anomalies
    return json.dumps(detect_anomalies(_records(company_id)), indent=2)


@tool(READ)
def captable_explain_scenario(company_id: str, investment: float = 0, pre_money: float = 0, option_pool: float = 0) -> str:
    """AI explains a dilution scenario in plain English. The numbers come from the scenario calculation."""
    from yoraito_captable.records import scenario_holders
    holders, total = scenario_holders(_records(company_id))
    result = calculate_dilution(DilutionScenario(name="Scenario", pre_money_valuation=pre_money, investment_amount=investment,
                                                 new_option_pool_pct=option_pool, existing_shares=total), holders)
    from yoraito_captable.ai import explain_scenario
    explanation = explain_scenario({
        "scenario": "Priced round", "pre_money": pre_money, "investment": investment,
        "ownership_before": result.ownership_before, "ownership_after": result.ownership_after,
    })
    return json.dumps({"explanation": explanation, "ownership_before": result.ownership_before,
                       "ownership_after": result.ownership_after}, indent=2)


@tool(READ)
def captable_changes(company_id: str, limit: int = 50) -> str:
    """The change log: every write to this company (what, when, and whether from the CLI, web app or MCP), latest first."""
    store = CapTableStore(source="mcp")
    try:
        rows = store.get_changes(company_id, limit)
    finally:
        store.close()
    return json.dumps(rows, indent=2, default=str)


@tool(READ)
def captable_tasks(company_id: str, as_of_date: str = "") -> str:
    """What needs doing (409A, approvals, acceptances, health fixes, compliance, drafts in progress) and the snapshot
    (latest FMV and its age, fully diluted, plan use, stakeholders, raised), as the web dashboard shows them."""
    from yoraito_captable import drafts
    from yoraito_captable.views import dashboard
    board = dashboard(_records(company_id), company_id, _as_of(as_of_date))
    store = CapTableStore(source="mcp")
    try:
        open_drafts = [d for d in drafts.list_drafts(store, company_id) if d.status == "in_progress" and d.rows]
    finally:
        store.close()
    board["drafts_in_progress"] = [{"id": d.id, "name": d.name, "rows": len(d.rows)} for d in open_drafts]
    return json.dumps(board, indent=2, default=str)


@tool(READ)
def captable_health(company_id: str, as_of_date: str = "") -> str:
    """The checks done by code: required fixes (integrity problems, missing or stale 409As, prices below the 409A,
    ISOs to non-employees), recommended (no board approval, expired grants still active, duplicates) and notes."""
    from yoraito_captable.views import findings
    return json.dumps(findings(_records(company_id), _as_of(as_of_date)), indent=2, default=str)


@tool(READ)
def captable_stakeholder(company_id: str, stakeholder_id: str, as_of_date: str = "") -> str:
    """One holder on a date: their cap table row and holdings, each grant (vested, unvested, exercised, cost to
    exercise, spread at the 409A, approval and acceptance), stock held, transactions and the next 12 months of vesting."""
    from yoraito_captable import service
    from yoraito_captable.statements import statement_data
    store = CapTableStore(source="mcp")
    try:
        company = service.get_company(store, company_id)
    finally:
        store.close()
    return json.dumps(statement_data(_records(company_id), company, stakeholder_id, _as_of(as_of_date)), indent=2, default=str)


@tool(WRITE)
def captable_create_draft(company_id: str, rows: list[dict], name: str = "", plan_id: str = "") -> str:
    """Put proposed grants in a new draft for a person to review and issue; nothing goes on the cap table. Rows take
    stakeholder (name or id), share_class (name or id), grant_type, quantity, exercise_price, grant_date, vesting,
    board_approval_date. Returns the draft id and its check (errors, warnings, before and after)."""
    from yoraito_captable import drafts
    store = CapTableStore(source="mcp")
    try:
        draft = drafts.create_draft(store, company_id, name, plan_id)
        draft = drafts.save_rows(store, draft.id, rows)
        outcome = drafts.check_draft(store, draft.id)
    finally:
        store.close()
    return json.dumps({"draft_id": draft.id, "name": draft.name, "rows": len(draft.rows), "check": outcome,
                       "next": "A person issues it in the web app (Issue equity) or with `yoraito-captable draft issue "
                               f"{draft.id}`."}, indent=2, default=str)


@tool(WRITE)
def captable_record_acceptance(grant_id: str, accepted_date: str = "", board_approval_date: str = "") -> str:
    """Record when the holder accepted a grant and/or when the board approved it (YYYY-MM-DD). Documents are attached
    in the web app or with `yoraito-captable approve`."""
    from yoraito_captable.statements import record_approval
    grant = _write(lambda service, store: record_approval(store, grant_id, board_approval_date, accepted_date))
    return json.dumps({"id": grant.id, "board_approval_date": grant.board_approval_date, "accepted_date": grant.accepted_date}, indent=2)


@tool(READ)
def captable_export_ocf(company_id: str) -> str:
    """The company in Open Cap Table Format 1.2.0, as {file name: JSON}: the manifest, stakeholders, stock classes,
    plans, valuations and every transaction. For moving the cap table to another tool."""
    from yoraito_captable import ocf, service
    store = CapTableStore(source="mcp")
    try:
        company = service.get_company(store, company_id)
    finally:
        store.close()
    return json.dumps(ocf.export_ocf(_records(company_id), company), indent=2, default=str)


def _as_of(value: str):
    from datetime import date
    from yoraito_captable.vesting import parse_date
    return parse_date(value) if value else date.today()


def register(server, context) -> None:
    """yoraito-mcp pack (entry point ``yoraito.mcp_packs: captable``): the same tools on yoraito-mcp's shared server,
    which wraps each in its own audit log, and the workflow as the ``yoraito-captable`` skill."""
    from importlib import resources
    for fn, annotations in TOOLS:
        server.tool(name=fn.__name__, annotations=annotations)(fn)
    server.skill(resources.files("yoraito_captable") / "skills" / "yoraito-captable.md")


def main():
    from yoraito_core.mcp import serve_stdio
    from yoraito_core.paths import app_dir
    AUDIT.path = app_dir("captable") / "mcp_tool_calls.jsonl"
    serve_stdio(mcp)


if __name__ == "__main__":
    main()
