"""Every test gets its own data folder, so no test reads or writes the user's ~/.yoraito."""

import pytest


@pytest.fixture(autouse=True)
def yoraito_home(tmp_path, monkeypatch):
    home = tmp_path / "yoraito-home"
    monkeypatch.setenv("YORAITO_HOME", str(home))
    return home


def ui_text(client):
    """The UI as the browser gets it: index.html plus the script it loads (static/app.js)."""
    return client.get("/").text + client.get("/static/app.js").text
