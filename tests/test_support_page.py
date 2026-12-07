"""The help page the App Store listing points at as its support URL (offdays/web/static/support.html)."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

import offdays.api as api_module

STATIC = Path(__file__).resolve().parents[1] / "offdays" / "web" / "static"
PAGE = (STATIC / "support.html").read_text(encoding="utf-8")


def test_it_is_served_without_signing_in():
    r = TestClient(api_module.app).get("/app/support.html")
    assert r.status_code == 200 and "<h1>Help</h1>" in r.text


def test_it_gives_a_way_to_reach_a_person():
    assert 'href="mailto:mkallberg@k6-labs.com' in PAGE


def test_it_never_asks_for_a_sign_in():
    assert "we never need one to help you" in PAGE


def test_the_sign_in_page_and_the_parent_page_link_to_it():
    for name in ("index.html", "parent.html"):
        assert 'href="support.html"' in (STATIC / name).read_text(encoding="utf-8"), name


def test_it_runs_no_script_and_loads_nothing_from_elsewhere():
    assert "<script" not in PAGE and "http://" not in PAGE and "https://" not in PAGE


def test_the_copy_rules():
    words = PAGE.split("<main", 1)[1]
    assert "\u2014" not in words and "\u2013" not in words and "&mdash;" not in words and "&ndash;" not in words
    assert "administrator" not in words.lower()
