"""The clean-up for sessions started and never finished.

It failed on every run for weeks: it set a status the table does not allow. These hold the fix in place, and the
promise that came with it: a session is never thrown away, so a phone that was offline can still hand it in.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from offdays import health
from offdays.db import connect
from offdays.store import Store


@pytest.fixture
def w(tmp_path, monkeypatch):
    store = Store(connect(tmp_path / "stuck.db"))
    monkeypatch.setattr(health, "_probe_conn", store.conn)
    monkeypatch.setattr(health, "_db_ok", True)
    org = store.create_org("Nashville Dogs")
    kid = store.create_user(org, "athlete", "Ryder Cole", birth_year=2013, dominant_hand="right")
    return {"store": store, "conn": store.conn, "kid": kid}


def start(w, hours_ago):
    started = w["store"].start_session(w["kid"]["id"], "gen_squat")
    when = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
    w["conn"].execute("UPDATE sessions SET started_at = ? WHERE id = ?", (when, started["session_id"]))
    w["conn"].commit()
    return started


def row(w, started):
    return w["conn"].execute("SELECT status, abandoned_at FROM sessions WHERE id = ?", (started["session_id"],)).fetchone()


def test_it_runs_and_marks_only_sessions_left_open_for_more_than_a_day(w):
    old, fresh = start(w, 30), start(w, 2)
    assert health.clean_stuck_sessions() == {"cleaned": 1, "cutoff_hours": health.STUCK_SESSION_HOURS}
    assert row(w, old)["status"] == "open" and row(w, old)["abandoned_at"]
    assert row(w, fresh)["abandoned_at"] is None


def test_a_second_run_finds_nothing_and_they_stop_counting_as_stuck(w):
    start(w, 30)
    assert health.db_payload()["stuck_open_sessions"] == 1
    health.clean_stuck_sessions()
    assert health.clean_stuck_sessions()["cleaned"] == 0
    assert health.db_payload()["stuck_open_sessions"] == 0


def test_a_session_handed_in_late_still_counts(w):
    """A phone that was offline for two days: the work is not lost because a clean-up ran in between."""
    started = start(w, 50)
    health.clean_stuck_sessions()
    rng = random.Random(7)
    t, reps = 0, []
    for _ in range(20):
        t += max(600, int(rng.gauss(1500, 220)))
        value = 74.0 + rng.uniform(-3, 3)
        reps.append({"t_ms": t, "hand": "none", "confidence": 0.9, "rom": value, "peak": value,
                     "cycle_ms": 1150 + rng.randint(-120, 120)})
    w["store"].submit_session(w["kid"]["id"], started["session_id"], started["nonce"], duration_ms=t + 900,
                              reps=reps, mean_confidence=0.9)
    assert row(w, started)["status"] != "open"
    assert w["store"].athlete_profile(w["kid"]["id"])["recent_sessions"], "and the athlete sees it"


def test_an_athlete_is_never_shown_a_session_they_gave_up_on(w):
    start(w, 30)
    health.clean_stuck_sessions()
    assert w["store"].athlete_profile(w["kid"]["id"])["recent_sessions"] == []
