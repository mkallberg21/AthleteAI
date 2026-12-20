"""How long a sign-in lasts, and how to end it everywhere.

Every person has a short sign-in code (the one inside the link a parent sends a child, or a director sends a coach).
It used to work for ever, on every phone it was ever opened on. Three rules now bound it.

**Ninety days unused, and it is switched off.** A code nobody has used for `IDLE_DAYS` stops working. An athlete who
trains never notices; a phone left in a drawer, or a link in an old email, stops being a way in. The way back is the
same as for a lost link: a parent sends a new one, a coach or director re-sends one, a parent asks for a link by
email. The clock for codes that existed before this rule starts on the day the rule arrived, so nobody was signed
out by the upgrade.

**A coach or director with a password signs in with it.** Once staff have made an email and password, the short
code they had before stops working (after a day's grace, so the page they made the password on keeps working).
A six-character code is fine for a child at a kitchen table and too little to guard a whole program. A link the
director sends them afterwards works, because that is the director deciding to let them in.

**Sign out everywhere.** A parent or a staff member can end every sign-in they have, on every phone and browser:
the code is replaced, password sessions end, and the phone app stops getting their alerts. Offered only to someone
who has a way back in (a password, or for a parent an email address a link can be sent to). For an athlete this is
the parent's job and already exists: sending the child a new link retires the old one everywhere.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import fresh_token, hash_token, transaction

#: A code nobody has used for this long stops working.
IDLE_DAYS = 90
#: How long the old code keeps working after staff make a password, so the page they made it on is not signed out.
PASSWORD_GRACE_HOURS = 24

EXPIRED = ("This sign-in has not been used for 90 days, so it was switched off to keep the account safe. "
           "Ask for a new link: an athlete from a parent or coach, a parent or coach from the program.")
USE_PASSWORD = "This account has an email and password now. Sign in with those."
NO_WAY_BACK = ("You have no email and password yet, so signing out everywhere would lock you out. "
               "Make a login first, then try again.")
META_KEY = "signin_expiry_from"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def stamp() -> str:
    """Now, as the code-replaced time is written."""
    return _now().isoformat()


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def rule_started(conn: sqlite3.Connection) -> datetime | None:
    """When this database first had the rule (set once by db.migrate)."""
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (META_KEY,)).fetchone()
    return _parse(row["value"]) if row else None


def refusal(conn: sqlite3.Connection, user_id: int, now: datetime | None = None) -> str:
    """Why this person's short code may not sign them in, or '' when it may."""
    now = now or _now()
    row = conn.execute(
        "SELECT role, created_at, last_seen_at, token_at FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return ""
    issued = _parse(row["token_at"])
    if row["role"] in ("coach", "director"):
        cred = conn.execute("SELECT created_at FROM credentials WHERE user_id = ?", (user_id,)).fetchone()
        made = _parse(cred["created_at"]) if cred else None
        if made is not None and (issued is None or issued < made) and now > made + timedelta(hours=PASSWORD_GRACE_HOURS):
            return USE_PASSWORD
    marks = [m for m in (_parse(row["last_seen_at"]), issued, _parse(row["created_at"]), rule_started(conn)) if m]
    if marks and now - max(marks) > timedelta(days=IDLE_DAYS):
        return EXPIRED
    return ""


def has_way_back(conn: sqlite3.Connection, user_id: int) -> bool:
    """Could this person sign in again by themselves after every sign-in is ended?"""
    if conn.execute("SELECT 1 FROM credentials WHERE user_id = ?", (user_id,)).fetchone() is not None:
        return True
    row = conn.execute("SELECT role, email FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row and row["role"] == "guardian" and (row["email"] or "").strip())


def sign_out_everywhere(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    """End every sign-in this person has. The caller has checked `has_way_back`."""
    stamp = _now().isoformat()
    with transaction(conn) as c:
        # A code nobody holds: the old one stops working and nothing replaces it.
        c.execute("UPDATE users SET token_hash = ?, token_at = ? WHERE id = ?",
                  (hash_token(fresh_token(conn)), stamp, user_id))
        sessions = c.execute("DELETE FROM staff_sessions WHERE user_id = ?", (user_id,)).rowcount
        phones = c.execute("DELETE FROM device_tokens WHERE user_id = ?", (user_id,)).rowcount
        browsers = c.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,)).rowcount
        # Every device is a new device again: the next sign-in needs the emailed code (offdays/second_step.py).
        c.execute("DELETE FROM trusted_devices WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM login_challenges WHERE user_id = ?", (user_id,))
    return {"signed_out": True, "sessions_ended": sessions, "phones_forgotten": phones + browsers}
