"""FastAPI web application for yoraito-captable."""

from __future__ import annotations

import os
import json
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Form, UploadFile
from pydantic import BaseModel
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from yoraito_captable import __version__
from yoraito_captable.storage import CapTableStore
from yoraito_captable.models import Company, Stakeholder, ShareClass, EquityGrant
from yoraito_captable.ownership import calculate_ownership
from yoraito_captable.vesting import calculate_vested

DEFAULT_PORT = 17844

app = FastAPI(title="yoraito-captable", description="Cap table management", version=__version__)

static_dir = Path(__file__).parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir), html=True), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    index_path = static_dir / "index.html"
    if index_path.exists():
        return HTMLResponse(content=index_path.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>yoraito-captable</h1><p>Frontend not found.</p>")


@app.get("/api/companies")
def list_companies():
    store = CapTableStore(source="web")
    companies = store.get_companies()
    store.close()
    return JSONResponse(content=json.loads(json.dumps(companies, default=str)))


@app.post("/api/companies")
def create_company(name: str = Form(...), incorporation_date: str = Form(""), jurisdiction: str = Form("US")):
    from yoraito_captable import service
    store = CapTableStore(source="web")
    try:
        company = service.create_company(store, name, incorporation_date, jurisdiction)
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()
    return JSONResponse(content={"id": company.id, "name": company.name})


@app.get("/api/ownership/{company_id}")
def get_ownership(company_id: str, as_of_date: str = "", fully_diluted: bool = True, include_unallocated_pool: bool = False):
    from yoraito_captable.records import load_company
    store = CapTableStore(source="web")
    try:
        records = load_company(store, company_id)
    finally:
        store.close()
    from yoraito_captable.records import ownership_of
    result = ownership_of(records, company_id, as_of_date, fully_diluted, None, include_unallocated_pool)
    return JSONResponse(content=json.loads(json.dumps(result, default=str)))


@app.post("/api/suggest-grant")
def api_suggest_grant(role: str = Form(...), level: str = Form(...), stage: str = Form(...)):
    from yoraito_captable.ai import suggest_grant_size
    return JSONResponse(content=suggest_grant_size(role, level, stage))


def _records(company_id: str):
    from yoraito_captable.records import load_company
    store = CapTableStore(source="web")
    try:
        return load_company(store, company_id)
    finally:
        store.close()


@app.post("/api/check-compliance")
def api_check_compliance(company_id: str = Form(...)):
    from yoraito_captable.ai import check_compliance
    return JSONResponse(content=json.loads(json.dumps(check_compliance(_records(company_id)), default=str)))


@app.post("/api/detect-anomalies")
def api_detect_anomalies(company_id: str = Form(...)):
    from yoraito_captable.ai import detect_anomalies
    return JSONResponse(content=json.loads(json.dumps(detect_anomalies(_records(company_id)), default=str)))


@app.get("/api/changes/{company_id}")
def list_changes(company_id: str, limit: int = 200):
    """The change log: every write to this company, latest first."""
    store = CapTableStore(source="web")
    try:
        rows = store.get_changes(company_id, limit)
    finally:
        store.close()
    return JSONResponse(content=json.loads(json.dumps(rows, default=str)))


# ---- the web app's pages ------------------------------------------------------------------------------------------
# Every write goes through service.py, so the web app refuses what the CLI and MCP refuse, with the same reason.

def _as_of(value: str):
    from datetime import date
    from yoraito_captable.vesting import parse_date
    try:
        return parse_date(value) if value else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail=f"as-of date {value!r} is not a date; write dates as YYYY-MM-DD") from None


def service_jurisdictions() -> dict[str, str]:
    from yoraito_captable.service import SUPPORTED_JURISDICTIONS
    return SUPPORTED_JURISDICTIONS


def _company_records(company_id: str):
    from yoraito_captable import service
    from yoraito_captable.records import load_company
    store = CapTableStore(source="web")
    try:
        company = service.get_company(store, company_id)
        return company, load_company(store, company_id)
    except service.CapTableError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None
    finally:
        store.close()


def _json(content):
    return JSONResponse(content=json.loads(json.dumps(content, default=str)))


