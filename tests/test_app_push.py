"""Notifications on the phone, for people who have the app (offdays/app_push.py).

What these hold in place: an alert reaches a phone once, never at night, never if it is old or already read, never
on a phone the person has signed out of, and no test can reach the real push service.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import app_push as P
from offdays import clock
from offdays import guardians as G
from offdays import notifications as notify
from offdays.db import connect
from offdays.store import Store

TOKEN = "ExponentPushToken[abcDEF123456_-xyz]"
OTHER = "ExponentPushToken[zzzzzzzzzzzzzzzzzzzz]"


class Service:
    """Stands in for the push service: remembers what it was handed and answers ok unless told otherwise."""

    def __init__(self):
        self.messages = []
        self.answer = lambda m: {"status": "ok"}

    def __call__(self, messages):
        self.messages.extend(messages)
        return [self.answer(m) for m in messages]


@pytest.fixture
def w(tmp_path):
    store = Store(connect(tmp_path / "push.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    team = store.create_team(org, "2031 Red")
    kid = store.create_user(org, "athlete", "Ryder Cole", birth_year=2013, dominant_hand="right")
    store.join_team(team["join_code"], kid["id"])
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "team": team["id"], "kid": kid,
           "service": Service(), "client": TestClient(api_module.app)}
    api_module._store = None


def at(hour: int) -> datetime:
    """That hour today by the program's clock."""
    local = datetime.now(clock.zone()).replace(hour=hour, minute=30, second=0, microsecond=0)
    return local.astimezone(timezone.utc)


NOON = None  # filled per test: "now" must be after the alert was made, so it is taken from the clock when needed


def alert(w, user, title="Joel White noticed", body="Three days this week.", key=None, age_hours=0.0):
    key = key or f"k{time.monotonic_ns()}"
    notify.enqueue(w["conn"], user["id"], notify.Kind.RECOGNITION, title, body, link="/app/capture.html", dedupe_key=key)
    if age_hours:
        when = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).isoformat()
        w["conn"].execute("UPDATE notifications SET created_at = ? WHERE user_id = ? AND dedupe_key = ?", (when, user["id"], key))
    w["conn"].commit()


def backdate_device(w, hours):
    when = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    w["conn"].execute("UPDATE device_tokens SET created_at = ?", (when,))
    w["conn"].commit()


def send(w, now=None):
    return P.dispatch(w["conn"], now=now or daytime_now(), post=w["service"])


def daytime_now():
    """A moment in the day that is not before anything just made: the real now when it is daytime, else 9:30 tomorrow."""
    now = datetime.now(timezone.utc)
    if P.is_daytime(now):
        return now
    nxt = at(9)
    return nxt if nxt > now else nxt + timedelta(days=1)


def headers(person):
    return {"Authorization": f"Bearer {person['token']}"}


class TestTheToken:
    @pytest.mark.parametrize("token", [TOKEN, "ExpoPushToken[abcdefghij]"])
    def test_a_real_one_is_taken(self, token):
        assert P.valid_token(token)

    @pytest.mark.parametrize("token", [
        "", "abc", "ExponentPushToken[]", "ExponentPushToken[short]", "ExponentPushToken[has space here]",
        "ExponentPushToken[abcdefghij", "https://evil.example/ExponentPushToken[abcdefghij]",
        "ExponentPushToken[" + "a" * 300 + "]", "ExponentPushToken[abc/../../def]", None, 7,
    ])
    def test_anything_else_is_not(self, token):
        assert not P.valid_token(token)


