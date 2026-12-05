"""How long a sign-in lasts, and ending it everywhere (offdays/signin_life.py).

What these hold in place: a code nobody uses stops working after ninety days and one in use never does, the upgrade
signed nobody out, staff with a password cannot be reached through their old short code, and signing out everywhere
ends every way in without locking out someone who has no way back.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import app_push, guardians, passwords, signin_life as L
from offdays.db import connect
from offdays.store import Store

PASSWORD = "correct horse battery staple"


@pytest.fixture
def w(tmp_path):
    store = Store(connect(tmp_path / "life.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Coach Tommy", email="tommy@example.com")
    team = store.create_team(org, "2031 Red")
    kid = store.create_user(org, "athlete", "Ryder Cole", birth_year=2013, dominant_hand="right")
    store.join_team(team["join_code"], kid["id"])
    inv = guardians.create_invite(store.conn, kid["id"], created_by=director["id"])
    parent = guardians.redeem_invite(store.conn, inv["code"], "Dana Cole", email="dana@example.com")
    parent = {**parent, "id": parent["guardian_id"]}
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "kid": kid,
           "parent": parent, "client": TestClient(api_module.app)}
    api_module._store = None


def me(w, who):
    token = who if isinstance(who, str) else w[who]["token"] if isinstance(who, str) else who["token"]
    return w["client"].get("/api/me", headers={"Authorization": f"Bearer {token}"})


def age(w, person, days, also_rule=True):
    """Make it `days` since this person's code was made or used, and since the rule arrived."""
    then = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    w["conn"].execute("UPDATE users SET created_at = ?, last_seen_at = CASE WHEN last_seen_at IS NULL THEN NULL ELSE ? END, "
                      "token_at = CASE WHEN token_at IS NULL THEN NULL ELSE ? END WHERE id = ?", (then, then, then, person["id"]))
    if also_rule:
        w["conn"].execute("UPDATE meta SET value = ? WHERE key = ?", (then, L.META_KEY))
    w["conn"].commit()


class TestNinetyDays:
    def test_a_code_in_use_keeps_working(self, w):
        assert me(w, w["kid"]).status_code == 200
        age(w, w["kid"], L.IDLE_DAYS - 1)
        assert me(w, w["kid"]).status_code == 200

    @pytest.mark.parametrize("who", ["kid", "parent", "coach"])
    def test_a_code_unused_for_ninety_days_is_switched_off_and_says_why(self, w, who):
        assert me(w, w[who]).status_code == 200                               # used once
        age(w, w[who], L.IDLE_DAYS + 1)
        r = me(w, w[who])
        assert r.status_code == 401 and r.json()["detail"] == L.EXPIRED

    def test_a_link_never_opened_also_stops_after_ninety_days(self, w):
        age(w, w["kid"], L.IDLE_DAYS + 1)
        assert me(w, w["kid"]).status_code == 401

    def test_using_it_starts_the_ninety_days_again(self, w):
        age(w, w["kid"], L.IDLE_DAYS - 5)
        assert me(w, w["kid"]).status_code == 200                             # today
        row = w["conn"].execute("SELECT last_seen_at FROM users WHERE id = ?", (w["kid"]["id"],)).fetchone()
        assert row["last_seen_at"][:10] == datetime.now(timezone.utc).isoformat()[:10]
        assert L.refusal(w["conn"], w["kid"]["id"], datetime.now(timezone.utc) + timedelta(days=L.IDLE_DAYS - 1)) == ""

    def test_a_parents_visits_count_too(self, w):
        assert me(w, w["parent"]).status_code == 200
        assert w["conn"].execute("SELECT last_seen_at FROM users WHERE id = ?", (w["parent"]["id"],)).fetchone()[0]

    def test_the_upgrade_signed_nobody_out(self, w):
        # An account made long ago and never opened, on a database that only just got the rule.
        age(w, w["kid"], 400, also_rule=False)
        assert me(w, w["kid"]).status_code == 200
        assert L.rule_started(w["conn"]) is not None

    def test_the_day_the_rule_arrived_is_set_once(self, w, tmp_path):
        first = L.rule_started(w["conn"])
        from offdays.db import migrate
        migrate(w["conn"])
        assert L.rule_started(w["conn"]) == first

    def test_a_new_link_from_the_parent_works_after_the_old_one_expired(self, w):
        age(w, w["kid"], L.IDLE_DAYS + 1)
        assert me(w, w["kid"]).status_code == 401
        guardians.set_consent(w["conn"], w["kid"]["id"], w["parent"]["id"], guardians.Scope.PARTICIPATION, True)
        link = guardians.athlete_signin_link(w["conn"], w["parent"]["id"], w["kid"]["id"])
        assert me(w, {"token": link["code"]}).status_code == 200

    def test_a_switched_off_code_is_not_counted_as_a_wrong_guess(self, w):
        age(w, w["kid"], L.IDLE_DAYS + 1)
        for _ in range(15):
            assert me(w, w["kid"]).status_code == 401, "told why every time, never locked out with a 429"