@app.get("/api/companies/{company_id}/dashboard")
def company_dashboard(company_id: str, as_of_date: str = ""):
    """Tasks (what needs doing) and the snapshot (latest 409A, fully diluted, plan use, stakeholders)."""
    from yoraito_captable import drafts
    from yoraito_captable.views import dashboard
    company, records = _company_records(company_id)
    board = dashboard(records, company_id, _as_of(as_of_date))
    if (company.jurisdiction or "US").upper() not in service_jurisdictions():
        # A company made before the app was US only: its checks and amounts are still the US ones.
        board["tasks"].insert(0, {"code": "jurisdiction", "level": "attention", "count": None, "action": "Read", "href": "#/compliance",
                                  "title": f"This company is set to {company.jurisdiction}; checks and amounts here are US only"})
    store = CapTableStore(source="web")
    try:
        open_drafts = [d for d in drafts.list_drafts(store, company_id) if d.status == "in_progress" and d.rows]
    finally:
        store.close()
    if open_drafts:
        latest = open_drafts[0]
        board["tasks"].append({"code": "drafts", "level": "setup", "title": f"Drafts in progress: {latest.name}" if len(open_drafts) == 1
                               else "Drafts in progress", "count": len(open_drafts) if len(open_drafts) > 1 else None,
                               "action": "Open", "href": f"#/issue/{latest.id}" if len(open_drafts) == 1 else "#/issue"})
    return _json({"company": {"id": company.id, "name": company.name}, **board})


@app.get("/api/companies/{company_id}/captable")
def company_captable(company_id: str, as_of_date: str = "", include_unallocated_pool: bool = False):
    """The cap table on a date, by class (``classes``) and by stakeholder (``stakeholders``)."""
    from yoraito_captable.records import ownership_of
    _, records = _company_records(company_id)
    return _json(ownership_of(records, company_id, _as_of(as_of_date).isoformat(), True, None, include_unallocated_pool))


@app.get("/api/companies/{company_id}/captable.xlsx")
def company_captable_xlsx(company_id: str, as_of_date: str = "", include_unallocated_pool: bool = False, detail: str = "full"):
    """The cap table on a date as an Excel file: a sheet by class and one by stakeholder, with formulas. ``detail``
    "summary" leaves out the stakeholder sheet, for sharing class totals only."""
    from fastapi.responses import Response
    from yoraito_captable.views import captable_xlsx
    company, records = _company_records(company_id)
    as_of = _as_of(as_of_date)
    data = captable_xlsx(records, company_id, company.name, as_of, include_unallocated_pool, "summary" if detail == "summary" else "full")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in company.name).strip("-") or "company"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-cap-table-{as_of.isoformat()}.xlsx"'})


@app.get("/api/companies/{company_id}/health")
def company_health(company_id: str, as_of_date: str = ""):
    """The code's checks: required fixes, recommended fixes and notes."""
    from yoraito_captable.views import findings
    _, records = _company_records(company_id)
    return _json(findings(records, _as_of(as_of_date)))


@app.get("/api/companies/{company_id}/vesting")
def company_vesting(company_id: str, as_of_date: str = ""):
    """Each stakeholder's vesting on a date: vested and unvested shares in active grants, schedules, the next cliff,
    the next vesting date and the date everything has vested. Keyed by stakeholder id."""
    from yoraito_captable.views import vesting_summary
    _, records = _company_records(company_id)
    return _json(vesting_summary(records, _as_of(as_of_date)))
@app.get("/api/companies/{company_id}/valuations/history")
def company_valuation_history(company_id: str):
    """Every 409A, oldest first, with the shares valued, the implied value per share, and each change from the one
    before explained as the company's value moving and the number of shares moving."""
    from yoraito_captable.views import valuation_history
    _, records = _company_records(company_id)
    return _json(valuation_history(records))


@app.get("/api/companies/{company_id}/terms")
def company_terms(company_id: str):
    """Every stakeholder's protection terms (pro rata, anti-dilution, fixed percentage, lock-up), keyed by stakeholder
    id. A stakeholder with none dilutes equally."""
    from dataclasses import asdict
    _, records = _company_records(company_id)
    return _json({sid: {**asdict(t), "protected": t.protected} for sid, t in records.terms.items()})


