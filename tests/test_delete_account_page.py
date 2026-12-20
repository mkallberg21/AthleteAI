"""The account deletion page the Google Play listing points at (offdays/web/static/delete-account.html).

Play requires a web address, usable without the app, that names the app, gives the steps to ask for deletion and
says what is deleted and what is kept. These tests keep the page's promises tied to what the code does.
"""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

import offdays.api as api_module

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "offdays" / "web" / "static"
PAGE = (STATIC / "delete-account.html").read_text(encoding="utf-8")
TEXT = " ".join(re.sub(r"<[^>]+>", " ", PAGE).split())


def test_it_is_served_without_signing_in():
    r = TestClient(api_module.app).get("/app/delete-account.html")
    assert r.status_code == 200 and "Delete your 0FFDAYS account" in r.text


def test_it_names_the_app_and_who_makes_it():
    assert "0FFDAYS" in TEXT and "K6 Labs LLC" in TEXT


def test_it_gives_steps_for_every_kind_of_account():
    for heading in ("<h2>Parents</h2>", "<h2>Athletes</h2>", "<h2>Coaches and directors</h2>"):
        assert heading in PAGE
    assert "Delete my account" in TEXT and 'href="mailto:mkallberg@k6-labs.com' in PAGE


def test_the_parent_steps_match_the_button_that_exists():
    parent = (STATIC / "parent.html").read_text(encoding="utf-8")
    assert ">Delete my account</button>" in parent and "Type DELETE to confirm" in parent
    assert "/api/guardians/erase-account" in parent


def test_the_backup_window_it_states_is_the_one_the_backup_job_keeps():
    keep = re.search(r'KEEP_DAYS="\$\{KEEP_DAYS:-(\d+)\}"', (ROOT / "infra" / "backup.sh").read_text(encoding="utf-8"))
    assert keep and f"at most {keep.group(1)} days" in TEXT
    privacy = " ".join((STATIC / "privacy.html").read_text(encoding="utf-8").split())
    assert f"at most {keep.group(1)} days" in privacy and "encrypted backups" not in privacy


def test_what_it_says_an_athlete_erasure_removes_is_what_the_code_removes():
    src = (ROOT / "offdays" / "guardians.py").read_text(encoding="utf-8")
    body = src.split("def erase_athlete(", 1)[1]
    for table in ("sessions", "rep_events", "xp_ledger", "badges", "challenge_wins", "wellness_checkins",
                  "recovery_days", "notifications"):
        assert f"DELETE FROM {table} " in body, table


def test_the_pages_people_already_use_link_to_it():
    for name in ("index.html", "parent.html", "privacy.html", "support.html"):
        assert 'href="delete-account.html"' in (STATIC / name).read_text(encoding="utf-8"), name


def test_it_runs_no_script_and_loads_nothing_from_elsewhere():
    assert "<script" not in PAGE and "http://" not in PAGE and "https://" not in PAGE


def test_the_copy_rules():
    words = PAGE.split("<main", 1)[1]
    assert "\u2014" not in words and "\u2013" not in words and "&mdash;" not in words and "&ndash;" not in words
    assert "administrator" not in words.lower()
    assert not re.search(r"\b(he|she|him|her|his|hers)\b", TEXT, re.I)


class TestTheStoreRulesForChildren:
    """The privacy policy says the app follows Google Play's Families Policy and Apple's children's privacy rules.
    These keep the specific promises true of the app as built."""

    PRIVACY = " ".join((STATIC / "privacy.html").read_text(encoding="utf-8").split())

    def test_the_policy_names_both_stores_rules(self):
        assert "Families Policy" in self.PRIVACY and "guideline 5.1.4" in self.PRIVACY and "COPPA" in self.PRIVACY

    def test_the_android_app_cannot_ask_for_the_ad_id_location_or_phone_number(self):
        import json
        app = json.loads((ROOT / "mobile-expo" / "app.json").read_text(encoding="utf-8"))["expo"]["android"]
        blocked, wanted = set(app["blockedPermissions"]), set(app["permissions"])
        for perm in ("com.google.android.gms.permission.AD_ID", "android.permission.ACCESS_FINE_LOCATION",
                     "android.permission.ACCESS_COARSE_LOCATION", "android.permission.READ_PHONE_NUMBERS",
                     "android.permission.READ_PHONE_STATE"):
            assert perm in blocked and perm not in wanted, perm

    def test_the_app_has_no_advertising_or_analytics_package(self):
        import json
        deps = json.loads((ROOT / "mobile-expo" / "package.json").read_text(encoding="utf-8"))["dependencies"]
        assert not [d for d in deps if re.search(r"ads|admob|analytics|firebase|sentry|segment|amplitude|mixpanel|facebook", d, re.I)]

    def test_no_page_asks_for_location(self):
        for page in STATIC.glob("*.html"):
            assert "geolocation" not in page.read_text(encoding="utf-8"), page.name
        for js in STATIC.glob("*.js"):
            assert "navigator.geolocation" not in js.read_text(encoding="utf-8"), js.name

    def test_the_section_it_points_to_exists(self):
        assert "<h2>Who else handles the data</h2>" in self.PRIVACY and "&ldquo;Who else handles the data&rdquo; above" in self.PRIVACY