class TestStaffWithAPassword:
    def give_password(self, w, who, hours_ago):
        passwords.set_first(w["conn"], w[who]["id"], {"director": "matt@example.com", "coach": "tommy@example.com"}[who], PASSWORD)
        made = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
        w["conn"].execute("UPDATE credentials SET created_at = ? WHERE user_id = ?", (made, w[who]["id"]))
        w["conn"].commit()

    def login(self, w, email):
        r = w["client"].post("/api/login/password", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    def test_the_old_short_code_stops_working_and_says_to_use_the_password(self, w):
        self.give_password(w, "director", hours_ago=L.PASSWORD_GRACE_HOURS + 1)
        r = me(w, w["director"])
        assert r.status_code == 401 and r.json()["detail"] == L.USE_PASSWORD
        assert me(w, {"token": self.login(w, "matt@example.com")}).status_code == 200

    def test_the_page_the_password_was_made_on_keeps_working_that_day(self, w):
        self.give_password(w, "director", hours_ago=1)
        assert me(w, w["director"]).status_code == 200

    def test_staff_without_a_password_still_use_their_code(self, w):
        assert me(w, w["coach"]).status_code == 200

    def test_a_link_the_director_sends_afterwards_works(self, w):
        self.give_password(w, "coach", hours_ago=100)
        assert me(w, w["coach"]).status_code == 401
        from offdays.db import fresh_token, hash_token
        new = fresh_token(w["conn"])                                          # what re-sending a coach's link does
        w["conn"].execute("UPDATE users SET token_hash = ?, token_at = ? WHERE id = ?",
                          (hash_token(new), L.stamp(), w["coach"]["id"]))
        w["conn"].commit()
        assert me(w, {"token": new}).status_code == 200

    def test_parents_and_athletes_with_a_password_keep_their_link(self, w):
        passwords.set_first(w["conn"], w["parent"]["id"], "dana@example.com", PASSWORD)
        w["conn"].execute("UPDATE credentials SET created_at = ?", ((datetime.now(timezone.utc) - timedelta(days=9)).isoformat(),))
        w["conn"].commit()
        assert me(w, w["parent"]).status_code == 200


class TestSignOutEverywhere:
    def post(self, w, token):
        return w["client"].post("/api/me/sign-out-everywhere", headers={"Authorization": f"Bearer {token}"})

    def test_a_parent_ends_every_sign_in_and_the_phone_app_stops_getting_alerts(self, w):
        app_push.save_device(w["conn"], w["parent"]["id"], "ExponentPushToken[abcDEF123456_-xyz]", "ios")
        r = self.post(w, w["parent"]["token"])
        assert r.status_code == 200 and r.json()["signed_out"] is True and r.json()["phones_forgotten"] == 1
        assert me(w, w["parent"]).status_code == 401
        assert w["conn"].execute("SELECT COUNT(*) FROM device_tokens").fetchone()[0] == 0
        assert me(w, w["kid"]).status_code == 200, "the child is not signed out by it"

    def test_staff_with_a_password_end_every_session_and_can_sign_in_again(self, w):
        passwords.set_first(w["conn"], w["director"]["id"], "matt@example.com", PASSWORD)
        login = lambda: w["client"].post("/api/login/password", json={"email": "matt@example.com", "password": PASSWORD}).json()["token"]  # noqa: E731
        phone, laptop = login(), login()
        assert self.post(w, phone).status_code == 200
        for old in (phone, laptop, w["director"]["token"]):
            assert me(w, {"token": old}).status_code == 401
        assert me(w, {"token": login()}).status_code == 200

    def test_someone_with_no_way_back_is_not_locked_out(self, w):
        r = self.post(w, w["coach"]["token"])
        assert r.status_code == 400 and r.json()["detail"] == L.NO_WAY_BACK
        assert me(w, w["coach"]).status_code == 200

    def test_an_athlete_is_told_a_parent_does_it(self, w):
        r = self.post(w, w["kid"]["token"])
        assert r.status_code == 403 and "parent" in r.json()["detail"]
        assert me(w, w["kid"]).status_code == 200

    def test_it_needs_a_sign_in(self, w):
        assert w["client"].post("/api/me/sign-out-everywhere").status_code == 401
