"""Round model and the exit waterfall before and after it. The plain round is solved by hand in the comments."""

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from yoraito_captable import cli, service
from yoraito_captable import mcp_server as m
from yoraito_captable.records import load_company
from yoraito_captable.rounds import model_round, waterfall
from yoraito_captable.storage import CapTableStore
from yoraito_captable.web.app import app


@pytest.fixture
def co():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Fernhill Labs", "2025-01-01").id
    common = service.add_share_class(store, c, "Common").id
    options = service.add_share_class(store, c, "Options", "option").id
    founder = service.add_stakeholder(store, c, "Founder", "founder").id
    ana = service.add_stakeholder(store, c, "Ana Ruiz", "employee").id
    service.issue_shares(store, c, founder, common, 8_000_000, 0.0001, "2025-01-01")
    plan = service.add_plan(store, c, "2025 Plan", 1_500_000, common).id
    service.issue_grant(store, c, ana, options, 1_000_000, "nso", "2025-02-01", 0.10, plan_id=plan)
    yield store, c
    store.close()


def test_a_plain_round_solved_by_hand(co):
    store, c = co
    r = model_round(load_company(store, c), 2_000_000, 8_000_000, 10, "2026-01-01")
    # Today: 9,000,000 fully diluted plus 500,000 left in the plan. The investor buys 2M / 10M = 20% of the post-money
    # shares and the pool must be 10%, so the 9,000,000 are 70%: post = 12,857,142; pool 1,285,714 (a 785,714 top-up);
    # pre-money shares 10,285,714; price $8M / 10,285,714 = $0.777778; new shares floor($2M / price) = 2,571,428.
    assert (r["pool_top_up"], r["pool_after"], r["pre_money_shares"], r["new_money_shares"], r["post_money_shares"]) == \
        (785_714, 1_285_714, 10_285_714, 2_571_428, 12_857_142)
    assert r["price_per_share"] == 0.777778
    holders = {h["name"]: h for h in r["holders"]}
    assert (holders["Founder"]["percentage_today"], holders["Founder"]["percentage_after"]) == (88.89, 62.22)
    assert holders["New investor"]["percentage_after"] == 20.0 and holders["Option pool (available)"]["percentage_after"] == 10.0


def test_safes_convert_inside_the_pre_money(co):
    store, c = co
    fund = service.add_stakeholder(store, c, "Kestrel Fund", "investor").id
    # A pre-money SAFE with a $4M cap and a 20% discount: the cap price is $4M / the shares before the round, far
    # below the round price, so it converts at the cap.
    service.add_safe(store, c, fund, 500_000, 4_000_000, 0.2, "2025-06-01", "pre_money")
    r = model_round(load_company(store, c), 2_000_000, 8_000_000, 10, "2026-01-01")
    conversion = r["conversions"][0]
    assert conversion["conversion_price"] < r["price_per_share"] * 0.8
    # The SAFE's shares are part of the pre-money: the price is the pre-money valuation over all of those shares.
    exact = Decimal(8_000_000) / r["pre_money_shares"]
    assert r["price_per_share"] == float(round(exact, 6))
    assert r["pre_money_shares"] == 9_000_000 + r["pool_after"] + conversion["shares"]
    assert r["new_money_shares"] == int(Decimal(2_000_000) / exact)
    assert r["pool_after"] == int(Decimal("0.10") * r["post_money_shares"])


def test_waterfall_after_the_round(co):
    store, c = co
    records = load_company(store, c)
    r = model_round(records, 2_000_000, 8_000_000, 10, "2026-01-01")
    small = {row["name"]: row for row in waterfall(records, 2_000_000, "2026-01-01", r)["distribution"]}
    # A $2M exit is exactly the new investor's 1x preference: it takes all of it.
    assert small["New investor"]["proceeds"] == 2_000_000 and small["Founder"]["proceeds"] == 0
    big = {row["name"]: row for row in waterfall(records, 100_000_000, "2026-01-01", r)["distribution"]}
    assert big["New investor"]["converted"] and big["Founder"]["proceeds"] > big["New investor"]["proceeds"]
    today = {row["name"]: row for row in waterfall(records, 2_000_000, "2026-01-01")["distribution"]}
    assert "New investor" not in today and today["Founder"]["proceeds"] > 0


def test_web_mcp_cli_and_saved_scenarios(capsys, co):
    store, c = co
    store.close()
    client = TestClient(app)
    body = {"investment": 2_000_000, "pre_money": 8_000_000, "pool_percent": 10, "exit_value": 2_000_000, "as_of_date": "2026-01-01"}
    r = client.post(f"/api/companies/{c}/round-model", json=body).json()
    assert r["new_money_shares"] == 2_571_428 and r["waterfall"]["distribution"]
    assert client.post(f"/api/companies/{c}/round-model", json={"investment": 1, "pre_money": 0}).status_code == 400
    w = client.post(f"/api/companies/{c}/waterfall", json={"exit_value": 2_000_000, "as_of_date": "2026-01-01"}).json()
    assert "New investor" not in {d["name"] for d in w["distribution"]}
    saved = client.post(f"/api/companies/{c}/scenarios", json={"name": "Seed", "investment": 2_000_000, "pre_money": 8_000_000, "pool_percent": 10}).json()
    again = client.post(f"/api/companies/{c}/scenarios", json={"name": "seed", "investment": 3_000_000, "pre_money": 9_000_000}).json()
    listed = client.get(f"/api/companies/{c}/scenarios").json()
    assert saved["id"] == again["id"] and len(listed) == 1 and listed[0]["parameters"]["investment"] == 3_000_000
    assert json.loads(m.captable_model_round(c, 2_000_000, 8_000_000, 10, 0, "2026-01-01"))["pool_top_up"] == 785_714
    cli.main(["round-model", c, "--investment", "2000000", "--pre-money", "8000000", "--pool", "10", "--exit", "2000000", "--date", "2026-01-01"])
    out = capsys.readouterr().out
    assert "New money 2,571,428 shares; pool top-up 785,714" in out and "Exit at $2,000,000 after the round" in out


def test_a_round_on_a_company_with_no_shares_says_what_is_missing():
    store = CapTableStore(source="test")
    c = service.create_company(store, "Empty Labs", "2025-01-01").id
    records = load_company(store, c)
    with pytest.raises(ValueError, match="no shares on the cap table yet"):
        model_round(records, investment=2_000_000, pre_money=8_000_000, pool_percent=10)
    client = TestClient(app)
    r = client.post(f"/api/companies/{c}/round-model", json={"investment": 2000000, "pre_money": 8000000, "pool_percent": 10})
    assert r.status_code == 400 and "founders' stock" in r.json()["detail"]
