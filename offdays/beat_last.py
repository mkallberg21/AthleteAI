"""More than last time: a kid who does more reps of a drill than on the last day they did it is told so.

Two places.

**While training.** Under the rep count: "7 more to beat yesterday". When the count passes it: "You beat
yesterday". It compares the whole day, so two short sessions today count together against last time's total.

**On the result screen.** "12 more than yesterday. You beat your own count." Once per drill per day, in the session
that carried the day's total past last time's.

Rules.

* **Only ever good news.** Doing fewer says nothing: no "you fell short", no streak to lose, no count of misses.
  The comparison is with the athlete's own last day on that drill and nobody else's.
* **Never past the day's limit.** Every drill has a daily limit for the athlete's age and only reps inside it
  count. If beating last time would mean going past today's limit, the prompt is not shown at all. A child is
  never nudged toward work the program's own limits would not count.
* **Not when the athlete's training load is flagged.** If the load check says ease off, nothing here says do more.
* **Counted by the camera only.** Work a child typed in, and sessions held for review or rejected, are on neither
  side of the comparison. So a miscount can make the number easier or harder to beat, but never takes anything away.
* **Words only.** No points, badge or rank comes with it: rewards for sheer volume are what this product avoids.
* **Rep drills only.** Holds and timed drills are not compared.

"Last time" is the most recent earlier day with counted reps on that drill, however long ago; the words say
"yesterday" when it was, the weekday within a week, and "last time" otherwise.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .drills import ALL_DRILLS, DRILLS_BY_KEY
from .drills.base import Metric
from .scoring import daily_cap_for, pool_cap, pool_members

_DAY = "COALESCE(completed_at, submitted_at)"
#: Counted by the camera, in the athlete's own team: not typed in by the athlete, not a copy for a second team.
_REAL = "status = 'counted' AND self_reported = 0 AND mirrored_from IS NULL"


def applies(drill: Any) -> bool:
    return drill.metric is Metric.REPS


def day_total(conn: sqlite3.Connection, athlete_id: int, drill_key: str, day: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(reps_total), 0) AS r FROM sessions WHERE athlete_id = ? AND drill_key = ? "
        f"AND {_REAL} AND local_day({_DAY}) = ?",
        (athlete_id, drill_key, day)).fetchone()
    return int(row["r"])


def last_day(conn: sqlite3.Connection, athlete_id: int, drill_key: str, today: str) -> tuple[str, int] | None:
    """The most recent day before `today` with counted reps on this drill, and that day's total."""
    row = conn.execute(
        f"SELECT local_day({_DAY}) AS d, COALESCE(SUM(reps_total), 0) AS r FROM sessions "
        f"WHERE athlete_id = ? AND drill_key = ? AND {_REAL} "
        f"AND local_day({_DAY}) < ? GROUP BY d HAVING r > 0 ORDER BY d DESC LIMIT 1",
        (athlete_id, drill_key, today)).fetchone()
    return (row["d"], int(row["r"])) if row else None


def days_beaten(conn: sqlite3.Connection, athlete_id: int, start: date, end: date) -> int:
    """On how many days from `start` to `end` the athlete did more reps of some drill than on their last day on it.

    For the weekly email to the parent (parent_weekly.py). The same comparison as the result screen: whole days,
    counted by the camera, rep drills only. A day counts once however many drills were beaten on it.
    """
    rows = conn.execute(
        f"SELECT drill_key AS k, local_day({_DAY}) AS d, COALESCE(SUM(reps_total), 0) AS r FROM sessions "
        f"WHERE athlete_id = ? AND {_REAL} AND local_day({_DAY}) <= ? GROUP BY k, d HAVING r > 0 ORDER BY k, d",
        (athlete_id, end.isoformat())).fetchall()
    days: set[str] = set()
    drill, counts, before_that = None, False, 0
    for row in rows:
        if row["k"] != drill:
            drill, before_that = row["k"], 0
            spec = DRILLS_BY_KEY.get(drill)
            counts = spec is not None and applies(spec)
        if counts and before_that and int(row["r"]) > before_that and start.isoformat() <= row["d"]:
            days.add(row["d"])
        before_that = int(row["r"])
    return len(days)


def when(last: str, today: str) -> str:
    """'yesterday', 'Thursday' or 'last time'."""
    gap = (date.fromisoformat(today) - date.fromisoformat(last)).days
    if gap == 1:
        return "yesterday"
    return date.fromisoformat(last).strftime("%A") if 1 < gap < 7 else "last time"


def room_today(store: Any, athlete_id: int, drill: Any, today: str) -> int:
    """How many more reps of this drill would still count today, under the drill's limit and its pool's."""
    age, estimated = store._age_of(athlete_id, today)
    cap = daily_cap_for(drill, age, estimated, chosen=store._chosen_daily(athlete_id, drill))
    members = pool_members(drill, ALL_DRILLS)
    used = store._reps_credited_on_day(athlete_id, today, (drill.key,))
    pool_used = store._reps_credited_on_day(athlete_id, today, tuple(d.key for d in members))
    return max(0, min(cap - used, pool_cap(drill, ALL_DRILLS) - pool_used))


def before(store: Any, athlete_id: int, drill: Any, today: str) -> dict[str, Any]:
    """What the training screen needs to show "N more to beat yesterday", or {"show": False}."""
    if not applies(drill):
        return {"show": False}
    last = last_day(store.conn, athlete_id, drill.key, today)
    if last is None:
        return {"show": False}
    done = day_total(store.conn, athlete_id, drill.key, today)
    to_beat = last[1] + 1 - done
    if to_beat <= 0:
        return {"show": False}                                  # already past it today: said on the result screen
    if to_beat > room_today(store, athlete_id, drill, today):
        return {"show": False}                                  # only by going past today's limit
    if store.load_state(athlete_id).needs_attention:
        return {"show": False}
    return {"show": True, "to_beat": to_beat, "when": when(last[0], today)}


def after(conn: sqlite3.Connection, athlete_id: int, drill: Any, today: str, credited: int) -> dict[str, Any] | None:
    """For the result screen, in the session that carried today's total past last time's. Else None."""
    if not applies(drill) or credited <= 0:
        return None
    last = last_day(conn, athlete_id, drill.key, today)
    if last is None:
        return None
    done = day_total(conn, athlete_id, drill.key, today)
    if done <= last[1] or done - credited > last[1]:
        return None
    more, day = done - last[1], when(last[0], today)
    unit = "shot" if getattr(drill, "shot", None) is not None else "rep"
    return {"more": more, "today": done, "last": last[1], "when": day,
            "headline": f"{more} more {unit}{'' if more == 1 else 's'} than {day}.",
            "detail": "You beat your own count. Nice work."}
