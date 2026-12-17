"""Equity statements and the approval record of a grant.

A statement is what an employee or investor gets instead of a hosted portal: one self-contained HTML page (print it
to PDF) with their holdings, each grant's vesting, what is vested, the cost to exercise and the value at the latest
409A, and the dates still to vest. Nothing is hosted; the admin sends the file.

The approval record keeps, per grant, the board approval date and consent, and the holder's acceptance date and
signed agreement. The documents are copied into the cap table's own data folder.
"""

from __future__ import annotations

import re
import shutil
from datetime import date
from html import escape
from pathlib import Path
from typing import Any

from . import service
from .compliance import vesting_events
from .models import EquityGrant
from .records import CompanyRecords, to_record
from .storage import CapTableStore
from .views import stakeholder_detail


# ---- approval and acceptance ---------------------------------------------------------------------------------------

def documents_dir(company_id: str) -> Path:
    from yoraito_core.paths import app_dir
    path = app_dir("captable") / "documents" / re.sub(r"[^A-Za-z0-9_-]", "_", company_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _keep(company_id: str, grant_id: str, label: str, name: str, data: bytes) -> str:
    """Copy a document into the data folder; returns its stored file name."""
    if not data:
        raise service.CapTableError(f"the {label} file is empty")
    if len(data) > 25 * 1024 * 1024:
        raise service.CapTableError(f"the {label} file is over 25 MB")
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", Path(name or label).name)[-80:] or label
    stored = f"{grant_id}-{label}-{clean}"
    (documents_dir(company_id) / stored).write_bytes(data)
    return stored


def record_approval(store: CapTableStore, grant_id: str, board_approval_date: str = "", accepted_date: str = "",
                    board_consent: tuple[str, bytes] | None = None, agreement: tuple[str, bytes] | None = None) -> EquityGrant:
    """Record the board's approval and the holder's acceptance of a grant, with the signed documents. Fields left
    empty keep what was recorded before."""
    grant = service.get_grant(store, grant_id)
    if board_approval_date:
        grant.board_approval_date = service._date(board_approval_date, "board approval date", default_today=False)
    if accepted_date:
        accepted = service._date(accepted_date, "acceptance date", default_today=False)
        if accepted < grant.grant_date:
            raise service.CapTableError(f"the acceptance date {accepted} is before the grant date {grant.grant_date}")
        grant.accepted_date = accepted
    if board_consent:
        grant.board_consent_document = _keep(grant.company_id, grant.id, "board-consent", *board_consent)
    if agreement:
        grant.agreement_document = _keep(grant.company_id, grant.id, "agreement", *agreement)
    store.save_grant(grant)
    return grant


def document_path(company_id: str, stored: str) -> Path:
    path = documents_dir(company_id) / Path(stored).name
    if not stored or not path.is_file():
        raise service.CapTableError("no such document")
    return path


# ---- statements ----------------------------------------------------------------------------------------------------

def statement_data(records: CompanyRecords, company, stakeholder_id: str, as_of: date) -> dict[str, Any]:
    detail = stakeholder_detail(records, company.id, stakeholder_id, as_of)
    if detail is None:
        raise service.CapTableError(f"no stakeholder {stakeholder_id!r} in this company")
    upcoming = []
    grants = {g.id: g for g in records.grants}
    for row in detail["grants"]:
        grant = grants[row["id"]]
        schedule = records.vesting_schedules.get(grant.vesting_schedule_id) if grant.vesting_schedule_id else None
        left = row["vested"] + row["unvested"]
        cumulative = 0
        for on, shares in vesting_events(grant, schedule):
            cumulative += shares
            if cumulative > left:
                break
            if as_of < on <= date(as_of.year + 1, as_of.month, min(as_of.day, 28)):
                upcoming.append({"date": on.isoformat(), "grant": grant.id, "type": row["type"].upper(), "shares": shares})
    upcoming.sort(key=lambda u: u["date"])
    return {**detail, "company": company.name, "upcoming": upcoming}


def _money(v: float | None) -> str:
    return "" if v is None else f"${v:,.2f}"


def statement_html(records: CompanyRecords, company, stakeholder_id: str, as_of: date) -> str:
    d = statement_data(records, company, stakeholder_id, as_of)
    who = d["stakeholder"]
    row = d["row"] or {}
    fmv = d["fmv_per_share"]
    grants = "".join(
        f"<tr><td>{escape(g['type'].upper())}<br><small>{escape(g['id'])}</small></td><td>{escape(g['grant_date'])}</td>"
        f"<td class=n>{g['quantity']:,}</td><td class=n>{g['vested']:,}</td><td class=n>{g['unvested']:,}</td>"
        f"<td class=n>{g['exercised']:,}</td><td class=n>{_money(g['exercise_price']) if g['exercise_price'] else ''}</td>"
        f"<td class=n>{_money(g['cost_to_exercise']) if g['exercisable'] else ''}</td>"
        f"<td class=n>{_money(g['value_at_fmv']) if g['exercisable'] and g['value_at_fmv'] is not None else ''}</td>"
        f"<td>{escape(g['expiration_date'] or '')}</td></tr>" for g in d["grants"])
    stock = "".join(
        f"<tr><td>{escape(s['share_class'])}</td><td>{escape(s['certificate'])}</td><td>{escape(s['issue_date'])}</td>"
        f"<td class=n>{s['held']:,}</td><td class=n>{_money(s['price_per_share'])}</td></tr>" for s in d["stock"] if s["held"])
    upcoming = "".join(f"<tr><td>{escape(u['date'])}</td><td>{escape(u['type'])} {escape(u['grant'])}</td><td class=n>{u['shares']:,}</td></tr>"
                       for u in d["upcoming"])
    vesting = "".join(
        f"<p class=muted>{escape(g['type'].upper())} {escape(g['id'])}: {g['vested']:,} of {g['vested'] + g['unvested']:,} vested "
        f"({g['cliff_months']}-month cliff, {g['vesting_months']} months from {escape(g['vesting_start'])})</p>"
        f"<div class=bar><span style='width:{(g['vested'] / max(g['vested'] + g['unvested'], 1)) * 100:.1f}%'></span></div>"
        for g in d["grants"] if g["vesting_months"])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Equity statement: {escape(who['name'])}, {escape(d['company'])}</title>
<style>
:root {{ --text:#10192E; --muted:#5A6274; --line:#E3DED2; --accent:#10192E; --soft:#F5ECD9; }}
body {{ font: 14px/1.5 "Segoe UI", system-ui, -apple-system, Arial, sans-serif; color: var(--text); background: #fff; margin: 0; padding: 32px 24px; }}
main {{ max-width: 860px; margin: 0 auto; }}
h1 {{ font-size: 22px; margin: 0; letter-spacing: -0.01em; }} h2 {{ font-size: 15px; margin: 28px 0 8px; }}
.muted, small {{ color: var(--muted); }} table {{ width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }}
th {{ text-align: left; font-size: 12px; color: var(--muted); border-bottom: 1px solid var(--line); padding: 6px 8px; }}
td {{ border-bottom: 1px solid var(--line); padding: 6px 8px; vertical-align: top; }} .n {{ text-align: right; }}
.totals {{ display: flex; gap: 28px; flex-wrap: wrap; margin: 18px 0 4px; }} .totals span {{ display: block; color: var(--muted); font-size: 12px; }}
.totals strong {{ font-size: 19px; font-variant-numeric: tabular-nums; }}
.bar {{ height: 8px; background: var(--soft); border-radius: 4px; overflow: hidden; margin: -4px 0 10px; }} .bar span {{ display: block; height: 100%; background: var(--accent); }}
footer {{ margin-top: 32px; font-size: 12px; color: var(--muted); border-top: 1px solid var(--line); padding-top: 12px; }}
@media print {{ body {{ padding: 0; }} }}
</style></head><body><main>
<p class=muted>{escape(d['company'])}, equity statement as of {escape(d['as_of_date'])}</p>
<h1>{escape(who['name'])}</h1>
<div class=totals><div><span>Fully diluted shares</span><strong>{row.get('shares', 0):,}</strong></div>
<div><span>Of the company</span><strong>{row.get('percentage', 0):.2f}%</strong></div>
<div><span>Vested</span><strong>{row.get('vested', 0):,}</strong></div>
<div><span>409A value per share</span><strong>{_money(fmv) or 'not recorded'}</strong></div></div>
{f'<h2>Options and awards</h2><table><tr><th>Grant</th><th>Granted</th><th class=n>Quantity</th><th class=n>Vested</th><th class=n>Unvested</th><th class=n>Exercised</th><th class=n>Exercise price</th><th class=n>Cost to exercise vested</th><th class=n>Spread at 409A</th><th>Expires</th></tr>{grants}</table>{vesting}' if d['grants'] else ''}
{f'<h2>Shares</h2><table><tr><th>Class</th><th>Certificate</th><th>Issued</th><th class=n>Held</th><th class=n>Price paid</th></tr>{stock}</table>' if stock else ''}
{f'<h2>Vesting in the next 12 months</h2><table><tr><th>Date</th><th>Grant</th><th class=n>Shares</th></tr>{upcoming}</table>' if upcoming else ''}
<footer>The 409A value is the company's latest valuation of its common stock on or before the statement date; it is not
a price anyone will pay. The spread is that value less the exercise price, on vested options not yet exercised. How long
options stay exercisable after you leave is set in your grant agreement. Questions about this statement go to
{escape(d['company'])}. Prepared with yoraito-captable.</footer>
</main></body></html>"""