@app.post("/api/companies/{company_id}/stakeholders/{stakeholder_id}/terms")
def company_set_terms(company_id: str, stakeholder_id: str, body: dict):
    """Set a stakeholder's protection terms; fields left out keep their value."""
    from dataclasses import asdict
    from yoraito_captable import service
    terms = _call(service.set_holder_terms, body, company_id=company_id, stakeholder_id=stakeholder_id)
    return _json({**asdict(terms), "protected": terms.protected})


@app.get("/api/companies/{company_id}/stakeholders/{stakeholder_id}")
def company_stakeholder(company_id: str, stakeholder_id: str, as_of_date: str = ""):
    """One stakeholder: holdings, grants with vesting and cost to exercise, issued stock, transactions."""
    from yoraito_captable.views import stakeholder_detail
    _, records = _company_records(company_id)
    detail = stakeholder_detail(records, company_id, stakeholder_id, _as_of(as_of_date))
    if detail is None:
        raise HTTPException(status_code=404, detail=f"no stakeholder {stakeholder_id!r} in company {company_id!r}")
    return _json(detail)


@app.get("/api/companies/{company_id}/records/{what}")
def company_records(company_id: str, what: str):
    """Rows of one kind: stakeholders, share-classes, grants, safes, notes, valuations, plans, rounds, issuances or
    transactions."""
    from yoraito_captable import service
    store = CapTableStore(source="web")
    try:
        return _json(service.listing(store, what, company_id))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


_WRITES = {
    "stakeholders": "add_stakeholder", "share-classes": "add_share_class", "grants": "issue_grant", "safes": "add_safe",
    "notes": "add_note", "valuations": "add_valuation", "plans": "add_plan", "rounds": "add_round", "issuances": "issue_shares",
}
_TRANSACTIONS = {"exercise": "exercise", "cancel": "cancel", "expire": "cancel", "repurchase": "repurchase", "transfer": "transfer"}


def _call(function, values: dict, **fixed):
    """Call a service write with the JSON fields it takes; unknown fields are refused, so a typo is not ignored."""
    import inspect
    from yoraito_captable import service
    params = inspect.signature(function).parameters
    unknown = sorted(set(values) - set(params) - set(fixed))
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown field(s): {', '.join(unknown)}")
    missing = [name for name, p in params.items() if p.default is inspect.Parameter.empty and name != "store"
               and name not in values and name not in fixed]
    if missing:
        raise HTTPException(status_code=400, detail=f"missing field(s): {', '.join(missing)}")
    store = CapTableStore(source="web")
    try:
        return function(store, **{**values, **fixed})
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


@app.post("/api/companies/{company_id}/records/{what}")
def company_add_record(company_id: str, what: str, body: dict):
    """Add a stakeholder, share class, grant, SAFE, note, valuation, plan, round or stock issuance (JSON fields are
    the service function's arguments)."""
    from dataclasses import asdict
    from yoraito_captable import service
    if what not in _WRITES:
        raise HTTPException(status_code=404, detail=f"cannot add {what!r}; choose one of {', '.join(_WRITES)}")
    record = _call(getattr(service, _WRITES[what]), body, company_id=company_id)
    return _json(asdict(record))


@app.post("/api/companies/{company_id}/records/{what}/{record_id}")
def company_update_record(company_id: str, what: str, record_id: str, body: dict):
    """Correct a stakeholder, share class, plan, round or valuation: the JSON fields to change, checked like an add."""
    from dataclasses import asdict
    from yoraito_captable import service
    if what not in service.UPDATES:
        raise HTTPException(status_code=404, detail=f"cannot edit {what!r}; choose one of {', '.join(service.UPDATES)}")
    function = service.UPDATES[what]
    first = next(iter(inspect_params(function)))
    return _json(asdict(_call(function, body, **{first: record_id, "company_id": company_id})))


@app.delete("/api/companies/{company_id}/records/{what}/{record_id}")
def company_delete_record(company_id: str, what: str, record_id: str):
    """Delete a record entered by mistake; refused, with the reason, when anything refers to it."""
    from yoraito_captable import service
    store = CapTableStore(source="web")
    try:
        record = service.delete_record(store, what, record_id, company_id)
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()
    return {"deleted": record.id, "what": what}


