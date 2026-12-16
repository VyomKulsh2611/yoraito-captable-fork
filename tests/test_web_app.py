"""The web app's API: writes go through the same checks as the CLI, and the dashboard, cap table, health and export
show the calculators' numbers. Numbers are worked out by hand in the comments."""

import io
import re
import zipfile

import pytest
from fastapi.testclient import TestClient

from yoraito_captable.web.app import app
from conftest import ui_text

client = TestClient(app)


def add(company_id, what, **body):
    response = client.post(f"/api/companies/{company_id}/records/{what}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def acme():
    company = client.post("/api/companies", data={"name": "Acme", "incorporation_date": "2025-01-01"}).json()
    cid = company["id"]
    common = add(cid, "share-classes", name="Common", authorized_shares=10_000_000)
    options = add(cid, "share-classes", name="Options", type="option")
    founder = add(cid, "stakeholders", name="Founder", type="founder")
    employee = add(cid, "stakeholders", name="Employee", type="employee")
    fund = add(cid, "stakeholders", name="Fund", type="investor")
    add(cid, "issuances", stakeholder_id=founder["id"], share_class_id=common["id"], quantity=8_000_000,
        price_per_share=0.0001, issue_date="2025-01-01", certificate="CS-1")
    plan = add(cid, "plans", name="2025 Plan", authorized_shares=1_000_000, share_class_id=common["id"])
    grant = add(cid, "grants", stakeholder_id=employee["id"], share_class_id=options["id"], quantity=48_000,
                grant_type="iso", grant_date="2025-01-01", exercise_price=0.10, plan_id=plan["id"])
    add(cid, "safes", investor_id=fund["id"], amount=100_000, cap=10_000_000, safe_date="2025-06-01")
    return dict(cid=cid, common=common, options=options, founder=founder, employee=employee, fund=fund, plan=plan, grant=grant)


def test_writes_are_checked_like_the_cli(acme):
    cid = acme["cid"]
    duplicate = client.post(f"/api/companies/{cid}/records/stakeholders", json={"name": "founder"})
    assert duplicate.status_code == 400 and "already a stakeholder" in duplicate.json()["detail"]
    typo = client.post(f"/api/companies/{cid}/records/stakeholders", json={"name": "New", "emial": "x@y.z"})
    assert typo.status_code == 400 and "unknown field(s): emial" in typo.json()["detail"]
    missing = client.post(f"/api/companies/{cid}/records/grants", json={"stakeholder_id": acme["employee"]["id"]})
    assert missing.status_code == 400 and "missing field(s): share_class_id, quantity" in missing.json()["detail"]
    over = client.post(f"/api/companies/{cid}/records/grants", json={"stakeholder_id": acme["employee"]["id"],
                       "share_class_id": acme["options"]["id"], "quantity": 952_001, "plan_id": acme["plan"]["id"]})
    assert over.status_code == 400 and "952,000 shares available" in over.json()["detail"]
    # A transaction on another company's grant is refused even if the id is right.
    other = client.post("/api/companies", data={"name": "Other"}).json()
    stolen = client.post(f"/api/companies/{other['id']}/transactions", json={"kind": "exercise", "grant_id": acme["grant"]["id"], "quantity": 1})
    assert stolen.status_code == 400 and "is not in company" in stolen.json()["detail"]
    assert client.get("/api/companies/nope/dashboard").status_code == 404


def test_dashboard_tasks_and_snapshot(acme):
    cid = acme["cid"]
    board = client.get(f"/api/companies/{cid}/dashboard?as_of_date=2026-01-15").json()
    codes = {t["code"] for t in board["tasks"]}
    assert {"409a-missing", "board-approval", "required-fixes"} <= codes
    assert board["snapshot"]["plan_utilization"] == 4.8               # 48,000 of 1,000,000
    assert board["snapshot"]["issued"] == 8_000_000
    assert board["snapshot"]["raised"] == 100_800.0                   # 8,000,000 x 0.0001 + the 100,000 SAFE
    add(cid, "valuations", fmv_per_share=0.40, valuation_date="2025-06-01")
    later = client.get(f"/api/companies/{cid}/dashboard?as_of_date=2026-03-15").json()
    # 2025-06-01 to 2026-03-15 is 9 whole months: due, not yet stale.
    assert later["snapshot"]["valuation"]["status"] == "due" and later["snapshot"]["valuation"]["age_months"] == 9
    assert "409a-due" in {t["code"] for t in later["tasks"]}


def test_captable_by_class_adds_up_to_fully_diluted(acme):
    cid = acme["cid"]
    table = client.get(f"/api/companies/{cid}/captable?as_of_date=2026-01-15&include_unallocated_pool=true").json()
    rows = {row["name"]: row for row in table["classes"]}
    assert (rows["Common"]["authorized"], rows["Common"]["outstanding"], rows["Common"]["raised"]) == (10_000_000, 8_000_000, 800.0)
    assert rows["Options and awards: 2025 Plan"]["fully_diluted"] == 48_000
    assert rows["Available in 2025 Plan"]["fully_diluted"] == 952_000
    assert rows["SAFEs and notes (as converted)"]["raised"] == 100_000
    assert sum(row["fully_diluted"] for row in table["classes"]) == table["total_fully_diluted"]
    founder = next(r for r in table["stakeholders"] if r["name"] == "Founder")
    assert founder["holdings"] == {"Common": 8_000_000}


def test_exercise_from_the_web_and_the_stakeholder_page(acme):
    cid, grant = acme["cid"], acme["grant"]
    add(cid, "valuations", fmv_per_share=0.40, valuation_date="2025-06-01")
    done = client.post(f"/api/companies/{cid}/transactions", json={"kind": "exercise", "grant_id": grant["id"], "quantity": 10_000, "on": "2026-01-15"})
    assert done.status_code == 200 and done.json()["kind"] == "exercise"
    detail = client.get(f"/api/companies/{cid}/stakeholders/{acme['employee']['id']}?as_of_date=2026-01-15").json()
    g = detail["grants"][0]
    # 12,000 vested at the cliff, 10,000 exercised: 2,000 left at $0.10 = $200; spread at the $0.40 FMV = $600.
    assert (g["vested"], g["exercised"], g["exercisable"], g["cost_to_exercise"], g["value_at_fmv"]) == (12_000, 10_000, 2_000, 200.0, 600.0)
    assert detail["row"]["holdings"] == {"Options": 38_000, "Common": 10_000}
    expire = client.post(f"/api/companies/{cid}/transactions", json={"kind": "expire", "security_id": grant["id"], "on": "2026-06-30"})
    assert expire.status_code == 200 and expire.json()["kind"] == "expire" and expire.json()["quantity"] == 38_000


def test_health_groups_the_findings(acme):
    health = client.get(f"/api/companies/{acme['cid']}/health?as_of_date=2026-01-15").json()
    assert [f["code"] for f in health["required"]] == ["no-409a"]
    assert "no-board-approval" in {f["code"] for f in health["recommended"]}


def test_excel_export_has_both_sheets_with_formulas(acme):
    response = client.get(f"/api/companies/{acme['cid']}/captable.xlsx?as_of_date=2026-01-15")
    assert response.status_code == 200
    assert 'filename="Acme-cap-table-2026-01-15.xlsx"' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as book:
        workbook = book.read("xl/workbook.xml").decode()
        by_class = book.read("xl/worksheets/sheet1.xml").decode()
        by_holder = book.read("xl/worksheets/sheet2.xml").decode()
    assert re.findall(r'<sheet name="([^"]+)"', workbook) == ["By class", "By stakeholder"]
    assert "<t>Common</t>" in by_class and "<f>SUM(E2:E" in by_class and "<f>E2/E" in by_class
    assert "<t>Founder</t>" in by_holder and "<t>Common 8,000,000</t>" in by_holder


def test_the_page_has_every_section():
    page = ui_text(client)
    for route in ("#/dashboard", "#/captable", "#/stakeholders", "#/securities", "#/valuations", "#/health", "#/activity", "#/settings"):
        assert route in page
    assert "—" not in page and "–" not in page


def test_ai_settings_can_be_saved_and_never_return_the_key():
    off_first = client.post("/api/ai/settings", json={"provider": "off"})
    assert off_first.status_code == 200 and off_first.json()["configured"] is False
    assert client.get("/api/ai/settings").json()["configured"] is False
    assert client.post("/api/ai/settings", json={"provider": "openai"}).status_code == 400
    saved = client.post("/api/ai/settings", json={"provider": "openai", "api_key": "sk-test-secret", "model": "gpt-4o-mini"})
    assert saved.status_code == 200 and saved.json()["configured"] is True
    assert "sk-test-secret" not in saved.text
    status = client.get("/api/ai/settings").json()
    assert status["provider"] == "openai" and status["active_provider"] == "openai"
    assert status["api_key_saved"] is True and "sk-test-secret" not in str(status)
    from yoraito_captable.llm import _resolve
    assert _resolve()["provider"] == "openai" and _resolve()["api_key"] == "sk-test-secret"
    off = client.post("/api/ai/settings", json={"provider": "off"}).json()
    assert off["configured"] is False and _resolve() is None
    assert client.post("/api/ai/settings", json={"provider": "auto", "base_url": "not a url"}).status_code == 400
    page = ui_text(client)
    assert 'id="ai-settings-btn"' in page and "/api/ai/settings" in page


def test_local_ollama_settings_need_no_key():
    saved = client.post("/api/ai/settings", json={"provider": "ollama", "base_url": "http://localhost:11434/v1", "model": "llama3.2"})
    assert saved.status_code == 200 and saved.json()["configured"] is True and saved.json()["api_key_saved"] is False
