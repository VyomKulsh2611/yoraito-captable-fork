"""Tests for yoraito-captable web app."""

import sys
from pathlib import Path

sys.path.insert(0, "src")

from fastapi.testclient import TestClient
from yoraito_captable.web.app import app

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"


def test_index_page():
    response = client.get("/")
    assert response.status_code == 200
    assert "yoraito-captable" in response.text


def test_index_page_runs_under_the_desktop_csp():
    """The desktop shell serves every page with script-src 'self': an inline script never runs there."""
    import re
    html = client.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline <script> is blocked by the desktop CSP"
    assert not re.search(r"\son[a-z]+\s*=", html), "inline on...= handlers are blocked by the desktop CSP"
    assert '<script src="/static/app.js"></script>' in html
    assert client.get("/static/app.js").status_code == 200



def test_create_company():
    response = client.post("/api/companies", data={"name": "Test Corp", "jurisdiction": "US"})
    assert response.status_code == 200
    data = response.json()
    assert data["name"] == "Test Corp"
    assert "id" in data


def test_list_companies():
    client.post("/api/companies", data={"name": "Test Corp 2"})
    response = client.get("/api/companies")
    assert response.status_code == 200
    data = response.json()
    assert len(data) >= 1


def test_ownership():
    res = client.post("/api/companies", data={"name": "Own Test Corp"})
    company_id = res.json()["id"]
    response = client.get(f"/api/ownership/{company_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["company_id"] == company_id
    assert "stakeholders" in data
