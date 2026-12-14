"""Integrity checks for data saved without the service's checks, the drafts task, and the class-totals export."""

import io
import zipfile

from fastapi.testclient import TestClient

from yoraito_captable import drafts, service
from yoraito_captable.checks import integrity_findings
from yoraito_captable.models import EquityGrant, GrantType, Stakeholder, Transaction, TransactionKind
from yoraito_captable.records import load_company
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app
from conftest import ui_text


def test_bad_data_is_reported_as_required_fixes():
    store = CapTableStore(source="test")
    try:
        c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
        common = service.add_share_class(store, c, "Common").id
        founder = service.add_stakeholder(store, c, "Founder", "founder").id
        stock = service.issue_shares(store, c, founder, common, 1_000, 0.01, "2025-01-01").id
        assert integrity_findings(load_company(store, c)) == []
        # Written straight to the store, as an older database or a hand edit could have it:
        store.save_stakeholder(Stakeholder(id="dup", company_id=c, name="  founder "))
        store.save_grant(EquityGrant(id="orphan", company_id=c, stakeholder_id="gone", share_class_id=common,
                                     grant_type=GrantType.NSO, quantity=10, grant_date="2025-02-01"))
        store.save_transaction(Transaction(id="t1", company_id=c, kind=TransactionKind.TRANSFER, security_id=stock, quantity=1_500,
                                           date="2025-03-01", to_stakeholder_id="dup"))
        store.save_transaction(Transaction(id="t2", company_id=c, kind=TransactionKind.CANCEL, security_id="nothing", quantity=1,
                                           date="2025-03-01"))
        codes = sorted(f["code"] for f in integrity_findings(load_company(store, c)))
        assert codes == ["duplicate-name", "missing-holder", "missing-security", "over-used"]
        message = next(f["message"] for f in integrity_findings(load_company(store, c)) if f["code"] == "over-used")
        assert "take 500 more shares from a holder than they held" in message
    finally:
        store.close()
    required = TestClient(app).get(f"/api/companies/{c}/health").json()["required"]
    assert {"duplicate-name", "missing-holder", "missing-security", "over-used"} <= {f["code"] for f in required}


def test_drafts_task_and_class_totals_export():
    store = CapTableStore(source="test")
    try:
        c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
        service.add_share_class(store, c, "Common")
        draft = drafts.create_draft(store, c, "July hires")
        drafts.save_rows(store, draft.id, [{"stakeholder": "Someone", "class": "Common", "quantity": 10}])
    finally:
        store.close()
    client = TestClient(app)
    task = next(t for t in client.get(f"/api/companies/{c}/dashboard").json()["tasks"] if t["code"] == "drafts")
    assert task["title"] == "Drafts in progress: July hires" and task["href"] == f"#/issue/{draft.id}"
    full = zipfile.ZipFile(io.BytesIO(client.get(f"/api/companies/{c}/captable.xlsx").content))
    summary = zipfile.ZipFile(io.BytesIO(client.get(f"/api/companies/{c}/captable.xlsx?detail=summary").content))
    assert len([n for n in full.namelist() if n.startswith("xl/worksheets/")]) == 2
    assert [n for n in summary.namelist() if n.startswith("xl/worksheets/")] == ["xl/worksheets/sheet1.xml"]
    assert "goTo" in ui_text(client)
