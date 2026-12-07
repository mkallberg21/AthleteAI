"""More than last time (offdays/beat_last.py).

What these hold in place: it is only ever good news, it compares whole days of the athlete's own counted work, it
never points past the day's limit or at an athlete whose load is flagged, and it is said once.
"""
from __future__ import annotations

import random
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import beat_last as B
from offdays import clock
from offdays.db import connect
from offdays.drills import DRILLS_BY_KEY
from offdays.store import Store

DRILL = "gen_squat"
TODAY = clock.today()


@pytest.fixture
def w(tmp_path):
    store = Store(connect(tmp_path / "beat.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    team = store.create_team(org, "2031 Red")
    kid = store.create_user(org, "athlete", "Ryder Cole", birth_year=TODAY.year - 13, dominant_hand="right")
    store.join_team(team["join_code"], kid["id"])
    yield {"store": store, "conn": store.conn, "kid": kid, "client": TestClient(api_module.app)}
    api_module._store = None


def squats(w, n, days_ago=0, drill=DRILL):
    """One real counted session of `n` reps; moved back `days_ago` days afterwards. Returns the result."""
    store, kid = w["store"], w["kid"]
    rng = random.Random(n * 1000 + days_ago)
    started = store.start_session(kid["id"], drill)
    t, reps = 0, []
    for _ in range(n):
        t += max(600, int(rng.gauss(1500, 220)))
        value = 74.0 + rng.uniform(-3, 3)
        reps.append({"t_ms": t, "hand": "none", "confidence": 0.9, "rom": value, "peak": value,
                     "cycle_ms": 1150 + rng.randint(-120, 120)})
    result = store.submit_session(kid["id"], started["session_id"], started["nonce"], duration_ms=t + 900, reps=reps,
                                  mean_confidence=0.9)
    assert result["status"] == "counted", result
    if days_ago:
        stamp = (TODAY - timedelta(days=days_ago)).isoformat() + "T18:00:00+00:00"
        store.conn.execute("UPDATE sessions SET submitted_at = ?, completed_at = ? WHERE id = ?",
                           (stamp, stamp, started["session_id"]))
        store.conn.commit()
    return result


def live(w, drill=DRILL):
    r = w["client"].get(f"/api/drills/{drill}/last-time", headers={"Authorization": f"Bearer {w['kid']['token']}"})
    assert r.status_code == 200, r.text
    return r.json()


class TestOnTheResultScreen:
    def test_more_than_yesterday_is_said_with_the_number(self, w):
        squats(w, 10, days_ago=1)
        result = squats(w, 14)
        assert result["beat_last"] == {"more": 4, "today": 14, "last": 10, "when": "yesterday",
                                       "headline": "4 more reps than yesterday.",
                                       "detail": "You beat your own count. Nice work."}

    def test_one_more_is_one_rep(self, w):
        squats(w, 10, days_ago=1)
        assert squats(w, 11)["beat_last"]["headline"] == "1 more rep than yesterday."

    def test_fewer_or_the_same_says_nothing_at_all(self, w):
        squats(w, 12, days_ago=1)
        for n in (6, 6):                                                     # 6, then 12 in all: level, not more
            result = squats(w, n)
            assert "beat_last" not in result
            assert "fell" not in str(result).lower() and "short" not in str(result["notes"]).lower()

    def test_two_sessions_today_count_together_and_it_is_said_once(self, w):
        squats(w, 12, days_ago=1)
        assert "beat_last" not in squats(w, 8)
        assert squats(w, 8)["beat_last"]["more"] == 4                         # 16 against 12
        assert "beat_last" not in squats(w, 6), "already said today"

    def test_the_first_ever_day_has_nothing_to_beat(self, w):
        assert "beat_last" not in squats(w, 15)

    def test_last_time_is_the_last_day_on_that_drill_however_long_ago(self, w):
        squats(w, 20, days_ago=30)
        squats(w, 10, days_ago=3)
        result = squats(w, 12)
        assert result["beat_last"]["last"] == 10
        assert result["beat_last"]["when"] == (TODAY - timedelta(days=3)).strftime("%A")

    def test_the_words_for_when(self):
        today = TODAY.isoformat()
        assert B.when((TODAY - timedelta(days=1)).isoformat(), today) == "yesterday"
        assert B.when((TODAY - timedelta(days=6)).isoformat(), today) == (TODAY - timedelta(days=6)).strftime("%A")
        assert B.when((TODAY - timedelta(days=7)).isoformat(), today) == "last time"
        assert B.when((TODAY - timedelta(days=90)).isoformat(), today) == "last time"

    def test_another_drill_is_not_compared(self, w):
        squats(w, 10, days_ago=1, drill="gen_lunge")
        assert "beat_last" not in squats(w, 14)

    def test_work_that_was_not_counted_is_on_neither_side(self, w):
        squats(w, 10, days_ago=1)
        w["conn"].execute("UPDATE sessions SET status = 'review'")
        w["conn"].commit()
        assert "beat_last" not in squats(w, 14), "a session held for review is not a count to beat"

    def test_work_the_athlete_typed_in_is_on_neither_side(self, w):
        store, kid = w["store"], w["kid"]

        def typed(day, name):
            stamp = day.isoformat() + "T18:00:00+00:00"
            store.conn.execute(
                "INSERT INTO sessions(athlete_id, drill_key, nonce, started_at, submitted_at, completed_at, duration_ms, "
                "reps_total, status, self_reported) VALUES (?,?,?,?,?,?,?,?,'counted',1)",
                (kid["id"], DRILL, name, stamp, stamp, stamp, 600000, 500))
            store.conn.commit()

        typed(TODAY - timedelta(days=1), "self-typed")
        assert live(w) == {"show": False}, "500 typed reps are not a count to beat"
        assert "beat_last" not in squats(w, 14)
        typed(TODAY, "self-typed-2")
        assert B.day_total(store.conn, kid["id"], DRILL, TODAY.isoformat()) == 14, "typed reps do not help beat it either"

    def test_no_points_come_with_it(self, w):
        squats(w, 10, days_ago=1)
        result = squats(w, 14)
        assert not any("beat" in line["label"].lower() or "last" in line["label"].lower() for line in result["xp_breakdown"])
        assert result["new_badges"] == [] or all("beat" not in b["key"] for b in result["new_badges"])

    def test_a_hold_is_not_compared(self):
        assert B.applies(DRILLS_BY_KEY["gen_wall_sit"]) is False and B.applies(DRILLS_BY_KEY[DRILL]) is True


class TestForTheParentsWeek:
    def span(self):
        return TODAY - timedelta(days=7), TODAY - timedelta(days=1)

    def test_it_counts_the_days_a_drill_was_beaten(self, w):
        squats(w, 10, days_ago=9)                                             # before the week: the first count
        squats(w, 12, days_ago=6)                                             # more: a day
        squats(w, 8, days_ago=5)                                              # fewer: nothing, and nothing lost
        squats(w, 9, days_ago=4)                                              # more than the 8: a day
        squats(w, 9, days_ago=3)                                              # level: nothing
        assert B.days_beaten(w["conn"], w["kid"]["id"], *self.span()) == 2

    def test_a_first_ever_day_and_a_day_outside_the_week_are_not_counted(self, w):
        squats(w, 10, days_ago=3)
        squats(w, 14)                                                         # today: after the week
        assert B.days_beaten(w["conn"], w["kid"]["id"], *self.span()) == 0

    def test_two_drills_beaten_on_one_day_is_one_day(self, w):
        for drill in (DRILL, "gen_lunge"):
            squats(w, 10, days_ago=4, drill=drill)
            squats(w, 12, days_ago=2, drill=drill)
        assert B.days_beaten(w["conn"], w["kid"]["id"], *self.span()) == 1


class TestWhileTraining:
    def test_it_says_how_many_more_would_beat_yesterday(self, w):
        squats(w, 10, days_ago=1)
        assert live(w) == {"show": True, "to_beat": 11, "when": "yesterday"}

    def test_reps_already_done_today_come_off(self, w):
        squats(w, 10, days_ago=1)
        squats(w, 6)
        assert live(w)["to_beat"] == 5

    def test_nothing_is_shown_once_it_is_beaten_or_with_nothing_to_beat(self, w):
        assert live(w) == {"show": False}
        squats(w, 10, days_ago=1)
        squats(w, 12)
        assert live(w) == {"show": False}

    def test_never_when_beating_it_means_going_past_todays_limit(self, w):
        drill = DRILLS_BY_KEY[DRILL]
        room = B.room_today(w["store"], w["kid"]["id"], drill, TODAY.isoformat())
        assert room > 0
        squats(w, 10, days_ago=1)
        # Yesterday's total is put at exactly today's whole limit: matching it is possible, beating it is not.
        w["conn"].execute("UPDATE sessions SET reps_total = ?", (room,))
        w["conn"].commit()
        assert live(w) == {"show": False}
        w["conn"].execute("UPDATE sessions SET reps_total = ?", (room - 1,))
        w["conn"].commit()
        assert live(w) == {"show": True, "to_beat": room, "when": "yesterday"}

    def test_never_when_the_athletes_load_is_flagged(self, w, monkeypatch):
        squats(w, 10, days_ago=1)

        class Flagged:
            needs_attention = True

        monkeypatch.setattr(Store, "load_state", lambda self, athlete_id: Flagged())
        assert live(w) == {"show": False}

    def test_only_an_athlete_asks_and_only_about_a_real_drill(self, w):
        store = w["store"]
        coach = store.create_user(store.conn.execute("SELECT org_id FROM users WHERE id = ?", (w["kid"]["id"],)).fetchone()[0],
                                  "coach", "Coach Tommy")
        r = w["client"].get(f"/api/drills/{DRILL}/last-time", headers={"Authorization": f"Bearer {coach['token']}"})
        assert r.status_code == 403
        r = w["client"].get("/api/drills/not_a_drill/last-time", headers={"Authorization": f"Bearer {w['kid']['token']}"})
        assert r.status_code == 404

    def test_the_drill_page_still_answers(self, w):
        assert w["client"].get(f"/api/drills/{DRILL}").json()["key"] == DRILL
