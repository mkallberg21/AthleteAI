"""Who a film clip is for: the whole program, one team, or one player.

A coach who finds the clip that shows exactly what one player keeps getting wrong had only one place to put it: the
shelf every athlete in the program sees. Now a clip can be for one team or for one player.

    clips.for_team_id     set: only athletes on that team are offered it
    clips.for_athlete_id  set: only that athlete is offered it
    neither               everyone in the program, as before

Three rules.

**Nobody else can open it.** The shortlist, starting a watch and playing a coach's uploaded file all ask `can_watch`.
A clip whose team was deleted is for nobody, never for everybody.

**The athlete is told, and a parent sees the same words.** A clip for one player is a coach speaking to that player,
so it goes out as a coach's message: the player's alert, the parents' in-app copy and the parents' email all carry
the same words (the email respects the program's hold like every other). A clip for a team is a note in the app
only, like a new drill.

**The coach is told who cannot see it.** Clips from Instagram and Facebook are only shown to players aged 13 and
over with a known birth year, and a clip can be too long for a young player. A clip picked for one player who could
not be shown it is refused with the reason, rather than saved where nobody will ever see it.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import clock
from . import film
from . import notifications as notify

#: A clip for a team: a note in the app, and the parents' in-app copy. Not emailed.
KIND = "film_new"
LINK = "/app/capture.html"


class AudienceError(ValueError):
    """The team or player a clip was aimed at is not one this program has."""


def check(conn: sqlite3.Connection, org_id: int, team_id: int | None, athlete_id: int | None) -> None:
    """Refuse an audience that is not in this program."""
    if team_id is not None and athlete_id is not None:
        raise AudienceError("pick one team or one player, not both")
    if team_id is not None and conn.execute(
            "SELECT 1 FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)).fetchone() is None:
        raise AudienceError("no team with that id in this program")
    if athlete_id is not None and conn.execute(
            "SELECT 1 FROM users WHERE id = ? AND org_id = ? AND role = 'athlete' AND active = 1",
            (athlete_id, org_id)).fetchone() is None:
        raise AudienceError("no player with that id in this program")


def _on_team(conn: sqlite3.Connection, athlete_id: int, team_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM team_members tm JOIN teams t ON t.id = tm.team_id WHERE tm.user_id = ? AND tm.team_id = ?",
        (athlete_id, team_id)).fetchone() is not None


def can_watch(conn: sqlite3.Connection, row: Any, athlete_id: int) -> bool:
    """Is this clip one this athlete is offered? `row` is a row of `clips`."""
    if row["for_athlete_id"] is not None:
        return int(row["for_athlete_id"]) == int(athlete_id)
    if row["for_team_id"] is not None:
        return _on_team(conn, athlete_id, int(row["for_team_id"]))
    return True


def picked(row: Any) -> str:
    """What the athlete's screen says about it: 'you', 'team' or ''."""
    if row["for_athlete_id"] is not None:
        return "you"
    return "team" if row["for_team_id"] is not None else ""


def label(conn: sqlite3.Connection, row: Any) -> str:
    """What the coach's list says the clip is for."""
    if row["for_athlete_id"] is not None:
        who = conn.execute("SELECT display_name FROM users WHERE id = ?", (row["for_athlete_id"],)).fetchone()
        return who["display_name"] if who else "A player who has left"
    if row["for_team_id"] is not None:
        team = conn.execute("SELECT name FROM teams WHERE id = ?", (row["for_team_id"],)).fetchone()
        return team["name"] if team else "A team that was removed"
    return "Everyone"


def members(conn: sqlite3.Connection, row: Any) -> set[int] | None:
    """The athletes a clip is for, or None when it is for everyone."""
    if row["for_athlete_id"] is not None:
        return {int(row["for_athlete_id"])}
    if row["for_team_id"] is not None:
        return {int(r["id"]) for r in conn.execute(
            "SELECT u.id FROM team_members tm JOIN users u ON u.id = tm.user_id "
            "WHERE tm.team_id = ? AND u.role = 'athlete' AND u.active = 1", (row["for_team_id"],))}
    return None


def why_not(conn: sqlite3.Connection, clip: film.Clip, athlete_id: int) -> str:
    """Why this athlete would not be shown this clip, in words a coach can act on. Empty when they would be."""
    who = conn.execute(
        "SELECT birth_year, birth_year_estimated FROM users WHERE id = ?", (athlete_id,)).fetchone()
    known = bool(who and who["birth_year"])
    age = clock.today().year - int(who["birth_year"]) if known else None
    estimated = bool(who and who["birth_year_estimated"])
    if clip.suits(age, film.band_for(age, estimated), estimated):
        return ""
    if clip.provider in film.EMBED_MIN_AGE:
        name = film.PROVIDER_NAMES.get(clip.provider, clip.provider)
        least = film.EMBED_MIN_AGE[clip.provider]
        if not known or estimated:
            return (f"clips from {name} are only shown to players aged {least} and over, "
                    "and no birth year is on file for this player")
        return f"clips from {name} are only shown to players aged {least} and over"
    longest = film.band_for(age, estimated).clip_max_s
    if clip.length_s and clip.length_s > longest:
        return f"it is {clip.length_s} seconds and clips for this player's age are capped at {longest}"
    return "it is set for a different age"


def words(clip: film.Clip, by_name: str, one_player: bool) -> tuple[str, str]:
    """The title and body the athlete reads (and, for one player, the parents too)."""
    who = by_name.strip() or "Your coach"
    title = f"{who} picked a film clip for you" if one_player else f"New film clip from {who}"
    focus = clip.focus.strip()
    if focus and focus[-1] not in ".!?":
        focus += "."
    body = f"\u201c{clip.title}\u201d is in Film study on your home screen."
    if focus:
        body += f" What to watch for: {focus}"
    return title, body


def announce(conn: sqlite3.Connection, row: Any, clip: film.Clip, by_name: str) -> dict[str, Any]:
    """Tell the athletes a new clip is for. Returns how many were told and who cannot be shown it.

    A clip for everyone announces nothing: that is the shelf, and it was never announced.
    """
    who = members(conn, row)
    if who is None:
        return {"told": 0, "cannot_see": []}
    one_player = row["for_athlete_id"] is not None
    title, body = words(clip, by_name, one_player)
    told, cannot = 0, []
    for athlete_id in sorted(who):
        if why_not(conn, clip, athlete_id):
            name = conn.execute("SELECT display_name FROM users WHERE id = ?", (athlete_id,)).fetchone()
            cannot.append(name["display_name"] if name else "")
            continue
        kind = notify.Kind.COACH_MESSAGE if one_player else KIND
        made = notify.enqueue(
            conn, athlete_id, kind, title, body, link=LINK, from_name=by_name,
            dedupe_key=f"{kind}:clip:{clip.id}:{athlete_id}")
        told += 1 if made else 0
    return {"told": told, "cannot_see": sorted(cannot, key=str.lower)}
