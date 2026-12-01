"""Telling an athlete that a coach put a new drill on their list.

A coach adds a drill for a team, or for one player, and until now the only sign of it was one more button in a list
the athlete had no reason to read again. Now each athlete whose list really grew gets a notification, and the home
screen shows it until they open the drill or say they have seen it.

The rule is "what this athlete can open that they could not open a moment ago", worked out per athlete:

    before = new_drills.snapshot(conn, org_id, sport, athlete_ids)
    ... the change ...
    new_drills.announce(conn, org_id, sport, before, by_name)

Comparing before and after, rather than trusting the list the coach sent, is what keeps it honest: a drill the
athlete already had through another team is not announced, a drill the director has taken off the program's list is
not announced, and taking a drill away announces nothing.

The notification's `link` is `drill:<key>,<key>`, which is how the athlete's screen knows which buttons to mark.
A parent gets the usual in-app copy of what their child was sent. Nothing is emailed.
"""
from __future__ import annotations

import sqlite3

from . import clock
from . import library
from . import notifications as notify

KIND = "drill_new"
LINK_PREFIX = "drill:"


def team_athletes(conn: sqlite3.Connection, org_id: int, team_id: int) -> list[int]:
    """The active athletes on one team of this program."""
    return [int(r["id"]) for r in conn.execute(
        "SELECT u.id FROM team_members tm JOIN users u ON u.id = tm.user_id JOIN teams t ON t.id = tm.team_id "
        "WHERE tm.team_id = ? AND t.org_id = ? AND u.org_id = ? AND u.role = 'athlete' AND u.active = 1 ORDER BY u.id",
        (team_id, org_id, org_id))]


def snapshot(conn: sqlite3.Connection, org_id: int, sport: str, athlete_ids: list[int]) -> dict[int, set[str]]:
    """What each of these athletes can open right now."""
    return {a: {d.key for d in library.athlete_offered(conn, org_id, sport, a)} for a in athlete_ids}


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def words(names: list[str], by_name: str) -> tuple[str, str]:
    """The title and body an athlete reads."""
    who = by_name.strip() or "your coach"
    if len(names) == 1:
        return (f"New drill from {who}: {names[0]}",
                f"{names[0]} is on your drill list now. Open it when you are ready to train.")
    return (f"{len(names)} new drills from {who}",
            f"Now on your drill list: {_join(names)}. Open one when you are ready to train.")


def announce(conn: sqlite3.Connection, org_id: int, sport: str, before: dict[int, set[str]], by_name: str) -> int:
    """Notify each athlete whose list grew since `before`. Returns how many athletes were told."""
    told = 0
    day = clock.today().isoformat()
    for athlete_id, had in before.items():
        added = [d for d in library.athlete_offered(conn, org_id, sport, athlete_id) if d.key not in had]
        if not added:
            continue
        keys = [d.key for d in added]
        title, body = words([d.name for d in added], by_name)
        made = notify.enqueue(
            conn, athlete_id, KIND, title, body, link=LINK_PREFIX + ",".join(keys), from_name=by_name,
            # Once a day per set of drills: a coach who takes one off and puts it straight back has not added anything.
            dedupe_key=f"{KIND}:{athlete_id}:{day}:{','.join(sorted(keys))}")
        told += 1 if made else 0
    return told
