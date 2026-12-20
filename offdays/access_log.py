"""Who has opened a player's record.

When a parent asks "who has looked at my child's data?", there has to be an answer. Every time a coach, a director
or a 0FFDAYS admin opens one player's record (the player card, their sessions, a message to them, their parent's
weekly email), one line is kept: who, which player, which day, and how many times that day.

What it is not: a list of every screen. A roster or a ranking that shows the whole team is the coach doing the job
and is not recorded per child; opening one child is.

Who can read it: a parent, for their own child, on the parent page. The director, for the program, in Settings.
Lines are kept for `KEEP_DAYS` and go with the player if the player is erased.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from . import clock

KEEP_DAYS = 400


def note(conn: sqlite3.Connection, org_id: int, staff_id: int | None, viewer: str, role: str, athlete_id: int) -> None:
    """One line per viewer, player and day; a second look that day adds to its count. Never raises."""
    try:
        day = clock.today().isoformat()
        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO access_log(org_id, staff_id, viewer, role, athlete_id, day, looks, last_at) "
            "VALUES (?,?,?,?,?,?,1,?) "
            "ON CONFLICT(viewer, role, athlete_id, day) DO UPDATE SET looks = looks + 1, last_at = excluded.last_at",
            (org_id, staff_id, viewer, role, athlete_id, day, now))
        conn.commit()
    except sqlite3.Error:
        pass                                    # the look still happens; a missing line is the lesser harm


def _rows(conn: sqlite3.Connection, where: str, args: tuple, days: int) -> list[dict[str, Any]]:
    since = (clock.today() - timedelta(days=days)).isoformat()
    return [dict(r) for r in conn.execute(
        "SELECT a.viewer, a.role, a.day, a.looks, a.athlete_id, u.display_name AS athlete FROM access_log a "
        f"JOIN users u ON u.id = a.athlete_id WHERE {where} AND a.day >= ? ORDER BY a.day DESC, a.last_at DESC LIMIT 500",
        (*args, since))]


def for_athlete(conn: sqlite3.Connection, athlete_id: int, days: int = 90) -> list[dict[str, Any]]:
    """What a parent sees: who opened this child's record, and when."""
    return [{"who": r["viewer"], "role": r["role"], "day": r["day"], "looks": r["looks"]}
            for r in _rows(conn, "a.athlete_id = ?", (athlete_id,), days)]


def for_org(conn: sqlite3.Connection, org_id: int, days: int = 30) -> list[dict[str, Any]]:
    """What the director sees: every look at a player's record in the program."""
    return [{"who": r["viewer"], "role": r["role"], "day": r["day"], "looks": r["looks"], "athlete": r["athlete"]}
            for r in _rows(conn, "a.org_id = ?", (org_id,), days)]


def prune(conn: sqlite3.Connection) -> int:
    cutoff = (clock.today() - timedelta(days=KEEP_DAYS)).isoformat()
    n = conn.execute("DELETE FROM access_log WHERE day < ?", (cutoff,)).rowcount
    conn.commit()
    return n
