"""One link for the whole program, for a coach or director to paste into the team's own chat.

Every parent already gets a personal invite by email. Email goes to junk, and a team already has a place where its
parents talk (TeamSnap, a group text). This is one link the staff can post there. It is the same for every parent, so
by itself it says nothing about who is tapping it. What tells one family from another is the next step:

* The parent types the email address or the mobile number the PROGRAM has for them on the roster.
* If that matches a parent on this program's roster who has no account yet, they are handed that family's invite on
  the spot and finish the ordinary sign-up (name, email, mobile). Nothing has to arrive by email.
* If it matches nobody, they are told so and nothing else. If that parent already has an account, they are pointed at
  "Get back in" and no second account is made.

What this is, plainly: a lower bar than the emailed invite. The emailed invite proves someone can read that inbox.
This proves someone has the team's link AND knows a parent's email or mobile number as the roster has it. So:

* The link does nothing until a director makes one, and a director can replace it or turn it off at any time.
* Every sign-up that came this way is listed for the director, who is told when it happens and can remove it.
* The address the roster holds is emailed that an account was set up (held with the program's email hold).
* Asking is limited per network, and an invite handed out here lasts an hour.
* A child still cannot train until this parent says yes, exactly as with an emailed invite.
"""
from __future__ import annotations

import logging
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any

from . import mailer
from .config import CONFIG

logger = logging.getLogger(__name__)

VIA = "team_link"
INVITE_MINUTES = 60
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
CODE_LENGTH = 14

NO_MATCH = ("That is not the email or mobile number the program has for a parent. Try the other one, or the one "
            "you gave the club when you registered. If neither works, ask your coach to check the roster.")
GONE = "This link is no longer in use. Ask your coach or director for the current one."
ALREADY = ("There is already a parent account for that. If it is yours, use \"Get back in\" below and we will email "
           "you a sign-in link. If it is not, tell your coach.")


class TeamLinkError(ValueError):
    """The link itself is not usable. The message is safe to show."""


class NoMatch(ValueError):
    """What was typed is not on this program's roster. The message is safe to show."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _digits(value: str | None) -> str:
    """A phone number made comparable: its last ten digits, or nothing if there are not ten."""
    d = re.sub(r"\D", "", value or "")
    return d[-10:] if len(d) >= 10 else ""


def _first(name: str | None) -> str:
    parts = (name or "").split()
    return parts[0] if parts else ""


def _join(names: list[str]) -> str:
    names = [n for n in names if n]
    if len(names) <= 1:
        return names[0] if names else "your athlete"
    return ", ".join(names[:-1]) + " and " + names[-1]


def link_for(code: str) -> str:
    base = (CONFIG.app_base_url or "").rstrip("/")
    return f"{base}/app/index.html?join={code}"


# ------------------------------------------------------------------ the staff side
def message_for(org_name: str, link: str) -> str:
    """What a coach pastes into the team chat. Plain text, the link alone on its own line."""
    return (f"{org_name} parents: we are using 0FFDAYS for at-home training this season. "
            "Set up your athlete here (about two minutes, on a phone or tablet):\n\n"
            f"{link}\n\n"
            "You will be asked for the email or mobile number the club has for you, so we know which athlete is "
            "yours. You also have an email from 0FFDAYS with your own link; either one works, and you only need "
            "to do it once.")


def status(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT name, team_link_code, team_link_made_at FROM organizations WHERE id = ?",
                       (org_id,)).fetchone()
    code = (row["team_link_code"] or "") if row else ""
    link = link_for(code) if code else ""
    return {
        "on": bool(code),
        "link": link,
        "text": message_for(row["name"], link) if code else "",
        "made_at": (row["team_link_made_at"] or "") if row else "",
        "signups": signups(conn, org_id),
    }


def make(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    """Make the program's link, or replace it. The old one stops working at once."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    conn.execute("UPDATE organizations SET team_link_code = ?, team_link_made_at = ? WHERE id = ?",
                 (code, _iso(_now()), org_id))
    conn.commit()
    return status(conn, org_id)


