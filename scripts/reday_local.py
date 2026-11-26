#!/usr/bin/env python3
"""Move rows that were dated by the UTC calendar onto the program's calendar. Dry run unless told otherwise.

Before offdays/clock.py every "day" was the UTC day, so anything done in the evening in the US was dated the next day.
New rows are dated correctly. This fixes the ones already stored.

    podman exec -it offdays_app_1 python scripts/reday_local.py            # shows what would change, changes nothing
    podman exec -it offdays_app_1 python scripts/reday_local.py --apply    # makes the changes (take a backup first)

A row is moved only when its stored day is exactly the UTC date of the moment it was recorded, and the local date of
that same moment is different. A day that was set some other way (a session done offline and credited to the day it was
really done, a date somebody typed) does not match and is left alone. Running it twice changes nothing the second time.

Where two rows would land on the same day and the table allows only one (a wellness check-in, a recovery day), the row
is reported and left where it is rather than guessed at.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from offdays import clock  # noqa: E402

#: table -> SQL giving (rowid, stored day, the moment it was recorded) for every row.
TABLES = {
    "xp_ledger": "SELECT x.id, x.day, COALESCE(s.completed_at, s.submitted_at, x.created_at) FROM xp_ledger x "
                 "LEFT JOIN sessions s ON s.id = x.session_id",
    "shot_speeds": "SELECT x.rowid, x.day, COALESCE(s.completed_at, s.submitted_at) FROM shot_speeds x "
                   "JOIN sessions s ON s.id = x.session_id",
    "clip_watches": "SELECT id, day, started_at FROM clip_watches",
    "training_log": "SELECT rowid, day, created_at FROM training_log",
    "wellness_checkins": "SELECT rowid, day, created_at FROM wellness_checkins",
    "recovery_days": "SELECT rowid, day, created_at FROM recovery_days",
    "return_plan_events": "SELECT rowid, day, created_at FROM return_plan_events",
}


def _moment(value) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def plan(conn: sqlite3.Connection) -> list[tuple[str, int, str, str, str]]:
    """Every row to move: (table, rowid, stored day, local day, recorded at)."""
    out = []
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table, sql in TABLES.items():
        if table not in have:
            continue
        for rowid, day, at in conn.execute(sql).fetchall():
            when = _moment(at)
            if when is None or not day:
                continue
            utc_day = when.astimezone(timezone.utc).date().isoformat()
            local = clock.day_of(when).isoformat()
            if day == utc_day and local != utc_day:
                out.append((table, int(rowid), day, local, str(at)))
    return out


def apply(conn: sqlite3.Connection, moves) -> tuple[int, list[tuple]]:
    """Make the moves. Returns (how many moved, the ones left alone because the table already has that day)."""
    moved, skipped = 0, []
    key = {"xp_ledger": "id", "clip_watches": "id"}
    for table, rowid, _old, new, _at in moves:
        column = key.get(table, "rowid")
        try:
            with conn:
                conn.execute(f"UPDATE {table} SET day = ? WHERE {column} = ?", (new, rowid))
            moved += 1
        except sqlite3.IntegrityError:
            skipped.append((table, rowid, _old, new, _at))
    return moved, skipped


def main(argv: list[str]) -> int:
    from offdays.config import CONFIG
    from offdays.db import connect

    if clock.zone_name() == "UTC":
        print("OFFDAYS_TIMEZONE is not set (or is UTC), so the local day is the UTC day and there is nothing to move.")
        return 0
    conn = connect(CONFIG.db_path)
    conn.execute("PRAGMA busy_timeout = 30000")
    moves = plan(conn)
    print(f"Time zone: {clock.zone_name()}. Rows dated by the UTC calendar that belong to a different local day: {len(moves)}")
    by_table: dict[str, int] = {}
    for table, rowid, old, new, at in moves:
        by_table[table] = by_table.get(table, 0) + 1
        if by_table[table] <= 12:
            print(f"  {table} #{rowid}: {old} -> {new}   (recorded {at})")
    for table, n in by_table.items():
        print(f"  {table}: {n} row{'s' if n != 1 else ''}")
    if "--apply" not in argv:
        print("Nothing was changed. Run again with --apply to make these changes.")
        return 0
    moved, skipped = apply(conn, moves)
    print(f"Moved {moved}.")
    for table, rowid, old, new, _at in skipped:
        print(f"  left alone: {table} #{rowid} ({old}); there is already a row for {new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
