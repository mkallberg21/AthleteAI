"""The program the app store reviewers sign in to (scripts/review_account.py).

A reviewer must get in with an email and a password and nothing else (no emailed code), see a parent page and a
training screen with something in them, and find "Delete my account". The program must not show up as a customer
or put made-up athletes on a real child's board, and it must come back with the same sign-ins after the pilot wipe.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import crm as crm_mod
from offdays import guardians as guardians_mod
from offdays import leaderboard as leaderboard_mod
from offdays import pilot_wipe
from offdays.db import connect
from offdays.internal_programs import REVIEW_PROGRAM, is_internal
from offdays.store import Store

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("review_account", ROOT / "scripts" / "review_account.py")
review = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(review)

CREDS = {"universal": {"email": "review.director@example.com", "password": "Review-universal-pass-1"},
         "parent": {"email": "review.parent@example.com", "password": "Review-parent-pass-1"},
         "athlete": {"email": "review.athlete@example.com", "password": "Review-athlete-pass-1"}}


def _store() -> Store:
    return api_module._store


def _made() -> int:
    out = review.ensure(_store(), CREDS)
    return out["org_id"]


def _login(who: str) -> dict:
    r = TestClient(api_module.app).post("/api/login/password", json={**{k: CREDS[who][k] for k in ("email", "password")},
                                                                      "device": "review-device-0123456789"})
    assert r.status_code == 200, r.text
    return r.json()


def test_running_it_again_makes_nothing_new():
    org = _made()
    again = review.ensure(_store(), CREDS)
    assert again["org_id"] == org and again["made"] is None
    assert _store().conn.execute("SELECT COUNT(*) FROM organizations WHERE name = ?", (REVIEW_PROGRAM,)).fetchone()[0] == 1


def test_the_parent_signs_in_with_email_and_password_alone_and_has_said_yes():
    org = _made()
    out = _login("parent")
    assert out["role"] == "guardian" and out["org_id"] == org and "second_step" not in out
    child = _store().conn.execute(
        "SELECT athlete_id FROM guardians WHERE guardian_id = ?", (out["athlete_id"],)).fetchone()
    assert child is not None
    assert guardians_mod.has_consent(_store().conn, child[0], guardians_mod.Scope.PARTICIPATION)


def test_the_athlete_signs_in_and_has_training_to_look_at():
    org = _made()
    out = _login("athlete")
    assert out["role"] == "athlete" and out["org_id"] == org
    counted = _store().conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE athlete_id = ? AND status = 'counted'", (out["athlete_id"],)).fetchone()[0]
    assert counted >= 3
    me = TestClient(api_module.app).get("/api/me", headers={"Authorization": f"Bearer {out['token']}"})
    assert me.status_code == 200, me.text


def test_every_session_it_makes_counts():
    org = _made()
    statuses = {r[0] for r in _store().conn.execute(
        "SELECT DISTINCT s.status FROM sessions s JOIN users u ON u.id = s.athlete_id WHERE u.org_id = ?", (org,))}
    assert statuses == {"counted"}


def test_it_sends_no_email_and_holds_email():
    before = _store().conn.execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0]
    org = _made()
    assert _store().conn.execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0] == before
    assert _store().conn.execute("SELECT mail_hold FROM organizations WHERE id = ?", (org,)).fetchone()[0] == 1
    emails = [r[0] for r in _store().conn.execute("SELECT email FROM users WHERE org_id = ? AND email <> ''", (org,))]
    assert emails and all(e.endswith("@example.com") for e in emails)


def test_it_is_not_a_customer_and_not_on_any_board_across_programs():
    org = _made()
    conn = _store().conn
    assert is_internal(REVIEW_PROGRAM)
    assert org not in [r["id"] for r in admin_mod._real_programs(conn)]
    assert org not in [r["id"] for r in crm_mod._customers(conn)]
    ours = {r[0] for r in conn.execute("SELECT id FROM users WHERE org_id = ? AND role = 'athlete'", (org,))}
    conn.execute("INSERT OR IGNORE INTO athlete_sports(athlete_id, sport, seasons, updated_at) "
                 "SELECT id, 'lacrosse', '', '2026-12-01' FROM users WHERE org_id = ? AND role = 'athlete'", (org,))
    conn.commit()
    for window in ("week", "month", "all"):
        board = leaderboard_mod.leaderboard_sport_wide(conn, "lacrosse", board="xp", window=window, limit=500)
        assert not ours & {int(r["athlete_id"]) for r in board}, window


def test_after_the_pilot_wipe_it_comes_back_with_the_same_sign_ins(tmp_path):
    store = Store(connect(tmp_path / "x.db"))
    review.ensure(store, CREDS)
    pilot_wipe.wipe(store.conn)
    assert store.conn.execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 0
    out = review.ensure(store, CREDS)
    assert out["made"] is not None
    for who in ("universal", "parent", "athlete"):
        assert review.passwords_mod.verify_login(store.conn, CREDS[who]["email"], CREDS[who]["password"])


def test_the_sign_ins_are_kept_beside_the_database_and_reused(tmp_path):
    path = review.creds_path(tmp_path / "offdays.db")
    assert path.parent == tmp_path
    first = review.load_or_make_creds(path)
    assert review.load_or_make_creds(path) == first
    for who in ("universal", "parent", "athlete"):
        assert len(first[who]["password"]) >= 12 and first[who]["email"].endswith("@example.com")


def test_it_is_rebuilt_right_after_the_pilot_wipe():
    cron = (ROOT / "infra" / "crontab.offdays").read_text(encoding="utf-8")
    wipe = next(line for line in cron.splitlines() if "wipe_pilot.py --on 2027-01-01 --go" in line)
    rebuild = next(line for line in cron.splitlines() if "scripts/review_account.py" in line and not line.startswith("#"))
    assert wipe.split()[:5] == ["30", "6", "1", "1", "*"] and rebuild.split()[:5] == ["45", "6", "1", "1", "*"]


def test_no_sign_in_is_in_the_repo():
    text = (ROOT / "scripts" / "review_account.py").read_text(encoding="utf-8")
    assert "Review-" in text and "token_urlsafe" in text  # made on the server, never written here
    notes = (ROOT / "mobile" / "REVIEWER_NOTES.md").read_text(encoding="utf-8")
    assert "review_account.py --show" in notes and "[PASTE" in notes


class TestTheUniversalSignIn:
    """One email and password, then a tap to see the app as the director, a coach, a parent or an athlete."""

    def test_it_signs_in_with_no_emailed_code_and_says_it_is_the_review_account(self):
        org = _made()
        out = _login("universal")
        assert out["role"] == "director" and out["org_id"] == org and out["review"] is True
        assert "second_step" not in out
        verified = _store().conn.execute("SELECT email_verified_at FROM credentials WHERE email = ?",
                                         (CREDS["universal"]["email"],)).fetchone()[0]
        assert verified is None, "a confirmed address would turn on the emailed second step a reviewer cannot read"

    def test_it_views_the_app_as_every_role_and_back(self):
        org = _made()
        c = TestClient(api_module.app)
        token = _login("universal")["token"]
        homes = {}
        for role, want in (("coach", "coach"), ("parent", "guardian"), ("athlete", "athlete"), ("director", "director")):
            r = c.post("/api/review/view-as", json={"role": role}, headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 200, r.text
            out = r.json()
            assert out["role"] == want and out["org_id"] == org and out["review"] is True
            homes[role] = out["home"]
            token = out["token"]  # each view can switch on to the next
            assert c.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert homes == {"coach": "coach.html", "parent": "parent.html", "athlete": "capture.html",
                         "director": "coach.html"}

    def test_the_parent_and_athlete_views_are_the_same_child(self):
        _made()
        c = TestClient(api_module.app)
        h = {"Authorization": f"Bearer {_login('universal')['token']}"}
        parent = c.post("/api/review/view-as", json={"role": "parent"}, headers=h).json()
        athlete = c.post("/api/review/view-as", json={"role": "athlete"}, headers=h).json()
        linked = _store().conn.execute("SELECT 1 FROM guardians WHERE guardian_id = ? AND athlete_id = ?",
                                       (parent["athlete_id"], athlete["athlete_id"])).fetchone()
        assert linked is not None

    def test_nobody_in_a_real_program_can_use_it(self):
        _made()
        c = TestClient(api_module.app)
        made = c.post("/api/orgs", json={"name": "Real Club", "sport": "lacrosse", "accept_terms": True,
                                         "director_name": "Dana"}).json()
        h = {"Authorization": f"Bearer {made['director']['token']}"}
        for role in ("director", "coach", "parent", "athlete"):
            assert c.post("/api/review/view-as", json={"role": role}, headers=h).status_code == 403
        assert c.post("/api/review/view-as", json={"role": "parent"}).status_code == 401

    def test_a_program_named_almost_the_same_is_refused(self):
        c = TestClient(api_module.app)
        made = c.post("/api/orgs", json={"name": "0FFDAYS App Review Club", "sport": "lacrosse", "accept_terms": True,
                                         "director_name": "Dana"}).json()
        h = {"Authorization": f"Bearer {made['director']['token']}"}
        assert c.post("/api/review/view-as", json={"role": "parent"}, headers=h).status_code == 403

    def test_the_page_shows_the_bar_only_for_the_review_account(self):
        js = (ROOT / "offdays" / "web" / "static" / "api.js").read_text(encoding="utf-8")
        index = (ROOT / "offdays" / "web" / "static" / "index.html").read_text(encoding="utf-8")
        assert "localStorage.getItem(REVIEW_KEY) === '1'" in js and "if (!t) markReview(false);" in js
        assert "markReview(!!body.review);" in index
