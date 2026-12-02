"""A new parent invite every week for the families that have not signed up.

Runs with the weekly emails (Monday morning by the program's clock). For every parent address the program has on
file whose child still has no parent signed up, the last invite is retired and a new one is sent, so the link in
the newest email in their inbox is always the one that works: an invite expires after two weeks, and the first one
is usually buried by then.

The limits, and why:

* Only an address that has been invited before. The first invite is the director's decision, not a timer's.
* Nothing while the program's email is on hold, and nothing to an address that bounced or asked to stop.
* Not within `REMIND_GAP_DAYS` of the last invite to that address, so a director's own resend on Friday is not
  followed by another on Monday, and a second run of the job in the same week sends nothing.
* One per family address: an invite covers every child the roster lists under it.
* It stops by itself the moment any parent signs the child up.
* Every reminder carries a "stop these reminders" link (`mailer.stop_url`). These parents have no account, so the
  address itself is taken off the list, which the Families tab then shows as unsubscribed.

The other half of "a new link every week", the athlete's sign-in link for a parent who HAS signed up, travels in that
parent's weekly email (`parent_weekly.send`).
"""
from __future__ import annotations

import sqlite3
from datetime import timedelta
from html import escape
from typing import Any

from . import guardians, invites, mailer

#: An address invited more recently than this is left alone this week.
REMIND_GAP_DAYS = 5


def _sender(conn: sqlite3.Connection, org_id: int, last_by: int | None) -> sqlite3.Row | None:
    """Whose name the reminder goes out under: whoever invited this family last, else the program's director."""
    if last_by is not None:
        row = conn.execute(
            "SELECT id, display_name FROM users WHERE id = ? AND org_id = ? AND active = 1 AND role IN ('coach', 'director')",
            (last_by, org_id)).fetchone()
        if row is not None:
            return row
    return conn.execute(
        "SELECT id, display_name FROM users WHERE org_id = ? AND active = 1 AND role = 'director' ORDER BY id LIMIT 1",
        (org_id,)).fetchone()


def compose(invite: dict[str, Any], org_name: str, coach_name: str, reply_to: str) -> tuple[str, str, str]:
    """The usual invite with a line on top saying why it has come again, and a way to stop it underneath."""
    subject, html, text = invites.compose(
        athlete_name=invite["athlete_name"], org_name=org_name, coach_name=coach_name, code=invite["code"],
        also=invite.get("also_names") or (), reply_to=reply_to)
    names = [invite["athlete_name"], *(invite.get("also_names") or [])]
    firsts = [n.split()[0] for n in names if n.strip()] or ["your athlete"]
    who = firsts[0] if len(firsts) == 1 else ", ".join(firsts[:-1]) + " and " + firsts[-1]
    top = (f"A reminder from 0FFDAYS: {who} cannot start training with {org_name} until a parent sets up the account, "
           "which takes about two minutes. This is a new link. It replaces any link sent before.")
    stop = mailer.stop_url(invite["email"])
    html = (f'<div style="border-left:3px solid #008BFD;padding-left:12px;margin-bottom:16px"><p>{escape(top)}</p></div>'
            + html + f'<p style="color:#777;font-size:85%">A new link is sent each week until a parent signs up. '
                     f'<a href="{escape(stop)}" style="color:#777">Stop these reminders</a>.</p>')
    text = f"{top}\n\n{text}\n\nA new link is sent each week until a parent signs up. Stop these reminders: {stop}"
    return f"Reminder: {subject}", html, text


def send(conn: sqlite3.Connection, dry_run: bool = False) -> dict[str, int]:
    """Send this week's new invite to every family still waiting. Safe to run repeatedly."""
    stats = {"sent": 0, "held": 0, "too_recent": 0, "never_invited": 0, "stopped": 0}
    now = guardians._now()
    recent = guardians._iso(now - timedelta(days=REMIND_GAP_DAYS))
    waiting = conn.execute(
        "SELECT gc.org_id, lower(gc.email) AS email, MIN(gc.athlete_id) AS athlete_id, o.name AS org_name "
        "FROM guardian_contacts gc JOIN users a ON a.id = gc.athlete_id JOIN organizations o ON o.id = gc.org_id "
        "WHERE gc.email <> '' AND gc.guardian_id IS NULL AND a.role = 'athlete' AND a.active = 1 "
        "AND NOT EXISTS (SELECT 1 FROM guardians g WHERE g.athlete_id = gc.athlete_id) "
        "GROUP BY gc.org_id, lower(gc.email) ORDER BY gc.org_id, lower(gc.email)"
    ).fetchall()
    for fam in waiting:
        org_id, email, athlete_id = int(fam["org_id"]), fam["email"], int(fam["athlete_id"])
        last = conn.execute(
            "SELECT i.created_by, i.created_at FROM guardian_invites i JOIN users a ON a.id = i.athlete_id "
            "WHERE a.org_id = ? AND lower(COALESCE(i.email, '')) = ? ORDER BY i.created_at DESC, i.id DESC LIMIT 1",
            (org_id, email)).fetchone()
        if last is None:
            stats["never_invited"] += 1
            continue
        if dry_run or not mailer.can_send(conn, org_id):
            stats["held"] += 1
            continue
        if last["created_at"] >= recent:
            stats["too_recent"] += 1
            continue
        sender = _sender(conn, org_id, last["created_by"])
        if sender is None or mailer.is_suppressed(conn, email) or not mailer.looks_like_email(email):
            stats["stopped"] += 1
            continue
        # One live invite per address: retire the old one for every child it covered, then issue the new one.
        family = {athlete_id, *(int(r["id"]) for r in guardians.family_athletes(conn, org_id, email))}
        marks = ",".join("?" * len(family))
        conn.execute(
            f"UPDATE guardian_invites SET revoked_at = ? WHERE athlete_id IN ({marks}) AND redeemed_at IS NULL "
            "AND revoked_at IS NULL AND lower(COALESCE(email, '')) = ?", (guardians._iso(now), *sorted(family), email))
        conn.commit()
        invite = guardians.create_invite(conn, athlete_id, int(sender["id"]), email)
        reply_to = invites.staff_reply_to(conn, int(sender["id"]))
        coach_name = sender["display_name"] or "Your coach"
        subject, html, text = compose(invite, fam["org_name"] or "your program", coach_name, reply_to)
        queued = mailer.enqueue(
            conn, to_email=email, subject=subject, html=html, text=text, kind=mailer.Kind.TRANSACTIONAL,
            dedupe_key=f"guardian_invite:{invite['invite_id']}",
            from_name=invites.sender_display(coach_name, fam["org_name"] or ""), reply_to=reply_to)
        stats["sent" if queued is not None else "stopped"] += 1
    return stats