@app.delete("/api/companies/{company_id}/drafts/{draft_id}")
def company_delete_draft(company_id: str, draft_id: str):
    _own_draft(company_id, draft_id)
    _drafts(lambda d, store: d.delete_draft(store, draft_id))
    return {"deleted": draft_id}


def inspect_params(function):
    import inspect
    return [name for name in inspect.signature(function).parameters if name != "store"]


@app.post("/api/companies/{company_id}/transactions")
def company_transaction(company_id: str, body: dict):
    """Record an exercise, cancel, expire, repurchase or transfer: ``kind`` plus the service function's arguments."""
    from dataclasses import asdict
    from yoraito_captable import service
    values = dict(body)
    kind = str(values.pop("kind", "")).lower()
    if kind not in _TRANSACTIONS:
        raise HTTPException(status_code=400, detail="kind must be exercise, cancel, expire, repurchase or transfer")
    security = values.get("grant_id") or values.get("security_id") or values.get("issuance_id") or ""
    if security:
        store = CapTableStore(source="web")
        try:
            owner = service._security(store, security)[1].company_id
        except service.CapTableError as error:
            raise HTTPException(status_code=400, detail=str(error)) from None
        finally:
            store.close()
        if owner != company_id:
            raise HTTPException(status_code=400, detail=f"{security!r} is not in company {company_id!r}")
    fixed = {"expire": True} if kind == "expire" else {}
    transaction = _call(getattr(service, _TRANSACTIONS[kind]), values, **fixed)
    return _json(asdict(transaction))


# ---- issue equity: drafts ----------------------------------------------------------------------------------------

def _drafts(action, company_id: str | None = None):
    from yoraito_captable import drafts, service
    store = CapTableStore(source="web")
    try:
        result = action(drafts, store)
        if company_id is not None and hasattr(result, "company_id") and result.company_id != company_id:
            raise HTTPException(status_code=404, detail="no such draft in this company")
        return result
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


def _draft_json(draft):
    from dataclasses import asdict
    return _json(asdict(draft))


@app.get("/api/companies/{company_id}/drafts")
def company_drafts(company_id: str):
    from dataclasses import asdict
    return _json([asdict(d) for d in _drafts(lambda d, store: d.list_drafts(store, company_id))])


@app.post("/api/companies/{company_id}/drafts")
def company_new_draft(company_id: str, body: dict):
    """A new draft of grants: ``name`` and ``plan_id`` (both optional)."""
    return _draft_json(_drafts(lambda d, store: d.create_draft(store, company_id, body.get("name", ""), body.get("plan_id", ""))))


def _own_draft(company_id: str, draft_id: str):
    return _drafts(lambda d, store: d.get_draft(store, draft_id), company_id)


@app.get("/api/companies/{company_id}/drafts/{draft_id}")
def company_draft(company_id: str, draft_id: str):
    return _draft_json(_own_draft(company_id, draft_id))


@app.post("/api/companies/{company_id}/drafts/{draft_id}/rows")
def company_draft_rows(company_id: str, draft_id: str, body: dict):
    """Replace the draft's rows: ``rows`` (a list of objects) or ``csv`` (a CSV or tab-separated paste with a header
    row); ``name`` and ``plan_id`` optional. Stakeholders and classes may be given by name."""
    _own_draft(company_id, draft_id)
    def save(d, store):
        rows = d.parse_csv(body["csv"]) if body.get("csv") else body.get("rows", [])
        return d.save_rows(store, draft_id, rows, body.get("name"), body.get("plan_id"))
    return _draft_json(_drafts(save))


@app.post("/api/companies/{company_id}/agreements/propose")
async def company_agreement_proposal(company_id: str, file: UploadFile = File(...), use_model: bool = Form(False)):
    """The grant an agreement describes, field by field with the text it came from. Nothing is saved: the person adds
    it to a draft. ``use_model`` also asks the configured model (known stakeholder names are replaced by labels)."""
    from yoraito_captable import service
    from yoraito_captable.agreements import propose
    data = await file.read()
    store = CapTableStore(source="web")
    try:
        return _json(propose(store, company_id, file.filename or "", data, use_model))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


@app.post("/api/companies/{company_id}/drafts/{draft_id}/check")
def company_draft_check(company_id: str, draft_id: str):
    """Errors and warnings per row and the before and after impact. Nothing is saved."""
    _own_draft(company_id, draft_id)
    return _json(_drafts(lambda d, store: d.check_draft(store, draft_id)))


