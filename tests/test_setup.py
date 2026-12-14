"""The first-setup checklist on the dashboard, and the page pieces of the setup journey."""

from datetime import date

from fastapi.testclient import TestClient

from yoraito_captable import service
from yoraito_captable.records import load_company
from yoraito_captable.storage import CapTableStore
from yoraito_captable.views import dashboard
from yoraito_captable.web.app import app
from conftest import ui_text


def steps(store, c):
    setup = dashboard(load_company(store, c), c, date(2026, 1, 15))["setup"]
    return setup, {s["key"]: s for s in setup["steps"]}


def test_the_checklist_follows_the_company_through_setup():
    store = CapTableStore(source="test")
    try:
        c = service.create_company(store, "Larkspur Analytics", "2025-01-01").id
        setup, by_key = steps(store, c)
        assert [s["key"] for s in setup["steps"]] == ["classes", "stakeholders", "securities", "plan", "valuation", "health"]
        assert (setup["done"], setup["complete"]) == (0, False)
        assert by_key["securities"]["alternative"]["href"] == "#/import"
        # Founders with stock only: the plan and the 409A are optional until there are options.
        common = service.add_share_class(store, c, "Common").id
        rhea = service.add_stakeholder(store, c, "Rhea Castillo", "founder").id
        service.issue_shares(store, c, rhea, common, 5_000_000, 0.0001, "2025-02-01")
        setup, by_key = steps(store, c)
        assert by_key["plan"]["optional"] and by_key["valuation"]["optional"] and setup["complete"]
        # An option grant makes the plan and the 409A part of setup, and the missing 409A is a required fix.
        options = service.add_share_class(store, c, "Options", "option").id
        service.issue_grant(store, c, rhea, options, 10_000, "nso", "2025-06-01", 0.10)
        setup, by_key = steps(store, c)
        assert not by_key["plan"]["optional"] and not by_key["health"]["done"] and not setup["complete"]
        service.add_plan(store, c, "2025 Plan", 1_000_000, common)
        service.add_valuation(store, c, 0.10, "2025-05-01")
        setup, _ = steps(store, c)
        assert setup["complete"] and setup["done"] == 6
    finally:
        store.close()


def test_the_dashboard_and_page_carry_the_journey():
    client = TestClient(app)
    company = client.post("/api/companies", data={"name": "Fresh Co"}).json()
    board = client.get(f"/api/companies/{company['id']}/dashboard").json()
    assert board["setup"]["steps"][0]["href"] == "#/settings/class" and not board["setup"]["complete"]
    page = ui_text(client)
    for piece in ("quickclasses", "Set up ${esc(d.company.name)}", "arg === \"~new\"", "use Import", "Optional for now"):
        assert piece in page, piece
    assert "DuckDB" not in page
