"""Families: a director or coach adds another parent's email when the first parent has not signed the athlete up."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import contacts as C
from offdays import guardians as G
from offdays import invites, mailer
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

URL = "/api/coach/families/parent"
STATIC = Path(__file__).resolve().parent.parent / "offdays" / "web" / "static"


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: r)
    return r


@pytest.fixture
def w(tmp_path, monkeypatch, rec):
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, invites, G):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    store = Store(connect(tmp_path / "sp.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Joel White")
    mike = store.create_user(org, "coach", "Coach Mike")
    red = store.create_team(org, "2031 Red", "2026")
    blue = store.create_team(org, "2031 Blue", "2026")
    store.assign_staff_to_team(coach["id"], red["id"])
    store.assign_staff_to_team(mike["id"], blue["id"])
    kids = {}
    for key, name, team in (("ryder", "Ryder Cole", red), ("robin", "Robin Cole", blue), ("sam", "Sam Lee", red)):
        kids[key] = store.create_user(org, "athlete", name, birth_year=2013, dominant_hand="right")
        store.join_team(team["join_code"], kids[key]["id"])
    for key in ("ryder", "robin"):       # one parent on the roster for both Cole children
        C.upsert(store.conn, org_id=org, athlete_id=kids[key]["id"], name="Dana Cole", email="dana@example.com")
    other = store.create_org("Other Club", sport="lacrosse")
    other_dir = store.create_user(other, "director", "Other Dir")
    other_kid = store.create_user(other, "athlete", "Else Where", birth_year=2013)
    store.conn.commit()
    out = {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "mike": mike,
           "other_dir": other_dir, "other_kid": other_kid, "client": TestClient(api_module.app), **kids}
    yield out
    api_module._store = None


def h(w, who):
    return {"Authorization": f"Bearer {w[who]['token']}"}


def release(w):
    w["conn"].execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (w["org"],))
    w["conn"].commit()


def add(w, kid="ryder", email="pat@example.com", who="director", **more):
    return w["client"].post(URL, headers=h(w, who), json={"athlete_id": w[kid]["id"], "email": email, **more})


def live_invites(w, kid):
    return sorted(r["email"] or "" for r in w["conn"].execute(
        "SELECT email FROM guardian_invites WHERE athlete_id = ? AND redeemed_at IS NULL AND revoked_at IS NULL",
        (w[kid]["id"],)))


def row(w, kid, who="director"):
    fam = w["client"].get("/api/coach/families", headers=h(w, who)).json()
    return next(a for a in fam["athletes"] if a["athlete_id"] == w[kid]["id"])


class TestAddingASecondParent:
    def test_the_new_parent_is_on_file_and_invited_and_the_first_invite_still_works(self, w, rec):
        release(w)
        first = w["client"].post("/api/coach/families/nudge", headers=h(w, "director"), json={"athlete_id": w["ryder"]["id"]})
        assert first.status_code == 201 and first.json()["email"] == "dana@example.com"
        r = add(w, name="Pat Cole")
        assert r.status_code == 201, r.text
        out = r.json()
        assert out["email"] == "pat@example.com" and out["emailed"] is True
        assert live_invites(w, "ryder") == ["dana@example.com", "pat@example.com"], "both parents hold a working invite"
        assert [m["to"] for m in rec.sent] == ["dana@example.com", "pat@example.com"]
        mail = rec.sent[-1]
        assert out["link"] in mail["text"] and f'href="{out["link"]}"' in mail["html"], "the link is a real link"
        saved = w["conn"].execute("SELECT name, source FROM guardian_contacts WHERE athlete_id = ? AND email = ?",
                                  (w["ryder"]["id"], "pat@example.com")).fetchone()
        assert (saved["name"], saved["source"]) == ("Pat Cole", "roster")

    def test_either_parent_can_then_sign_the_athlete_up(self, w):
        code = add(w).json()["code"]
        made = G.redeem_invite(w["conn"], code, "Pat Cole", email="pat@example.com")
        kids = {r["athlete_id"] for r in w["conn"].execute("SELECT athlete_id FROM guardians WHERE guardian_id = ?", (made["guardian_id"],))}
        assert w["ryder"]["id"] in kids
        assert row(w, "ryder")["stage"] not in ("no_parent", "invite_unsent", "invited")

    def test_while_email_is_held_nothing_is_sent_and_the_message_is_handed_back(self, w, rec):
        out = add(w).json()
        assert out["emailed"] is False and out["smtp_configured"] is False and rec.sent == []
        assert out["link"].startswith("https://app.0ffdays.com/") and out["link"] in out["text"] and out["subject"]
        assert w["conn"].execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0] == 0

    def test_a_brother_or_sister_under_the_same_parent_gets_the_new_parent_too(self, w):
        out = add(w).json()
        assert sorted(out["covers"]) == ["Robin Cole", "Ryder Cole"], "one invite covers the family"
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_contacts WHERE athlete_id = ? AND email = 'pat@example.com'",
                                 (w["robin"]["id"],)).fetchone()[0] == 1
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_contacts WHERE athlete_id = ? AND email = 'pat@example.com'",
                                 (w["sam"]["id"],)).fetchone()[0] == 0

    def test_a_coach_adding_one_does_not_reach_a_sibling_on_a_team_they_do_not_run(self, w):
        assert add(w, who="coach").status_code == 201
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_contacts WHERE athlete_id = ? AND email = 'pat@example.com'",
                                 (w["robin"]["id"],)).fetchone()[0] == 0

    def test_an_athlete_with_no_parent_on_file_gets_a_first_one(self, w):
        assert row(w, "sam")["stage"] == "no_parent"
        assert add(w, "sam", "lee@example.com").status_code == 201
        after = row(w, "sam")
        assert after["stage"] == "invited" and after["parent_email"] == "lee@example.com"

    def test_the_address_is_tidied(self, w):
        assert add(w, email="  Pat@Example.COM ").json()["email"] == "pat@example.com"


class TestWhatIsRefused:
    def test_the_same_address_twice(self, w):
        assert add(w, email="DANA@example.com").status_code == 409
        add(w)
        assert add(w).status_code == 409
        assert live_invites(w, "ryder") == ["pat@example.com"]

    def test_something_that_is_not_an_address(self, w):
        for bad in ("pat", "pat@", "@example.com", "pat example.com"):
            assert add(w, email=bad).status_code in (400, 422), bad
        assert live_invites(w, "ryder") == []

    def test_more_than_three_addresses(self, w):
        assert add(w, email="two@example.com").status_code == 201
        assert add(w, email="three@example.com").status_code == 201
        r = add(w, email="four@example.com")
        assert r.status_code == 409 and "3 parent addresses" in r.json()["detail"]

    def test_an_address_that_bounced_or_unsubscribed(self, w, monkeypatch):
        monkeypatch.setattr(mailer, "is_suppressed", lambda conn, email: email == "pat@example.com")
        assert add(w).status_code == 400 and live_invites(w, "ryder") == []

    def test_someone_elses_athlete_or_team(self, w):
        r = w["client"].post(URL, headers=h(w, "director"), json={"athlete_id": w["other_kid"]["id"], "email": "pat@example.com"})
        assert r.status_code == 403
        assert add(w, who="other_dir").status_code == 403
        assert add(w, "robin", who="coach").status_code == 403, "Robin is on a team this coach does not run"
        assert w["client"].post(URL, headers=h(w, "director"), json={"athlete_id": 999999, "email": "pat@example.com"}).status_code == 404

    def test_an_athlete_cannot_add_a_parent(self, w):
        assert add(w, who="ryder").status_code in (401, 403)
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_contacts WHERE email = 'pat@example.com'").fetchone()[0] == 0


class TestTheFamiliesList:
    def test_every_parent_on_file_is_listed_first_one_first(self, w):
        add(w, name="Pat Cole")
        r = row(w, "ryder")
        assert r["parent_email"] == "dana@example.com", "the first parent stays the first"
        assert [(p["name"], p["email"], p["signed_up"]) for p in r["parents"]] == [
            ("Dana Cole", "dana@example.com", False), ("Pat Cole", "pat@example.com", False)]
        assert r["can_add_parent"] is True
        add(w, email="three@example.com")
        assert row(w, "ryder")["can_add_parent"] is False

    def test_a_parent_who_signed_up_is_marked(self, w):
        G.redeem_invite(w["conn"], add(w).json()["code"], "Pat Cole", email="pat@example.com")
        by = {p["email"]: p["signed_up"] for p in row(w, "ryder")["parents"]}
        assert by == {"dana@example.com": False, "pat@example.com": True}

    def test_a_coach_sees_only_their_own_teams_parents(self, w):
        fam = w["client"].get("/api/coach/families", headers=h(w, "coach")).json()
        assert {a["display_name"] for a in fam["athletes"]} == {"Ryder Cole", "Sam Lee"}


class TestResendingToOneParent:
    def nudge(self, w, **body):
        return w["client"].post("/api/coach/families/nudge", headers=h(w, "director"), json={"athlete_id": w["ryder"]["id"], **body})

    def test_resending_to_the_second_leaves_the_firsts_invite_alone(self, w):
        self.nudge(w)
        add(w)
        again = self.nudge(w, email="pat@example.com")
        assert again.status_code == 201 and again.json()["email"] == "pat@example.com"
        assert live_invites(w, "ryder") == ["dana@example.com", "pat@example.com"], "one live invite per parent"

    def test_resending_to_the_first_leaves_the_seconds_invite_alone(self, w):
        add(w)
        assert self.nudge(w).json()["email"] == "dana@example.com"
        self.nudge(w)
        assert live_invites(w, "ryder") == ["dana@example.com", "pat@example.com"]

    def test_an_address_that_is_not_on_file_is_refused(self, w):
        assert self.nudge(w, email="stranger@example.com").status_code == 404
        assert live_invites(w, "ryder") == []


class TestTheScreen:
    def test_the_families_tab_has_the_form_and_the_buttons(self):
        page = (STATIC / "coach.html").read_text(encoding="utf-8")
        for needle in ('id="fam-add-box"', 'id="fam-add-email"', "Add and invite", "data-add-parent", "Add another parent",
                       "/api/coach/families/parent", "data-nudge-email", "whichever of them opens it first"):
            assert needle in page, needle
        assert page.index('id="fam-add-box"') < page.index('id="families"'), "outside the list, so a refresh does not wipe it"