@app.post("/api/companies/{company_id}/drafts/{draft_id}/issue")
def company_draft_issue(company_id: str, draft_id: str):
    """Issue every grant in the draft, or none of them when any row has an error."""
    _own_draft(company_id, draft_id)
    return _json(_drafts(lambda d, store: d.issue_draft(store, draft_id)))


# ---- import --------------------------------------------------------------------------------------------------------

@app.get("/api/import/template.xlsx")
def import_template():
    """The import workbook: one sheet per kind of record, and a sheet explaining the columns."""
    from fastapi.responses import Response
    from yoraito_captable.importer import template_xlsx
    return Response(content=template_xlsx(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="cap-table-import-template.xlsx"'})


@app.post("/api/companies/{company_id}/import")
async def company_import(company_id: str, file: UploadFile = File(...), commit: bool = Form(False), sheet: str = Form("")):
    """Preview (default) or run an import of an .xlsx workbook, or a .csv for one ``sheet``. Nothing is saved unless
    ``commit`` is true and every row passes."""
    from yoraito_captable import importer, service
    data = await file.read()
    store = CapTableStore(source="web")
    try:
        if (file.filename or "").lower().endswith(".csv"):
            if not importer._sheet_for(sheet):
                raise service.CapTableError("a CSV file holds one kind of record; choose which sheet it is")
            workbook = importer.read_csv(data.decode("utf-8-sig"), importer._sheet_for(sheet))
        else:
            workbook = importer.read_xlsx(data)
        return _json(importer.preview(store, company_id, workbook, commit))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


# ---- Open Cap Table Format ----------------------------------------------------------------------------------------

@app.get("/api/companies/{company_id}/ocf.zip")
def company_ocf(company_id: str):
    """The company as an OCF 1.2.0 package (a .zip of the manifest and its files)."""
    from datetime import date
    from fastapi.responses import Response
    from yoraito_captable import ocf, service
    store = CapTableStore(source="web")
    try:
        company = service.get_company(store, company_id)
        data = ocf.export_zip(store, company_id)
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in company.name).strip("-") or "company"
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-ocf-{date.today().isoformat()}.zip"'})


@app.post("/api/companies/{company_id}/ocf-import")
async def company_ocf_import(company_id: str, file: UploadFile = File(...), commit: bool = Form(False)):
    """Preview (default) or run the import of an OCF package; nothing is saved unless ``commit`` and it all reads."""
    from yoraito_captable import ocf, service
    data = await file.read()
    store = CapTableStore(source="web")
    try:
        return _json(ocf.preview(store, company_id, ocf.read_package(data), commit))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


# ---- compliance ----------------------------------------------------------------------------------------------------

@app.get("/api/companies/{company_id}/compliance")
def company_compliance(company_id: str, as_of_date: str = ""):
    """ISO $100,000 limit, Rule 701, the 409A and last year's Form 3921 exercises."""
    from yoraito_captable.compliance import tracker
    _, records = _company_records(company_id)
    return _json(tracker(records, _as_of(as_of_date)))


@app.get("/api/companies/{company_id}/form3921/{year}.xlsx")
def company_form_3921(company_id: str, year: int):
    """The Form 3921 data for every ISO exercise in a calendar year."""
    from fastapi.responses import Response
    from yoraito_captable.compliance import form_3921_xlsx
    company, records = _company_records(company_id)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in company.name).strip("-") or "company"
    return Response(content=form_3921_xlsx(records, company.name, year),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-form-3921-{year}.xlsx"'})


# ---- scenarios: a priced round and the exit waterfall ---------------------------------------------------------------

def _round_inputs(body: dict) -> dict | None:
    if not body.get("investment"):
        return None
    try:
        return {"investment": float(body["investment"]), "pre_money": float(body["pre_money"]),
                "pool_percent": float(body.get("pool_percent") or 0)}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="a round needs investment, pre_money and optionally pool_percent as numbers") from None