class TestSigningInOnAPhone:
    def test_the_app_registers_the_phone_for_whoever_is_signed_in(self, w):
        r = w["client"].post("/api/notifications/device", headers=headers(w["kid"]), json={"token": TOKEN, "platform": "ios"})
        assert r.status_code == 201 and r.json() == {"registered": True}
        row = w["conn"].execute("SELECT user_id, platform FROM device_tokens WHERE token = ?", (TOKEN,)).fetchone()
        assert (row["user_id"], row["platform"]) == (w["kid"]["id"], "ios")

    def test_it_needs_a_sign_in_and_a_real_token(self, w):
        assert w["client"].post("/api/notifications/device", json={"token": TOKEN}).status_code in (401, 403)
        r = w["client"].post("/api/notifications/device", headers=headers(w["kid"]), json={"token": "https://evil.example/x"})
        assert r.status_code == 400
        assert w["conn"].execute("SELECT COUNT(*) FROM device_tokens").fetchone()[0] == 0

    def test_a_phone_belongs_to_whoever_signed_in_on_it_last(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 5)
        alert(w, w["kid"], key="for-the-kid", age_hours=1)
        P.save_device(w["conn"], w["director"]["id"], TOKEN, "ios")          # a parent's phone handed over, say
        assert w["conn"].execute("SELECT COUNT(*) FROM device_tokens").fetchone()[0] == 1
        assert send(w)["sent"] == 0, "the last person's alerts do not follow the phone"
        alert(w, w["director"], title="For the director", key="d1")
        assert send(w)["sent"] == 1 and w["service"].messages[-1]["title"] == "For the director"

    def test_signing_out_stops_alerts_to_that_phone_and_only_its_owner_can(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        r = w["client"].post("/api/notifications/device/forget", headers=headers(w["director"]), json={"token": TOKEN})
        assert r.json() == {"forgotten": False}
        r = w["client"].post("/api/notifications/device/forget", headers=headers(w["kid"]), json={"token": TOKEN})
        assert r.json() == {"forgotten": True}
        alert(w, w["kid"])
        assert send(w)["sent"] == 0 and w["service"].messages == []

    def test_only_the_newest_few_phones_are_kept(self, w):
        for i in range(P.MAX_DEVICES_PER_USER + 2):
            P.save_device(w["conn"], w["kid"]["id"], f"ExponentPushToken[device{i:02d}xxxxxx]")
            w["conn"].execute("UPDATE device_tokens SET seen_at = ? WHERE token LIKE ?", (f"2026-01-{i + 1:02d}", f"%device{i:02d}%"))
        w["conn"].commit()
        P.save_device(w["conn"], w["kid"]["id"], TOKEN)
        left = [r[0] for r in w["conn"].execute("SELECT token FROM device_tokens ORDER BY seen_at")]
        assert len(left) == P.MAX_DEVICES_PER_USER and TOKEN in left and "ExponentPushToken[device00xxxxxx]" not in left


class TestWhatReachesAPhone:
    def test_an_alert_goes_to_the_phone_once_saying_what_the_app_says(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"], title="Joel White noticed", body="Three days this week.")
        assert send(w) == {"sent": 1, "held_for_morning": 0, "failed": 0, "retired": 0}
        (m,) = w["service"].messages
        assert (m["to"], m["title"], m["body"], m["data"]) == (TOKEN, "Joel White noticed", "Three days this week.", {"link": "/app/capture.html"})
        assert send(w)["sent"] == 0 and len(w["service"].messages) == 1

    def test_every_phone_a_person_has_gets_it(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        P.save_device(w["conn"], w["kid"]["id"], OTHER, "android")
        backdate_device(w, 1)
        alert(w, w["kid"])
        assert send(w)["sent"] == 2 and {m["to"] for m in w["service"].messages} == {TOKEN, OTHER}

    def test_nothing_from_before_the_phone_signed_in(self, w):
        alert(w, w["kid"], age_hours=2)
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        assert send(w)["sent"] == 0 and w["service"].messages == []

    def test_nothing_old(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 100)
        alert(w, w["kid"], key="stale", age_hours=P.MAX_AGE_HOURS + 1)
        alert(w, w["kid"], key="fresh", title="Fresh", age_hours=1)
        assert send(w)["sent"] == 1 and [m["title"] for m in w["service"].messages] == ["Fresh"]

    def test_nothing_already_read_in_the_app(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"])
        notify.mark_read(w["conn"], w["kid"]["id"], None)
        assert send(w)["sent"] == 0

    def test_someone_without_the_app_costs_nothing(self, w):
        alert(w, w["kid"])
        assert send(w) == {"sent": 0, "held_for_morning": 0, "failed": 0, "retired": 0} and w["service"].messages == []

    def test_a_parent_with_the_app_gets_the_copy_of_what_their_child_was_sent(self, w):
        invite = G.create_invite(w["conn"], w["kid"]["id"], w["director"]["id"], "dana@example.com")
        parent = G.redeem_invite(w["conn"], invite["code"], "Dana Cole", email="dana@example.com")
        P.save_device(w["conn"], parent["guardian_id"], OTHER, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"], body="Three days this week.")
        assert send(w)["sent"] == 1
        assert w["service"].messages[0]["to"] == OTHER and "Three days this week." in w["service"].messages[0]["body"]


class TestNeverAtNight:
    @pytest.mark.parametrize("hour, daytime", [(0, False), (5, False), (7, False), (8, True), (12, True), (20, True), (21, False), (23, False)])
    def test_the_day_runs_from_8am_up_to_9pm_by_the_programs_clock(self, hour, daytime):
        assert P.is_daytime(at(hour)) is daytime

    def test_what_is_made_at_night_waits_and_goes_in_the_morning(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 30)
        night = at(23)
        w["conn"].execute("UPDATE device_tokens SET created_at = ?", ((night - timedelta(hours=30)).isoformat(),))
        notify.enqueue(w["conn"], w["kid"]["id"], P_KIND, "This week's challenge: Mix It Up", "Do 3 different drills by Sunday.",
                       dedupe_key="monday")
        w["conn"].execute("UPDATE notifications SET created_at = ?", ((night - timedelta(minutes=5)).isoformat(),))
        w["conn"].commit()
        assert P.dispatch(w["conn"], now=night, post=w["service"]) == {"sent": 0, "held_for_morning": 1, "failed": 0, "retired": 0}
        assert w["service"].messages == []
        morning = night + timedelta(hours=9, minutes=30)                      # 8:30 or so the next day
        assert P.is_daytime(morning)
        assert P.dispatch(w["conn"], now=morning, post=w["service"])["sent"] == 1


P_KIND = "challenge"


class TestWhenItGoesWrong:
    def test_a_phone_the_app_was_deleted_from_is_retired(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"], key="a")
        w["service"].answer = lambda m: {"status": "error", "details": {"error": "DeviceNotRegistered"}}
        assert send(w) == {"sent": 0, "held_for_morning": 0, "failed": 1, "retired": 1}
        alert(w, w["kid"], key="b")
        w["service"].answer = lambda m: {"status": "ok"}
        assert send(w)["sent"] == 0 and len(w["service"].messages) == 1, "not tried again"

    def test_any_other_error_keeps_the_phone(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"], key="a")
        w["service"].answer = lambda m: {"status": "error", "details": {"error": "MessageRateExceeded"}}
        assert send(w)["retired"] == 0
        alert(w, w["kid"], key="b")
        w["service"].answer = lambda m: {"status": "ok"}
        assert send(w)["sent"] == 1

    def test_the_service_being_down_never_raises_and_never_repeats_the_alert_later(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"])

        def down(messages):
            raise OSError("no route to host")

        assert P.dispatch(w["conn"], now=daytime_now(), post=down)["failed"] == 1
        assert send(w)["sent"] == 0, "a late repeat is worse than none: it is still in the app"
        assert w["conn"].execute("SELECT COUNT(*) FROM notifications WHERE read_at IS NULL").fetchone()[0] == 1

    def test_two_runs_at_once_do_not_send_it_twice(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"])
        rows = P.pending(w["conn"], daytime_now())
        assert len(rows) == 1
        send(w)                                                               # the other run gets there first
        assert P.pending(w["conn"], daytime_now()) == []
        assert len(w["service"].messages) == 1

    def test_erasing_an_athlete_forgets_their_phones(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        G.erase_athlete(w["conn"], w["kid"]["id"], "all", requested_by="test")
        assert w["conn"].execute("SELECT COUNT(*) FROM device_tokens").fetchone()[0] == 0


class TestRightAfterARequest:
    def test_no_test_can_reach_the_real_service(self):
        assert P.LIVE is False

    def test_switched_off_it_does_nothing(self, w):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"])
        assert P.dispatch_soon(w["conn"]) is False

    def test_a_coachs_message_reaches_the_phone_without_waiting_for_the_hourly_run(self, w, monkeypatch):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        monkeypatch.setattr(P, "LIVE", True)
        monkeypatch.setattr(P, "is_daytime", lambda now=None: True)
        monkeypatch.setattr(P, "_http_post", w["service"])
        r = w["client"].post("/api/coach/broadcast", headers=headers(w["director"]),
                             json={"team_id": w["team"], "title": "Practice moved", "body": "Thursday at 6, field 2."})
        assert r.status_code == 200, r.text
        for _ in range(100):
            if w["service"].messages:
                break
            time.sleep(0.05)
        assert [(m["to"], m["body"]) for m in w["service"].messages] == [(TOKEN, "Thursday at 6, field 2.")]
        assert "Practice moved" in w["service"].messages[0]["title"]

    def test_a_request_that_only_reads_sends_nothing(self, w, monkeypatch):
        P.save_device(w["conn"], w["kid"]["id"], TOKEN, "ios")
        backdate_device(w, 1)
        alert(w, w["kid"])
        monkeypatch.setattr(P, "LIVE", True)
        monkeypatch.setattr(P, "is_daytime", lambda now=None: True)
        monkeypatch.setattr(P, "_http_post", w["service"])
        assert w["client"].get("/api/me", headers=headers(w["kid"])).status_code == 200
        time.sleep(0.3)
        assert w["service"].messages == []
