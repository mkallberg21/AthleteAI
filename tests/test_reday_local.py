"""scripts/reday_local.py moves rows that were dated by the UTC calendar onto the program's calendar, and only those."""
from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

from offdays import clock
from offdays import store as store_mod
from offdays.db import connect
from offdays.store import Store
from tests.test_local_day import real_reps

spec = importlib.util.spec_from_file_location(
    "reday_local", Path(__file__).resolve().parent.parent / "scripts" / "reday_local.py")
reday = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reday)

UTC = timezone.utc
EVENING = datetime(2026, 11, 26, 3, 41, tzinfo=UTC)        # 9:41pm on the 25th in Nashville
MORNING = datetime(2026, 11, 24, 18, 56, tzinfo=UTC)       # 12:56pm on the 24th


@pytest.fixture
def old_world(tmp_path, monkeypatch):
    """A database written the old way (every day a UTC day), then looked at from Tennessee."""
    clock.set_zone("UTC")
    store = Store(connect(tmp_path / "rd.db"))
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    kid = store.create_user(org, "athlete", "Ryder Kallberg", birth_year=2013)["id"]
    for when in (MORNING, EVENING):
        monkeypatch.setattr(clock, "now_utc", lambda when=when: when)
        monkeypatch.setattr(store_mod, "_now", lambda when=when: when)
        s = store.start_session(kid, "gen_push_up")
        reps, duration = real_reps()
        out = store.submit_session(kid, s["session_id"], s["nonce"], duration_ms=duration, reps=reps, mean_confidence=0.9)
        assert out["status"] == "counted"
    clock.set_zone("America/Chicago")
    yield store, kid
    clock.set_zone("UTC")


def days(store):
    return sorted(r[0] for r in store.conn.execute("SELECT DISTINCT day FROM xp_ledger"))


def test_before_it_runs_the_evening_workout_is_on_the_wrong_day(old_world):
    store, _ = old_world
    assert days(store) == ["2026-11-24", "2026-11-26"]


def test_the_plan_names_only_the_evening_rows(old_world):
    store, _ = old_world
    moves = reday.plan(store.conn)
    assert moves and {(m[0], m[2], m[3]) for m in moves} == {("xp_ledger", "2026-11-26", "2026-11-25")}


def test_a_dry_run_changes_nothing(old_world, capsys, monkeypatch):
    store, _ = old_world
    monkeypatch.setattr("offdays.db.connect", lambda *_a, **_k: store.conn)
    assert reday.main(["reday_local.py"]) == 0
    assert days(store) == ["2026-11-24", "2026-11-26"]
    said = capsys.readouterr().out
    assert "Nothing was changed" in said and "2026-11-26 -> 2026-11-25" in said


def test_applying_it_moves_the_evening_and_leaves_the_morning(old_world):
    store, kid = old_world
    moved, skipped = reday.apply(store.conn, reday.plan(store.conn))
    assert moved >= 1 and skipped == []
    assert days(store) == ["2026-11-24", "2026-11-25"]
    from offdays.scoring import compute_streak
    assert compute_streak(store._streak_days(kid), clock.day_of(EVENING)).current == 2, "two days in a row again"


def test_running_it_twice_changes_nothing_the_second_time(old_world):
    store, _ = old_world
    reday.apply(store.conn, reday.plan(store.conn))
    assert reday.plan(store.conn) == []


def test_a_day_that_was_set_on_purpose_is_left_alone(old_world):
    """A session done offline and credited to the day it was really done does not match the UTC date of its moment."""
    store, _ = old_world
    store.conn.execute("UPDATE xp_ledger SET day = '2026-11-20' WHERE day = '2026-11-26'")
    store.conn.commit()
    assert reday.plan(store.conn) == []


def test_with_no_time_zone_set_there_is_nothing_to_do(old_world, capsys):
    clock.set_zone("UTC")
    assert reday.main(["reday_local.py", "--apply"]) == 0
    assert "nothing to move" in capsys.readouterr().out


def test_two_rows_that_would_collide_are_reported_not_guessed(old_world):
    store, kid = old_world
    cols = [r[1] for r in store.conn.execute("PRAGMA table_info(recovery_days)")]
    if "athlete_id" not in cols:
        pytest.skip("recovery_days has a different shape")
    store.conn.execute("INSERT INTO recovery_days(athlete_id, day, created_at) VALUES (?,?,?)",
                       (kid, "2026-11-25", "2026-11-25T15:00:00+00:00"))
    store.conn.execute("INSERT INTO recovery_days(athlete_id, day, created_at) VALUES (?,?,?)",
                       (kid, "2026-11-26", "2026-11-26T03:00:00+00:00"))
    store.conn.commit()
    moves = [m for m in reday.plan(store.conn) if m[0] == "recovery_days"]
    assert len(moves) == 1
    moved, skipped = reday.apply(store.conn, moves)
    assert (moved, len(skipped)) in ((0, 1), (1, 0)), "moved if the table allows it, reported if it does not"