@app.post("/api/companies/{company_id}/round-model")
def company_round_model(company_id: str, body: dict):
    """A priced round on today's cap table: price, new shares, pool top-up, conversions, and each holder before and
    after. With ``exit_value``, also the waterfall after the round. Nothing is saved."""
    from yoraito_captable.rounds import model_round, waterfall
    _, records = _company_records(company_id)
    inputs = _round_inputs(body)
    if inputs is None:
        raise HTTPException(status_code=400, detail="investment is required")
    as_of = _as_of(body.get("as_of_date", "")).isoformat()
    try:
        result = model_round(records, as_of=as_of, apply_terms=body.get("apply_terms", True) is not False, **inputs)
        if body.get("exit_value"):
            result["waterfall"] = waterfall(records, float(body["exit_value"]), as_of, result)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return _json(result)


@app.post("/api/companies/{company_id}/waterfall")
def company_waterfall(company_id: str, body: dict):
    """Proceeds of an exit of ``exit_value`` today, or after a round when ``investment`` and ``pre_money`` are given."""
    from yoraito_captable.rounds import model_round, waterfall
    _, records = _company_records(company_id)
    as_of = _as_of(body.get("as_of_date", "")).isoformat()
    inputs = _round_inputs(body)
    try:
        model = model_round(records, as_of=as_of, apply_terms=body.get("apply_terms", True) is not False,
                            **inputs) if inputs else None
        return _json(waterfall(records, float(body.get("exit_value") or 0), as_of, model))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@app.get("/api/companies/{company_id}/scenarios")
def company_scenarios(company_id: str):
    from yoraito_captable import service
    store = CapTableStore(source="web")
    try:
        service.get_company(store, company_id)
        rows = store.get_scenarios(company_id)
    except service.CapTableError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None
    finally:
        store.close()
    for row in rows:
        row["parameters"] = json.loads(row["parameters"]) if isinstance(row["parameters"], str) else row["parameters"]
    return _json(sorted(rows, key=lambda r: str(r["created_at"]), reverse=True))


@app.post("/api/companies/{company_id}/scenarios")
def company_save_scenario(company_id: str, body: dict):
    """Save a named round (its inputs); a scenario with the same name is replaced."""
    from dataclasses import asdict
    from yoraito_captable import service
    return _json(asdict(_call(service.save_scenario, body, company_id=company_id)))


# ---- reports -------------------------------------------------------------------------------------------------------

@app.get("/api/reports")
def list_reports():
    from yoraito_captable.reports import REPORTS
    return [{"name": key, "title": title, "description": description} for key, (title, description) in REPORTS.items()]


@app.get("/api/companies/{company_id}/reports/{name}.xlsx")
def company_report(company_id: str, name: str, as_of_date: str = "", include_unallocated_pool: bool = False):
    """A report as an Excel workbook on a date: captable, ledger, vesting or stakeholders."""
    from fastapi.responses import Response
    from yoraito_captable.reports import REPORTS, report_xlsx
    if name not in REPORTS:
        raise HTTPException(status_code=404, detail=f"no report named {name!r}")
    company, records = _company_records(company_id)
    as_of = _as_of(as_of_date)
    data = report_xlsx(name, records, company_id, company.name, as_of, include_unallocated_pool)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in company.name).strip("-") or "company"
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-{name}-{as_of.isoformat()}.xlsx"'})


# ---- statements and approvals ---------------------------------------------------------------------------------------

@app.get("/api/companies/{company_id}/stakeholders/{stakeholder_id}/statement.html")
def company_statement(company_id: str, stakeholder_id: str, as_of_date: str = ""):
    """A holder's equity statement as one self-contained HTML page (print it to PDF to send)."""
    from yoraito_captable import service
    from yoraito_captable.statements import statement_html
    company, records = _company_records(company_id)
    try:
        return HTMLResponse(content=statement_html(records, company, stakeholder_id, _as_of(as_of_date)))
    except service.CapTableError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None


@app.post("/api/companies/{company_id}/grants/{grant_id}/approval")
async def company_grant_approval(company_id: str, grant_id: str, board_approval_date: str = Form(""), accepted_date: str = Form(""),
                                 board_consent: UploadFile | None = File(None), agreement: UploadFile | None = File(None)):
    """Record the board approval and the holder's acceptance of a grant, with the signed documents."""
    from dataclasses import asdict
    from yoraito_captable import service
    from yoraito_captable.statements import record_approval
    consent = (board_consent.filename, await board_consent.read()) if board_consent and board_consent.filename else None
    signed = (agreement.filename, await agreement.read()) if agreement and agreement.filename else None
    store = CapTableStore(source="web")
    try:
        if service.get_grant(store, grant_id).company_id != company_id:
            raise HTTPException(status_code=404, detail="no such grant in this company")
        return _json(asdict(record_approval(store, grant_id, board_approval_date, accepted_date, consent, signed)))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


