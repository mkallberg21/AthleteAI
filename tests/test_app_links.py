"""Which links open the phone app (offdays/app_links.py)."""
from __future__ import annotations

from fastapi.testclient import TestClient

import offdays.api as api_module

PATH = "/.well-known/apple-app-site-association"


def test_with_no_team_id_the_site_claims_no_app(monkeypatch):
    monkeypatch.delenv("OFFDAYS_APPLE_TEAM_ID", raising=False)
    assert TestClient(api_module.app).get(PATH).status_code == 404


def test_a_team_id_that_does_not_look_like_one_is_not_published(monkeypatch):
    for bad in ("abc", "ABCDE12345; DROP", "abcde12345", "ABCDE123456"):
        monkeypatch.setenv("OFFDAYS_APPLE_TEAM_ID", bad)
        assert TestClient(api_module.app).get(PATH).status_code == 404, bad


def test_with_a_team_id_only_the_pages_a_family_is_sent_open_the_app(monkeypatch):
    monkeypatch.setenv("OFFDAYS_APPLE_TEAM_ID", "ABCDE12345")
    r = TestClient(api_module.app).get(PATH)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    (detail,) = r.json()["applinks"]["details"]
    assert detail["appIDs"] == ["ABCDE12345.com.offdays.app"]
    assert [c["/"] for c in detail["components"]] == ["/app/index.html", "/app/parent.html"]
    assert "coach" not in r.text, "the dashboard stays in the browser"
