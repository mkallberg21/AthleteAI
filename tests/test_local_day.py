"""A workout is dated by the program's calendar, not the UTC one.

A director in the US did a workout at 9:41pm on November 25 and saw it dated November 26: every "day" in the app was the
UTC day. offdays/clock.py is now the one place that knows the program's time zone. These tests run the app as a program
in Tennessee (America/Chicago) and walk the clock across the hours where the two calendars disagree.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from offdays import clock
from offdays import store as store_mod
from offdays.db import connect
from offdays.store import Store

PKG = Path(store_mod.__file__).parent
UTC = timezone.utc


@pytest.fixture
def chicago():
    before = clock.zone_name()
    clock.set_zone("America/Chicago")
    yield
    clock.set_zone(before)


@pytest.fixture
def at(monkeypatch):
    """Set what time it is, everywhere: `at(datetime(...))`."""
    def move(when: datetime):
        monkeypatch.setattr(clock, "now_utc", lambda: when)
        monkeypatch.setattr(store_mod, "_now", lambda: when)
    return move


@pytest.fixture
def world(tmp_path, chicago):
    store = Store(connect(tmp_path / "tz.db"))
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    kid = store.create_user(org, "athlete", "Ryder Kallberg", birth_year=2013)
    return store, kid["id"]


def real_reps(n=20):
    """Reps with the unevenness of a person: the integrity check rejects a set that is perfectly regular."""
    out, t = [], 2000
    for i in range(n):
        gap = 2300 + (i * 137) % 500
        t += gap
        out.append({"t_ms": t, "hand": "none", "confidence": 0.9, "peak": 150 + (i * 7) % 11,
                    "rom": 74 + (i * 5) % 13, "cycle_ms": gap})
    return out, t + 3000


def train(store, kid, drill="gen_push_up", reps=20):
    s = store.start_session(kid, drill)
    payload, duration = real_reps(reps)
    out = store.submit_session(kid, s["session_id"], s["nonce"], duration_ms=duration, reps=payload,
                               mean_confidence=0.9, client_version="web-0.1.0")
    assert out["status"] == "counted", out["notes"]
    return out


# 9:41pm on Wednesday November 25 in Nashville is 03:41 on Thursday the 26th in UTC.
EVENING = datetime(2026, 11, 26, 3, 41, tzinfo=UTC)


class TestTheClock:
    def test_an_evening_in_tennessee_is_still_that_day(self, chicago):
        assert clock.day_of(EVENING) == date(2026, 11, 25)
        assert clock.day_of(datetime(2026, 11, 26, 5, 59, tzinfo=UTC)) == date(2026, 11, 25)   # 11:59pm
        assert clock.day_of(datetime(2026, 11, 26, 6, 0, tzinfo=UTC)) == date(2026, 11, 26)    # midnight

    def test_summer_time_is_followed(self, chicago):
        assert clock.day_of(datetime(2026, 7, 5, 4, 59, tzinfo=UTC)) == date(2026, 7, 4)       # 11:59pm CDT
        assert clock.day_of(datetime(2026, 7, 5, 5, 0, tzinfo=UTC)) == date(2026, 7, 5)

    def test_a_time_with_no_zone_is_utc_like_everything_stored(self, chicago):
        assert clock.day_of(datetime(2026, 11, 26, 3, 41)) == date(2026, 11, 25)

    def test_unset_is_utc_so_nothing_changes_for_a_deployment_that_has_not_chosen(self):
        clock.set_zone(None)
        try:
            assert clock.zone_name() == "UTC" and clock.day_of(EVENING) == date(2026, 11, 26)
        finally:
            clock.set_zone("UTC")

    def test_a_typo_in_the_setting_falls_back_to_utc_and_does_not_stop_the_app(self):
        try:
            clock.set_zone("America/Nashvile")
            assert clock.zone_name() == "UTC"
        finally:
            clock.set_zone("UTC")

    def test_sql_has_the_same_idea_of_a_day(self, world):
        store, _ = world
        row = store.conn.execute(
            "SELECT local_day(?) AS d, local_hour(?) AS h, local_day('2026-11-25') AS plain, local_day(NULL) AS none, "
            "local_day('2026-11-26T03:41:17Z') AS z",
            (EVENING.isoformat(), EVENING.isoformat())).fetchone()
        assert (row["d"], row["h"], row["plain"], row["none"], row["z"]) == ("2026-11-25", 21, "2026-11-25", None, "2026-11-25")


class TestAnEveningWorkout:
    def test_it_is_dated_the_day_it_was_done(self, world, at):
        store, kid = world
        at(EVENING)
        out = train(store, kid)
        assert out["status"] == "counted" and out["counted_for_day"] == "2026-11-25"
        assert [r[0] for r in store.conn.execute("SELECT DISTINCT day FROM xp_ledger")] == ["2026-11-25"]
        log = store.drill_log(kid, 7)
        assert [s["day"] for s in log["sessions"]] == ["2026-11-25"]

    def test_the_timestamp_itself_is_still_utc(self, world, at):
        store, kid = world
        at(EVENING)
        train(store, kid)
        assert store.conn.execute("SELECT submitted_at FROM sessions").fetchone()[0].startswith("2026-11-26T03:41")

    def test_a_phone_that_reports_its_own_finish_time_is_dated_the_same_way(self, world, at):
        store, kid = world
        at(EVENING + timedelta(minutes=2))
        s = store.start_session(kid, "gen_push_up")
        reps, duration = real_reps()
        out = store.submit_session(kid, s["session_id"], s["nonce"], duration_ms=duration, reps=reps, mean_confidence=0.9,
                                   completed_at="2026-11-26T03:41:17.000Z")
        assert out["status"] == "counted" and out["counted_for_day"] == "2026-11-25"

    def test_evening_then_the_next_morning_is_two_days_in_a_row_not_one(self, world, at):
        store, kid = world
        at(EVENING)                                              # Wednesday 9:41pm
        train(store, kid)
        at(datetime(2026, 11, 26, 14, 0, tzinfo=UTC))            # Thursday 8:00am
        train(store, kid)
        days = sorted(r[0] for r in store.conn.execute("SELECT DISTINCT day FROM xp_ledger"))
        assert days == ["2026-11-25", "2026-11-26"]
        from offdays.scoring import compute_streak
        assert compute_streak(store._streak_days(kid), clock.today()).current == 2

    def test_tuesday_evening_and_thursday_morning_is_a_missed_wednesday(self, world, at):
        store, kid = world
        at(datetime(2026, 11, 25, 3, 0, tzinfo=UTC))             # Tuesday 9pm
        train(store, kid)
        at(datetime(2026, 11, 26, 14, 0, tzinfo=UTC))            # Thursday 8am
        train(store, kid)
        days = sorted(r[0] for r in store.conn.execute("SELECT DISTINCT day FROM xp_ledger"))
        assert days == ["2026-11-24", "2026-11-26"]

    def test_morning_and_evening_of_one_day_are_one_day(self, world, at):
        store, kid = world
        at(datetime(2026, 11, 25, 14, 0, tzinfo=UTC))            # Wednesday 8am
        train(store, kid)
        at(EVENING)                                              # Wednesday 9:41pm
        train(store, kid)
        assert [r[0] for r in store.conn.execute("SELECT DISTINCT day FROM xp_ledger")] == ["2026-11-25"]
        assert {s["day"] for s in store.drill_log(kid, 7)["sessions"]} == {"2026-11-25"}

    def test_the_before_eight_badge_counts_on_the_local_clock(self, world, at):
        store, kid = world
        at(datetime(2026, 11, 25, 13, 30, tzinfo=UTC))           # 7:30am in Nashville, 13:30 UTC
        train(store, kid)
        at(EVENING)                                              # 9:41pm in Nashville, 03:41 UTC
        train(store, kid)
        early = store.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE status = 'counted' AND local_hour(submitted_at) < 8").fetchone()[0]
        assert early == 1, "the morning one, and not the evening one that is 3am in UTC"


class TestNothingStillAsksForTheUtcDay:
    """The whole fix is that nobody works a day out for themselves. These fail when a new one creeps in."""

    SKIP = {"clock.py", "sns.py", "revocation.py", "dialect.py"}

    def sources(self):
        return {p.name: p.read_text(encoding="utf-8") for p in sorted(PKG.glob("*.py")) if p.name not in self.SKIP}

    def test_python_asks_the_clock(self):
        bad = re.compile(r"datetime\.now\(timezone\.utc\)\.date\(\)|\b_now\(\)\.date\(\)|(?<![\w.])(?:_date|date)\.today\(\)"
                         r"|\bnow\.date\(\)|utcnow\(\)")
        found = [f"{name}:{i}: {line.strip()[:90]}" for name, src in self.sources().items()
                 for i, line in enumerate(src.split("\n"), 1) if bad.search(line)]
        assert found == [], "use clock.today() or clock.day_of(when):\n" + "\n".join(found)

    def test_sql_asks_for_the_local_day_of_a_timestamp(self):
        bad = re.compile(r"\bdate\((COALESCE\([^()]*\)|(?:[a-z]+\.)?[a-z_]+_at)\)|strftime\('%H'")
        found = [f"{name}:{i}: {line.strip()[:90]}" for name, src in self.sources().items()
                 for i, line in enumerate(src.split("\n"), 1) if bad.search(line)]
        assert found == [], "use local_day(...) or local_hour(...):\n" + "\n".join(found)

    def test_every_module_that_uses_the_clock_imports_it(self):
        for name, src in self.sources().items():
            if re.search(r"\bclock\.(today|day_of|sql_local_day|register|zone)", src):
                assert re.search(r"^from \. import clock$", src, re.M), name

    def test_production_is_set_to_the_clubs_zone(self):
        compose = (PKG.parent / "infra" / "compose.prod.yaml").read_text(encoding="utf-8")
        assert "OFFDAYS_TIMEZONE: America/Chicago" in compose
        assert "tzdata" in (PKG.parent / "requirements.txt").read_text(encoding="utf-8")
