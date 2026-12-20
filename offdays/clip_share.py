"""A film clip one coach sent to a team is passed to the other coaches, who can send it to theirs with one button.

A coach who finds a good clip and sends it to their team has done work every other coach in the program could use.
So when a coach or the director sends a clip to one team:

1. Every other coach and director who has another team is emailed: who sent it, to which team, what to watch for,
   and a link to the dashboard.
2. On the dashboard it sits under "From other coaches" with a button per team: "Send to 2031 Blue".
3. Pressing it makes that team its own copy of the clip, and the team's players get the same note in the app they
   would have got had the coach added it by hand, in the name of the coach who pressed the button.

Rules.

**Only clips sent to a team.** A clip picked for one player is about that player and stays between the coach, the
player and the parents. A clip for everyone is already on every team's list, so there is nothing to pass on.

**Nothing reaches a player unless their own coach presses the button.** The other coaches are told; their teams are
not.

**A copy is the same video, not a second file.** For YouTube, Instagram and Facebook a clip is only a pointer to
that company's player, and so is the copy. For a video a coach uploaded, the copy points at the same file: it is
stored once, counted once against the program's allowance, and deleted when the last clip using it is removed
(`Store.retire_clip`).

**Once per video per team.** A video already on a team's list is not offered for that team again, however many
coaches passed it along.

**The email goes only when the program's email is released**, like every other email, and a coach can stop these
with the link in it. The dashboard list does not depend on email.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Callable

from . import film
from . import mailer

#: How long a passed-on clip stays under "From other coaches" before it drops off. It can still be added by hand.
OFFER_DAYS = 30
#: The email kind, so a coach can stop these and nothing else.
MAIL_KIND = "clip_share"
#: Where the email's button lands: the film card on the dashboard.
DASHBOARD = "/app/coach.html#film-card"


class ShareError(ValueError):
    """This clip cannot be sent to that team."""


def _iso(when: datetime) -> str:
    return when.isoformat()


def _first(name: str | None) -> str:
    parts = (name or "").split()
    return parts[0] if parts else ""


def _has_video(conn: sqlite3.Connection, org_id: int, provider: str, video_id: str) -> tuple[bool, set[int]]:
    """(it is on everyone's list, the teams that have it) among the program's own live clips."""
    everyone, teams = False, set()
    for r in conn.execute(
            "SELECT for_team_id, for_athlete_id FROM clips WHERE org_id = ? AND provider = ? AND video_id = ? "
            "AND active = 1 AND shelf = ''", (org_id, provider, video_id)):
        if r["for_team_id"] is not None:
            teams.add(int(r["for_team_id"]))
        elif r["for_athlete_id"] is None:
            everyone = True
    return everyone, teams


def _sender(conn: sqlite3.Connection, row: Any) -> str:
    who = conn.execute("SELECT display_name FROM users WHERE id = ?", (row["created_by"],)).fetchone() \
        if row["created_by"] is not None else None
    return who["display_name"] if who else "A coach"


def _team_name(conn: sqlite3.Connection, team_id: int) -> str:
    team = conn.execute("SELECT name FROM teams WHERE id = ?", (team_id,)).fetchone()
    return team["name"] if team else ""


def sendable(conn: sqlite3.Connection, row: Any, can_see_team: Callable[[int], bool]) -> list[dict[str, Any]]:
    """The teams this person could send this clip to: theirs, without the video, other than the one it went to."""
    if row["for_team_id"] is None or not row["active"] or row["shelf"]:
        return []
    everyone, have = _has_video(conn, int(row["org_id"]), row["provider"], row["video_id"])
    if everyone:
        return []
    return [{"id": int(t["id"]), "name": t["name"]} for t in conn.execute(
        "SELECT id, name FROM teams WHERE org_id = ? ORDER BY name", (row["org_id"],))
        if int(t["id"]) not in have and can_see_team(int(t["id"]))]


def offers(conn: sqlite3.Connection, org_id: int, can_see_team: Callable[[int], bool],
           now: datetime | None = None) -> list[sqlite3.Row]:
    """Clips sent to a team lately that this person could send to one of theirs. One per video: the first sending."""
    since = _iso((now or datetime.now(timezone.utc)) - timedelta(days=OFFER_DAYS))
    seen, out = set(), []
    for row in conn.execute(
            "SELECT * FROM clips WHERE org_id = ? AND active = 1 AND shelf = '' AND for_team_id IS NOT NULL "
            "AND created_at >= ? ORDER BY id", (org_id, since)):
        key = (row["provider"], row["video_id"])
        if key in seen:
            continue
        seen.add(key)
        if sendable(conn, row, can_see_team):
            out.append(row)
    out.reverse()                                                           # newest first
    return out


def describe(conn: sqlite3.Connection, row: Any) -> dict[str, str]:
    """Who sent it and to which team, for the dashboard."""
    return {"from": _sender(conn, row), "from_team": _team_name(conn, int(row["for_team_id"]))}


def send(conn: sqlite3.Connection, org_id: int, clip_id: int, team_id: int, sender_id: int) -> int:
    """Make `team_id` its own copy of a clip another team was sent. Returns the new clip's id."""
    row = conn.execute(
        "SELECT * FROM clips WHERE id = ? AND org_id = ? AND active = 1 AND shelf = ''", (clip_id, org_id)).fetchone()
    if row is None or row["for_team_id"] is None:
        raise ShareError("no clip with that id was sent to a team")
    if conn.execute("SELECT 1 FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)).fetchone() is None:
        raise ShareError("no team with that id in this program")
    everyone, have = _has_video(conn, org_id, row["provider"], row["video_id"])
    if everyone or team_id in have:
        raise ShareError("That team already has this clip.")
    # The same video, not a second file: an uploaded clip's copy carries no size of its own (see Store.retire_clip).
    cur = conn.execute(
        "INSERT INTO clips(org_id, provider, video_id, title, focus, start_s, end_s, positions, min_age, max_age, "
        "question, created_by, created_at, media_bytes, rights_ok_at, for_team_id, shared_from) "
        "SELECT org_id, provider, video_id, title, focus, start_s, end_s, positions, min_age, max_age, question, "
        "?, ?, 0, rights_ok_at, ?, ? FROM clips WHERE id = ?",
        (sender_id, _iso(datetime.now(timezone.utc)), team_id, int(row["shared_from"] or row["id"]), clip_id))
    conn.commit()
    return int(cur.lastrowid)


def compose(*, sender: str, team: str, clip: film.Clip, coach_first: str, link: str, unsubscribe: str,
            teams: list[str]) -> tuple[str, str, str]:
    """(subject, text, html) of the email to another coach."""
    subject = f"{sender} sent a film clip to {team}"
    hello = f"Hi {coach_first}," if coach_first else "Hi,"
    where = film.PROVIDER_NAMES.get(clip.provider, "a video from the coach")
    yours = teams[0] if len(teams) == 1 else "your team"
    focus = clip.focus.strip()
    lines = [f"\u201c{clip.title}\u201d ({where})"] + ([f"What to watch for: {focus}"] if focus else [])
    intro = f"{sender} sent this film clip to {team} in 0FFDAYS."
    ask = (f"If it would help {yours} too, open the dashboard and press \u201cSend to {yours}\u201d next to it under "
           "Film study. Nothing goes to your players unless you press it.")
    foot = "This message was sent automatically and the mailbox is not monitored, so please do not reply."
    text = (f"{hello}\n\n{intro}\n\n" + "\n".join(lines) + f"\n\n{ask}\n\nOpen the dashboard: {link}\n\n{foot}"
            + (f"\nStop these emails: {unsubscribe}" if unsubscribe else ""))
    html = (f"<p>{escape(hello)}</p><p>{escape(intro)}</p>"
            '<blockquote style="margin:12px 0;padding:10px 14px;border-left:4px solid #008BFD;background:#f3f7fb">'
            f"<b>{escape(clip.title)}</b> ({escape(where)})"
            + (f"<br>What to watch for: {escape(focus)}" if focus else "") + "</blockquote>"
            f"<p>{escape(ask)}</p>"
            f'<p><a href="{escape(link)}" style="display:inline-block;padding:12px 20px;background:#111;color:#fff;'
            'text-decoration:none;border-radius:6px">Open the dashboard</a></p>'
            + mailer.link_fallback_html(link)
            + f'<p style="color:#666;font-size:90%">{escape(foot)}'
            + (f' <a href="{escape(unsubscribe)}" style="color:#666">Stop these emails</a>.' if unsubscribe else "")
            + "</p>")
    return subject, text, html


def tell_coaches(conn: sqlite3.Connection, row: Any, clip: film.Clip,
                 scope_of: Callable[[int, str], list[int] | None]) -> int:
    """Email the other coaches and directors who could send this clip to a team of theirs. Returns how many.

    `scope_of(user_id, role)` gives the teams that person may see, or None for all of them (Store._team_scope).
    Nothing is sent for a copy (the coaches were told when the clip was first sent), while the program's email is
    on hold, or to someone with no address.
    """
    if row["for_team_id"] is None or row["shared_from"] is not None:
        return 0
    org_id = int(row["org_id"])
    if not mailer.can_send(conn, org_id):
        return 0
    sender, team = _sender(conn, row), _team_name(conn, int(row["for_team_id"]))
    base = mailer.CONFIG.app_base_url.rstrip("/") if mailer.CONFIG.app_base_url else ""
    told = 0
    for person in conn.execute(
            "SELECT id, display_name, email, role FROM users WHERE org_id = ? AND role IN ('coach', 'director') "
            "AND active = 1 AND COALESCE(email, '') != '' ORDER BY id", (org_id,)).fetchall():
        if row["created_by"] is not None and int(person["id"]) == int(row["created_by"]):
            continue
        scope = scope_of(int(person["id"]), person["role"])
        theirs = sendable(conn, row, lambda t, scope=scope: scope is None or t in scope)
        if not theirs:
            continue
        subject, text, html = compose(
            sender=sender, team=team, clip=clip, coach_first=_first(person["display_name"]),
            link=f"{base}{DASHBOARD}", unsubscribe=mailer.unsubscribe_url(int(person["id"]), MAIL_KIND),
            teams=[t["name"] for t in theirs])
        if mailer.enqueue(conn, to_email=person["email"], subject=subject, html=html, text=text, kind=MAIL_KIND,
                          dedupe_key=f"{MAIL_KIND}:{row['id']}:{person['id']}", user_id=int(person["id"]),
                          from_name=sender):
            told += 1
    return told
