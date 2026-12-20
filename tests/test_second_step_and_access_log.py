"""A second step for staff on a new device (offdays/second_step.py) and the record of who opened a player's
record (offdays/access_log.py)."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import access_log, guardians, invites, mailer, passwords, second_step as S, staff_mail
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

PASSWORD = "correct horse battery staple"
LAPTOP = "laptop-0123456789abcdef"
PHONE = "phone-0123456789abcdef-x"


class Recorder:
    def __init__(self):
        self.sent, self.ok = [], True

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=self.ok) if self.ok else mailer.SendResult(ok=False, error="provider down")


@pytest.fixture
def w(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, invites, guardians, staff_mail):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    monkeypatch.setattr("offdays.config.CONFIG", patched)
    monkeypatch.setattr(S, "ENABLED", True)
    store = Store(connect(tmp_path / "second.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    red = store.create_team(org, "2031 Red")
    blue = store.create_team(org, "2031 Blue")
    coach = store.create_user(org, "coach", "Coach Tommy", email="tommy@example.com")
    store.assign_staff_to_team(coach["id"], red["id"])
    kid = store.create_user(org, "athlete", "Ryder Cole", birth_year=2013, dominant_hand="right")
    store.join_team(red["join_code"], kid["id"])
    other = store.create_user(org, "athlete", "Blake Stone", birth_year=2013, dominant_hand="right")
    store.join_team(blue["join_code"], other["id"])
    inv = guardians.create_invite(store.conn, kid["id"], created_by=director["id"])
    parent = guardians.redeem_invite(store.conn, inv["code"], "Dana Cole", email="dana@example.com")
    passwords.set_first(store.conn, director["id"], "matt@example.com", PASSWORD)
    store.conn.execute("UPDATE credentials SET email_verified_at = ? WHERE user_id = ?",
                       (datetime.now(timezone.utc).isoformat(), director["id"]))
    store.conn.commit()
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "kid": kid,
           "other": other, "parent": parent, "rec": rec, "client": TestClient(api_module.app)}
    api_module._store = None


def login(w, device=LAPTOP, password=PASSWORD):
    body = {"email": "matt@example.com", "password": password}
    if device is not None:
        body["device"] = device
    return w["client"].post("/api/login/password", json=body)


def code_in(mail):
    return re.search(r"\b(\d{6})\b", mail["text"]).group(1)


def finish(w, challenge, code, device=LAPTOP):
    return w["client"].post("/api/login/second-step", json={"challenge": challenge, "code": code, "device": device})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


class TestANewDevice:
    def test_the_password_alone_does_not_sign_in_and_a_code_is_emailed(self, w):
        r = login(w)
        assert r.status_code == 200 and r.json()["second_step"] is True and "token" not in r.json()
        assert r.json()["sent_to"] == "m***@example.com"
        (mail,) = w["rec"].sent
        assert mail["to"] == "matt@example.com" and re.fullmatch(r"\d{6} is your 0FFDAYS sign-in code", mail["subject"])
        assert "If you did not just try to sign in, someone has your password" in mail["text"]

    def test_the_right_code_signs_in_and_the_device_is_not_asked_again(self, w):
        asked = login(w).json()
        r = finish(w, asked["challenge"], code_in(w["rec"].sent[-1]))
        assert r.status_code == 200 and r.json()["role"] == "director"
        assert w["client"].get("/api/me", headers=bearer(r.json()["token"])).status_code == 200
        again = login(w)
        assert "token" in again.json() and "second_step" not in again.json() and len(w["rec"].sent) == 1

    def test_another_device_is_asked(self, w):
        asked = login(w).json()
        finish(w, asked["challenge"], code_in(w["rec"].sent[-1]))
        assert login(w, device=PHONE).json().get("second_step") is True

    def test_a_wrong_code_does_not_sign_in_and_five_end_it(self, w):
        asked = login(w).json()
        real = code_in(w["rec"].sent[-1])
        wrong = "000000" if real != "000000" else "111111"
        for _ in range(S.MAX_TRIES):
            r = finish(w, asked["challenge"], wrong)
            assert r.status_code == 401 and r.json()["detail"] == S.WRONG
        assert finish(w, asked["challenge"], real).status_code in (401, 429), "the right code is too late"

    def test_the_code_works_once_and_runs_out(self, w):
        asked = login(w).json()
        real = code_in(w["rec"].sent[-1])
        assert finish(w, asked["challenge"], real).status_code == 200
        assert finish(w, asked["challenge"], real).status_code == 401
        asked = login(w, device=PHONE).json()
        w["conn"].execute("UPDATE login_challenges SET expires_at = ?", ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),))
        w["conn"].commit()
        assert finish(w, asked["challenge"], code_in(w["rec"].sent[-1]), device=PHONE).status_code == 401

    def test_the_code_is_tied_to_the_device_that_asked(self, w):
        asked = login(w).json()
        assert finish(w, asked["challenge"], code_in(w["rec"].sent[-1]), device=PHONE).status_code == 401

    def test_a_wrong_password_never_sends_a_code(self, w):
        assert login(w, password="not the password at all").status_code == 401
        assert w["rec"].sent == []

    def test_neither_the_code_nor_the_device_is_kept_in_the_clear(self, w):
        login(w)
        real = code_in(w["rec"].sent[-1])
        dump = "\n".join(w["conn"].iterdump())
        assert LAPTOP not in dump and f"'{real}'" not in dump and f"is {real}" not in dump

    def test_a_page_too_old_to_name_its_device_is_told_to_refresh(self, w):
        r = login(w, device=None)
        assert r.status_code == 401 and r.json()["detail"] == S.OUT_OF_DATE

    def test_sign_out_everywhere_makes_every_device_new_again(self, w):
        asked = login(w).json()
        token = finish(w, asked["challenge"], code_in(w["rec"].sent[-1])).json()["token"]
        assert w["client"].post("/api/me/sign-out-everywhere", headers=bearer(token)).status_code == 200
        assert login(w).json().get("second_step") is True


class TestWhenItDoesNotApply:
    def test_a_server_can_switch_it_off(self, w, monkeypatch):
        monkeypatch.setattr(S, "ENABLED", False)
        assert "token" in login(w).json() and w["rec"].sent == []

    def test_if_the_email_cannot_be_sent_the_password_alone_signs_in(self, w):
        w["rec"].ok = False
        r = login(w)
        assert r.status_code == 200 and "token" in r.json()
        assert w["conn"].execute("SELECT COUNT(*) FROM email_outbox WHERE status != 'sent'").fetchone()[0] == 0, "no empty retry"

    def test_an_address_nobody_confirmed_is_not_relied_on(self, w):
        w["conn"].execute("UPDATE credentials SET email_verified_at = NULL")
        w["conn"].commit()
        assert "token" in login(w).json() and w["rec"].sent == []

    def test_parents_and_athletes_are_not_asked(self, w):
        passwords.set_first(w["conn"], w["parent"]["guardian_id"], "dana@example.com", PASSWORD)
        w["conn"].execute("UPDATE credentials SET email_verified_at = ?", (datetime.now(timezone.utc).isoformat(),))
        w["conn"].commit()
        r = w["client"].post("/api/login/password", json={"email": "dana@example.com", "password": PASSWORD})
        assert r.status_code == 200 and "token" in r.json()


class TestWhoOpenedAPlayersRecord:
    def looks(self, w):
        return [dict(r) for r in w["conn"].execute("SELECT viewer, role, athlete_id, looks FROM access_log ORDER BY id")]

    def test_a_coach_opening_one_player_is_written_down_once_a_day_with_a_count(self, w):
        for _ in range(3):
            assert w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["coach"]["token"])).status_code == 200
        assert self.looks(w) == [{"viewer": "Coach Tommy", "role": "coach", "athlete_id": w["kid"]["id"], "looks": 3}]

    def test_looking_at_the_whole_roster_is_not(self, w):
        assert w["client"].get("/api/coach/roster", headers=bearer(w["coach"]["token"])).status_code == 200
        assert self.looks(w) == []

    def test_being_refused_is_not(self, w):
        r = w["client"].get(f"/api/athletes/{w['other']['id']}", headers=bearer(w["coach"]["token"]))
        assert r.status_code == 403 and self.looks(w) == []

    def test_an_athlete_opening_their_own_record_is_not(self, w):
        assert w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["kid"]["token"])).status_code == 200
        assert self.looks(w) == []

    def test_a_parent_sees_who_opened_their_own_childs_record_and_nobody_elses(self, w):
        w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["coach"]["token"]))
        w["client"].get(f"/api/athletes/{w['other']['id']}", headers=bearer(w["director"]["token"]))
        parent = bearer(w["parent"]["token"])
        r = w["client"].get(f"/api/guardians/athletes/{w['kid']['id']}/access-log", headers=parent)
        assert r.status_code == 200
        assert [(x["who"], x["role"], x["looks"]) for x in r.json()["looks"]] == [("Coach Tommy", "coach", 1)]
        assert w["client"].get(f"/api/guardians/athletes/{w['other']['id']}/access-log", headers=parent).status_code == 403
        assert w["client"].get(f"/api/guardians/athletes/{w['kid']['id']}/access-log",
                               headers=bearer(w["coach"]["token"])).status_code == 403

    def test_the_director_sees_the_program_and_a_coach_does_not(self, w):
        w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["coach"]["token"]))
        r = w["client"].get("/api/org/access-log", headers=bearer(w["director"]["token"]))
        assert [(x["who"], x["athlete"]) for x in r.json()["looks"]] == [("Coach Tommy", "Ryder Cole")]
        assert w["client"].get("/api/org/access-log", headers=bearer(w["coach"]["token"])).status_code == 403

    def test_the_line_still_reads_true_after_the_coach_is_gone(self, w):
        w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["coach"]["token"]))
        w["conn"].execute("DELETE FROM team_staff WHERE user_id = ?", (w["coach"]["id"],))
        w["conn"].execute("DELETE FROM memberships WHERE user_id = ?", (w["coach"]["id"],))
        w["conn"].execute("DELETE FROM users WHERE id = ?", (w["coach"]["id"],))
        w["conn"].commit()
        assert [x["who"] for x in access_log.for_athlete(w["conn"], w["kid"]["id"])] == ["Coach Tommy"]

    def test_erasing_the_player_takes_the_lines_and_old_lines_are_pruned(self, w):
        w["client"].get(f"/api/athletes/{w['kid']['id']}", headers=bearer(w["coach"]["token"]))
        w["client"].get(f"/api/athletes/{w['other']['id']}", headers=bearer(w["director"]["token"]))
        w["conn"].execute("UPDATE access_log SET day = '2020-01-01' WHERE athlete_id = ?", (w["other"]["id"],))
        w["conn"].commit()
        assert access_log.prune(w["conn"]) == 1
        guardians.erase_athlete(w["conn"], w["kid"]["id"], "all", requested_by="test")
        assert self.looks(w) == []
