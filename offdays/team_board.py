"""Team leaderboard: the director chooses which teams' players see XP rankings among their own teammates.

Rankings were staff only. The owner opened them up one team at a time, under the director's control:

* **Off for every team** until the director turns it on for that team. Only a director can.
* **Teammates only.** A player sees their own team's board and nothing wider: no other team, no program board,
  no other club. A player on two teams with it on sees two boards.
* **XP this week**, from Monday by the program's clock. Typed-in work earns no XP, so it is not on the board.
* **Only players who trained.** A player with no XP this week is left off, not shown at the bottom with a 0.
* **Names follow the parent's choice.** A player whose parent has not agreed to their full name on team leaderboards
  shows as an initial and jersey number, unless their birth year shows they are an adult. A player with no birth
  year on file is treated as a child. The player, and their own parent, see the player's own row by name.
* **Parents see it only if the director says so**, per team, and only for a team their own child is on.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import clock
from .config import CONFIG
from .leaderboard import leaderboard

#: Big enough for any real team; the board is the whole team that trained, never a top few.
_MAX_ROWS = 200


def settings(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    """Every team in the program and whether its players, and their parents, see the board."""
    return [
        {"team_id": int(r["id"]), "team": r["name"], "players": bool(r["board_players"]),
         "parents": bool(r["board_players"] and r["board_parents"])}
        for r in conn.execute(
            "SELECT id, name, board_players, board_parents FROM teams WHERE org_id = ? ORDER BY name, id", (org_id,))
    ]


def set_team(conn: sqlite3.Connection, org_id: int, team_id: int, players: bool, parents: bool) -> bool:
    """Turn the board on or off for one team. Parents can only see a board the players see. False: no such team."""
    found = conn.execute("SELECT 1 FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)).fetchone()
    if found is None:
        return False
    conn.execute("UPDATE teams SET board_players = ?, board_parents = ? WHERE id = ?",
                 (int(players), int(players and parents), team_id))
    conn.commit()
    return True


def _name_for_teammates(member: sqlite3.Row | None, fallback: str) -> str:
    """Full name only where a parent agreed, or the player is known to be an adult. Otherwise initial and jersey.

    Stricter than the staff-era rule in leaderboard._display_name, which shows a full name when no birth year is on
    file. Most rosters arrive without birth years, so on a board children read, unknown is treated as a child.
    """
    if member is None:
        return fallback
    name = member["display_name"]
    if member["guardian_consent_at"]:
        return name
    if member["birth_year"] is not None and clock.today().year - int(member["birth_year"]) > CONFIG.minor_age_ceiling:
        return name
    initial = name.strip()[:1].upper() or "?"
    return f"{initial}. (#{member['jersey']})" if member["jersey"] else f"Athlete {initial}."


def board(conn: sqlite3.Connection, org_id: int, team_id: int, you: int) -> list[dict[str, Any]]:
    """One team's board, as a player or parent reads it. `you` is the player it is shown for."""
    rows = leaderboard(conn, org_id, board="xp", window="week", team_id=team_id, limit=_MAX_ROWS, full_names=True)
    members = {int(m["id"]): m for m in conn.execute(
        "SELECT u.id, u.display_name, u.birth_year, u.guardian_consent_at, tm.jersey FROM team_members tm "
        "JOIN users u ON u.id = tm.user_id WHERE tm.team_id = ?", (team_id,)).fetchall()}
    out = []
    for r in rows:
        if int(r["value"]) <= 0:
            continue                                              # left off, not shown with a 0
        aid = int(r["athlete_id"])
        mine = aid == int(you)
        # The player, or their own parent, sees the player's own name; the masking is for everybody else's children.
        member = members.get(aid)
        name = (member["display_name"] if member is not None else r["display_name"]) if mine \
            else _name_for_teammates(member, "Athlete")
        out.append({"rank": r["rank"], "name": name, "xp": int(r["value"]), "you": mine})
    return out


def for_player(conn: sqlite3.Connection, athlete_id: int) -> list[dict[str, Any]]:
    """The boards a player sees: each of their own teams the director has turned this on for."""
    return [{"team": t["name"], "window": "week", "rows": board(conn, int(t["org_id"]), int(t["id"]), athlete_id)}
            for t in conn.execute(
                "SELECT t.id, t.name, t.org_id FROM team_members tm JOIN teams t ON t.id = tm.team_id "
                "JOIN users u ON u.id = tm.user_id WHERE tm.user_id = ? AND u.active = 1 AND t.org_id = u.org_id "
                "AND t.board_players = 1 ORDER BY t.name, t.id", (athlete_id,)).fetchall()]


def for_parent(conn: sqlite3.Connection, athlete_id: int) -> list[dict[str, Any]]:
    """The boards a parent sees for their child: only teams where the director let parents see it too."""
    return [{"team": t["name"], "window": "week", "rows": board(conn, int(t["org_id"]), int(t["id"]), athlete_id)}
            for t in conn.execute(
                "SELECT t.id, t.name, t.org_id FROM team_members tm JOIN teams t ON t.id = tm.team_id "
                "JOIN users u ON u.id = tm.user_id WHERE tm.user_id = ? AND u.active = 1 AND t.org_id = u.org_id "
                "AND t.board_players = 1 AND t.board_parents = 1 ORDER BY t.name, t.id", (athlete_id,)).fetchall()]