def turn_off(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    conn.execute("UPDATE organizations SET team_link_code = NULL WHERE id = ?", (org_id,))
    # Invites already handed out through the old link go with it.
    conn.execute(
        "UPDATE guardian_invites SET revoked_at = ? WHERE via = ? AND redeemed_at IS NULL AND revoked_at IS NULL "
        "AND athlete_id IN (SELECT id FROM users WHERE org_id = ?)", (_iso(_now()), VIA, org_id))
    conn.commit()
    return status(conn, org_id)


def signups(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    """Parent accounts that were made through the link, newest first, with the children each one can see."""
    out = []
    for r in conn.execute(
            "SELECT i.redeemed_by AS gid, i.redeemed_at, g.display_name FROM guardian_invites i "
            "JOIN users g ON g.id = i.redeemed_by WHERE i.via = ? AND g.org_id = ? AND g.role = 'guardian' "
            "AND g.active = 1 ORDER BY i.redeemed_at DESC, i.id DESC", (VIA, org_id)).fetchall():
        kids = [k["display_name"] for k in conn.execute(
            "SELECT u.display_name FROM guardians x JOIN users u ON u.id = x.athlete_id WHERE x.guardian_id = ? "
            "ORDER BY u.display_name COLLATE NOCASE", (r["gid"],)).fetchall()]
        out.append({"guardian_id": int(r["gid"]), "name": r["display_name"], "athletes": kids,
                    "at": r["redeemed_at"]})
    return out


def came_by_link(conn: sqlite3.Connection, org_id: int, guardian_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM guardian_invites i JOIN users g ON g.id = i.redeemed_by WHERE i.via = ? AND i.redeemed_by = ? "
        "AND g.org_id = ? AND g.role = 'guardian'", (VIA, guardian_id, org_id)).fetchone() is not None


# ------------------------------------------------------------------ the parent side
def program(conn: sqlite3.Connection, code: str | None) -> sqlite3.Row | None:
    code = (code or "").strip()
    if len(code) != CODE_LENGTH:
        return None
    return conn.execute("SELECT id, name FROM organizations WHERE team_link_code = ?", (code,)).fetchone()


def _roster_rows(conn: sqlite3.Connection, org_id: int) -> list[sqlite3.Row]:
    """Roster parents of active athletes in this program. Only what the PROGRAM supplied counts."""
    return conn.execute(
        "SELECT c.id, c.athlete_id, lower(c.email) AS email, c.phone, c.guardian_id, u.display_name "
        "FROM guardian_contacts c JOIN users u ON u.id = c.athlete_id "
        "WHERE c.org_id = ? AND c.source = 'roster' AND u.role = 'athlete' AND u.active = 1 "
        "ORDER BY u.display_name COLLATE NOCASE, c.id", (org_id,)).fetchall()


def _family(conn: sqlite3.Connection, org_id: int, typed: str) -> tuple[list[sqlite3.Row], str]:
    """The roster rows that are this one parent, and the roster's address for them ('' if it has none)."""
    typed = (typed or "").strip()
    rows = _roster_rows(conn, org_id)
    if "@" in typed:
        hit = [r for r in rows if r["email"] and r["email"] == typed.lower()]
    else:
        d = _digits(typed)
        hit = [r for r in rows if d and _digits(r["phone"]) == d]
    if not hit:
        return [], ""
    # A mobile number can sit on two parents' rows. Take the first parent it names, whole: every row with
    # that parent's address, or (a parent the roster has no address for) every address-less row with that number.
    key = hit[0]["email"]
    if key:
        return [r for r in rows if r["email"] == key], key
    d = _digits(hit[0]["phone"])
    return [r for r in rows if not r["email"] and _digits(r["phone"]) == d], ""


def _director(conn: sqlite3.Connection, org_id: int) -> int | None:
    row = conn.execute(
        "SELECT id FROM users WHERE org_id = ? AND role = 'director' AND active = 1 "
        "ORDER BY (id = COALESCE((SELECT owner_user_id FROM organizations WHERE id = ?), 0)) DESC, id LIMIT 1",
        (org_id, org_id)).fetchone()
    return int(row["id"]) if row else None


def start(conn: sqlite3.Connection, code: str, contact: str) -> dict[str, Any]:
    """Hand this parent their family's invite, if what they typed is a roster parent with no account yet."""
    from . import guardians, linked

    org = program(conn, code)
    if org is None:
        raise TeamLinkError(GONE)
    org_id = int(org["id"])
    family, address = _family(conn, org_id, contact)
    if not family:
        raise NoMatch(NO_MATCH)
    if any(r["guardian_id"] is not None for r in family) or (address and linked.parents_with_address(conn, org_id, address)):
        return {"already": True, "message": ALREADY}
    director = _director(conn, org_id)
    if director is None:
        raise TeamLinkError(GONE)
    ids = sorted({int(r["athlete_id"]) for r in family})
    now = _now()
    # One live invite from the link per family: asking twice replaces the first.
    conn.execute(
        f"UPDATE guardian_invites SET revoked_at = ? WHERE via = ? AND redeemed_at IS NULL AND revoked_at IS NULL "
        f"AND lower(COALESCE(email,'')) = ? AND athlete_id IN ({','.join('?' * len(ids))})",
        (_iso(now), VIA, address, *ids))
    first = family[0]
    made = guardians.create_invite(conn, int(first["athlete_id"]), director, address or None)
    conn.execute("UPDATE guardian_invites SET via = ?, expires_at = ? WHERE id = ?",
                 (VIA, _iso(now + timedelta(minutes=INVITE_MINUTES)), made["invite_id"]))
    conn.commit()
    names = []
    for r in family:
        if _first(r["display_name"]) not in names:
            names.append(_first(r["display_name"]))
    return {"already": False, "code": made["code"], "athletes": names, "program": org["name"],
            "email": contact.strip() if "@" in contact else ""}


def joined(conn: sqlite3.Connection, guardian_id: int) -> bool:
    """After a sign-up: if it came through the link, finish the family, tell the director and the roster's address.

    Returns whether it was a team-link sign-up. Never raises: the account exists either way.
    """
    try:
        return _joined(conn, guardian_id)
    except Exception:  # noqa: BLE001 - the parent is signed up; a failed notice must not turn that into an error
        logger.exception("team link: follow-up for guardian %s failed", guardian_id)
        return True


def _joined(conn: sqlite3.Connection, guardian_id: int) -> bool:
    from . import notifications

    inv = conn.execute(
        "SELECT i.id, i.athlete_id, COALESCE(i.email,'') AS email, g.org_id, g.display_name FROM guardian_invites i "
        "JOIN users g ON g.id = i.redeemed_by WHERE i.redeemed_by = ? AND i.via = ?", (guardian_id, VIA)).fetchone()
    if inv is None:
        return False
    org_id, now = int(inv["org_id"]), _iso(_now())
    if not inv["email"]:
        # The roster had only a mobile number for this parent, so there is no address to find brothers and
        # sisters by. The same number on the same kind of row is the same parent: one account sees them all.
        mine = conn.execute(
            "SELECT phone FROM guardian_contacts WHERE athlete_id = ? AND org_id = ? AND source = 'roster' AND email = ''",
            (inv["athlete_id"], org_id)).fetchone()
        d = _digits(mine["phone"]) if mine else ""
        for r in _roster_rows(conn, org_id):
            if r["email"] or not d or _digits(r["phone"]) != d or r["guardian_id"] is not None:
                continue
            conn.execute("INSERT OR IGNORE INTO guardians(guardian_id, athlete_id, relationship, linked_at) "
                         "VALUES (?,?,?,?)", (guardian_id, r["athlete_id"], "parent", now))
            conn.execute("UPDATE guardian_contacts SET guardian_id = ?, updated_at = ? WHERE id = ?",
                         (guardian_id, now, r["id"]))
        conn.commit()
    kids = [_first(k["display_name"]) for k in conn.execute(
        "SELECT u.display_name FROM guardians x JOIN users u ON u.id = x.athlete_id WHERE x.guardian_id = ? "
        "ORDER BY u.display_name COLLATE NOCASE", (guardian_id,)).fetchall()]
    who, whose = inv["display_name"], _join(kids)
    for d in conn.execute("SELECT id FROM users WHERE org_id = ? AND role = 'director' AND active = 1",
                          (org_id,)).fetchall():
        notifications.enqueue(
            conn, int(d["id"]), "team_link_signup", f"{who} signed up from the team link",
            f"{who} set up a parent account for {whose} using the team link and the "
            f"{'email' if inv['email'] else 'mobile number'} on the roster. If that is not the right person, "
            "remove the account under Families, Team link.",
            dedupe_key=f"team_link_signup:{guardian_id}", mirror=False)
    if inv["email"] and mailer.can_send(conn, org_id):
        org = conn.execute("SELECT name FROM organizations WHERE id = ?", (org_id,)).fetchone()
        name = org["name"] if org else "your program"
        text = (f"A parent account was just set up for {whose} at {name} on 0FFDAYS, using the link the team shared "
                f"and this email address.\n\nIf that was you, there is nothing to do.\n\nIf it was not you, tell "
                f"your coach or director. They can remove the account and send you a new invite.")
        html = (f"<p>A parent account was just set up for <b>{escape(whose)}</b> at {escape(name)} on 0FFDAYS, using "
                "the link the team shared and this email address.</p><p>If that was you, there is nothing to do.</p>"
                "<p>If it was not you, tell your coach or director. They can remove the account and send you a new "
                "invite.</p>")
        mailer.enqueue(conn, to_email=inv["email"], subject=f"A parent account was set up for {whose}",
                       html=html, text=text, kind=mailer.Kind.TRANSACTIONAL,
                       dedupe_key=f"team_link_notice:{guardian_id}", user_id=guardian_id)
    return True


def remove(conn: sqlite3.Connection, org_id: int, guardian_id: int) -> dict[str, Any]:
    """A director undoes a sign-up that came through the link. The children and their training are untouched."""
    from . import guardians

    if not came_by_link(conn, org_id, guardian_id):
        raise TeamLinkError("That account was not made through the team link.")
    # The roster rows are the program's, not the account's. Let go of them first so deleting the account leaves
    # them in place, unclaimed, and the real parent can still sign up.
    conn.execute("UPDATE guardian_contacts SET guardian_id = NULL WHERE guardian_id = ? AND source = 'roster'",
                 (guardian_id,))
    conn.commit()
    out = guardians.erase_guardian(conn, guardian_id, also_children=False)
    return {"removed": True, "paused": out.get("children_paused", []), "kept": out.get("children_kept", [])}