@app.get("/api/companies/{company_id}/documents/{name}")
def company_document(company_id: str, name: str):
    """A stored board consent or signed agreement."""
    from fastapi.responses import FileResponse
    from yoraito_captable import service
    from yoraito_captable.statements import document_path
    _company_records(company_id)
    try:
        path = document_path(company_id, name)
    except service.CapTableError as error:
        raise HTTPException(status_code=404, detail=str(error)) from None
    return FileResponse(path, filename=path.name)


# ---- ASC 718 -------------------------------------------------------------------------------------------------------

def _asc718_inputs(values: dict) -> dict:
    try:
        return {"start": values["start"], "end": values["end"], "period": values.get("period") or "quarter",
                "volatility": float(values.get("volatility") or 0.6), "rate": float(values.get("rate") or 0.04),
                "contractual_years": float(values.get("contractual_years") or 10)}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=400, detail="give start and end (YYYY-MM-DD), and volatility and rate as fractions") from None


@app.post("/api/companies/{company_id}/asc718")
def company_asc718(company_id: str, body: dict):
    """Stock compensation expense by period, with each grant's fair value and inputs."""
    from yoraito_captable.asc718 import expense
    _, records = _company_records(company_id)
    try:
        return _json(expense(records, **_asc718_inputs(body)))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@app.get("/api/companies/{company_id}/asc718.xlsx")
def company_asc718_xlsx(company_id: str, start: str, end: str, period: str = "quarter", volatility: float = 0.6, rate: float = 0.04,
                        contractual_years: float = 10.0):
    from fastapi.responses import Response
    from yoraito_captable.asc718 import expense, expense_xlsx
    company, records = _company_records(company_id)
    try:
        report = expense(records, start, end, period, volatility, rate, contractual_years)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in company.name).strip("-") or "company"
    return Response(content=expense_xlsx(records, company.name, report),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-asc718-{start}-to-{end}.xlsx"'})


@app.get("/api/assistant")
def assistant_status():
    """The model the assistant and the other AI features would use (provider, model, on this computer or not)."""
    from yoraito_captable.llm import describe_model
    return _json(describe_model())


@app.get("/api/ai/settings")
def ai_settings_get():
    """The saved AI provider settings, including whether a key is saved (never the key)."""
    from yoraito_captable import ai_config
    return _json(ai_config.public_status())


class AiSettingsBody(BaseModel):
    provider: str = "auto"
    model: str = ""
    base_url: str = ""
    api_key: str = ""
    clear_api_key: bool = False


@app.post("/api/ai/settings")
def ai_settings_save(body: AiSettingsBody):
    """Save the AI provider chosen in the app; it takes effect immediately and is stored locally."""
    from yoraito_captable import ai_config
    try:
        status = ai_config.save_settings(body.provider, body.model, body.base_url, body.api_key, body.clear_api_key)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    return _json({**status, "saved": True})


@app.post("/api/companies/{company_id}/assistant")
def company_assistant(company_id: str, body: dict):
    """Answer the last question of the conversation from the cap table, with the steps taken and any numbers not found
    in the data. Grants it is asked for come back as a checked proposal; nothing is saved until the person applies it."""
    from yoraito_captable import service
    from yoraito_captable.assistant import ask
    store = CapTableStore(source="assistant")
    try:
        return _json(ask(store, company_id, body.get("messages") or [], _as_of(body.get("as_of_date") or "").isoformat()))
    except service.CapTableError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None
    finally:
        store.close()


@app.get("/api/health")
def health():
    return {"status": "ok", "port": int(os.environ.get("YORAITO_PORT", DEFAULT_PORT))}


def main():
    import uvicorn
    port = int(os.environ.get("YORAITO_PORT", DEFAULT_PORT))
    print(f"Starting yoraito-captable web app on http://localhost:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
