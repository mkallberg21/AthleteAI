"""Master admins who sign in with an email and a password, instead of pasting a key (offdays/master.py).

A master admin can see every program and every child on the platform, so this door is built tighter than a coach's:

* **Invited, never signed up.** `scripts/master_admin.py invite "<name>" <email>` makes the master admin and emails
  them a link that works once, for 72 hours. Opening it, they choose their own password (at least the app's own
  minimum length, and not built from their email). Nobody else ever sees the password; only a scrypt hash is kept.
* **A code by email on every new device.** After the password, a browser that has not finished signing in before is
  sent a six digit code that lasts ten minutes and allows five tries. A device that finishes is remembered for 30
  days. A stolen password alone is not enough.
* **Sessions are short unless asked.** Signing in gives a session that ends after 12 hours, or at once on Lock.
  "Keep me signed in on this device" makes it 30 days instead, kept in that browser so the page opens by itself;
  Lock on that device ends it, and so does revoking. A session works exactly where a master admin key works (it
  starts with the same prefix). A key is never kept in a browser, only a session.
* **Wrong passwords are throttled** per address and per email (offdays/throttle.py), and an unknown email takes the
  same time as a wrong password, so the page does not tell anyone which emails exist.
* No reset by email, on purpose: a forgotten password is fixed by revoking and inviting again.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any

from . import master as master_mod
from . import passwords as pw

INVITE_HOURS = 72
CODE_MINUTES = 10
CODE_TRIES = 5
DEVICE_DAYS = 30
SESSION_HOURS = 12
REMEMBER_DAYS = 30
SESSION_PREFIX = master_mod.KEY_PREFIX + "s"
INVITE_PATH = "/app/admin.html#invite="
WRONG = "That email and password do not match."
CODE_WRONG = "That code is not right, or it has expired. Sign in again for a new one."


class LoginError(ValueError):
    """Something that cannot be done. The message is safe to show."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _digest(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def valid_device(device: str | None) -> bool:
    d = device or ""
    return 16 <= len(d) <= 100 and d.replace("-", "").replace("_", "").isalnum()


# ------------------------------------------------------------------ invitations
def invite(conn: sqlite3.Connection, name: str, email: str) -> dict[str, Any]:
    """Make a master admin who signs in with an email and password. Returns the one-time invitation token."""
    email = pw.check_email(email)
    if conn.execute("SELECT 1 FROM master_logins WHERE email = ?", (email,)).fetchone():
        raise LoginError("That email already belongs to a master admin.")
    made = master_mod.add(conn, name)  # its key is never shown: this person signs in with a password
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute(
        "INSERT INTO master_logins(admin_id, email, pw_hash, invite_hash, invite_expires_at, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (made["id"], email, "", _digest(token), _iso(now + timedelta(hours=INVITE_HOURS)), _iso(now), _iso(now)))
    conn.commit()
    return {"id": made["id"], "name": made["name"], "email": email, "token": token}


def reinvite(conn: sqlite3.Connection, admin_id: int) -> dict[str, Any]:
    """A fresh invitation for someone who has not chosen a password yet, or has forgotten it. The old one dies."""
    row = conn.execute(
        "SELECT l.email, a.name FROM master_logins l JOIN master_admins a ON a.id = l.admin_id "
        "WHERE l.admin_id = ? AND a.revoked_at IS NULL", (admin_id,)).fetchone()
    if row is None:
        raise LoginError("No active master admin with an email sign in has that number.")
    token = secrets.token_urlsafe(32)
    now = _now()
    conn.execute("UPDATE master_logins SET pw_hash = '', invite_hash = ?, invite_expires_at = ?, updated_at = ? "
                 "WHERE admin_id = ?", (_digest(token), _iso(now + timedelta(hours=INVITE_HOURS)), _iso(now), admin_id))
    conn.execute("DELETE FROM master_sessions WHERE admin_id = ?", (admin_id,))
    conn.execute("DELETE FROM master_devices WHERE admin_id = ?", (admin_id,))
    conn.commit()
    return {"id": admin_id, "name": row["name"], "email": row["email"], "token": token}


def invitation(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT l.admin_id, l.email, a.name FROM master_logins l JOIN master_admins a ON a.id = l.admin_id "
        "WHERE l.invite_hash = ? AND l.invite_expires_at > ? AND a.revoked_at IS NULL",
        (_digest(token or ""), _iso(_now()))).fetchone()
    return dict(row) if row else None


def accept(conn: sqlite3.Connection, token: str, password: str, device: str, remember: bool = False) -> dict[str, Any]:
    """Choose a password from the invitation. Opening the email proves the address, so this device is trusted."""
    found = invitation(conn, token)
    if found is None:
        raise LoginError("This invitation has expired or was already used. Ask for a new one.")
    pw.check_password(password, found["email"])
    if not valid_device(device):
        raise LoginError("Reload the page and try again.")
    now = _iso(_now())
    conn.execute("UPDATE master_logins SET pw_hash = ?, invite_hash = NULL, invite_expires_at = NULL, updated_at = ? "
                 "WHERE admin_id = ?", (pw.hash_password(password), now, found["admin_id"]))
    _trust(conn, found["admin_id"], device)
    return _session(conn, found["admin_id"], found["name"], remember)


# ------------------------------------------------------------------ signing in
def _trust(conn: sqlite3.Connection, admin_id: int, device: str) -> None:
    conn.execute("INSERT OR REPLACE INTO master_devices(admin_id, device_hash, last_used_at) VALUES (?,?,?)",
                 (admin_id, _digest(device), _iso(_now())))


def _trusted(conn: sqlite3.Connection, admin_id: int, device: str) -> bool:
    cutoff = _iso(_now() - timedelta(days=DEVICE_DAYS))
    return conn.execute("SELECT 1 FROM master_devices WHERE admin_id = ? AND device_hash = ? AND last_used_at >= ?",
                        (admin_id, _digest(device), cutoff)).fetchone() is not None


def _session(conn: sqlite3.Connection, admin_id: int, name: str, remember: bool = False) -> dict[str, Any]:
    now = _now()
    conn.execute("DELETE FROM master_sessions WHERE expires_at < ?", (_iso(now),))
    token = SESSION_PREFIX + secrets.token_urlsafe(32)
    hours = REMEMBER_DAYS * 24 if remember else SESSION_HOURS
    conn.execute("INSERT INTO master_sessions(token_hash, admin_id, created_at, expires_at) VALUES (?,?,?,?)",
                 (_digest(token), admin_id, _iso(now), _iso(now + timedelta(hours=hours))))
    conn.commit()
    return {"token": token, "name": name, "hours": hours, "remember": bool(remember)}


def check_password(conn: sqlite3.Connection, email: str, password: str) -> dict[str, Any] | None:
    """The active master admin with this email and password, else None, in the same time either way."""
    email = (email or "").strip().lower()
    row = conn.execute(
        "SELECT l.admin_id, l.email, l.pw_hash, a.name FROM master_logins l JOIN master_admins a ON a.id = l.admin_id "
        "WHERE l.email = ? AND a.revoked_at IS NULL", (email,)).fetchone()
    if row is None or not row["pw_hash"]:
        pw.burn_time()
        return None
    return dict(row) if pw.verify_password(password or "", row["pw_hash"]) else None


def start(conn: sqlite3.Connection, found: dict[str, Any], device: str, send_code, remember: bool = False) -> dict[str, Any]:
    """After a right password: a session on a known device, otherwise a code by email and a challenge to finish."""
    if not valid_device(device):
        raise LoginError("Reload the page and try again.")
    if _trusted(conn, found["admin_id"], device):
        _trust(conn, found["admin_id"], device)
        return _session(conn, found["admin_id"], found["name"], remember)
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = secrets.token_urlsafe(24)
    now = _now()
    conn.execute("DELETE FROM master_codes WHERE admin_id = ? OR expires_at < ?", (found["admin_id"], _iso(now)))
    conn.execute(
        "INSERT INTO master_codes(challenge_hash, admin_id, code_hash, device_hash, tries, created_at, expires_at) "
        "VALUES (?,?,?,?,0,?,?)",
        (_digest(challenge), found["admin_id"], _digest(code), _digest(device), _iso(now),
         _iso(now + timedelta(minutes=CODE_MINUTES))))
    conn.commit()
    if not send_code(found["email"], found["name"], code):
        conn.execute("DELETE FROM master_codes WHERE challenge_hash = ?", (_digest(challenge),))
        conn.commit()
        raise LoginError("The sign in code could not be emailed just now. Try again in a few minutes.")
    return {"second_step": True, "challenge": challenge, "email_hint": _hint(found["email"]),
            "minutes": CODE_MINUTES}


def _hint(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}{'*' * max(1, len(local) - 2)}@{domain}"


def finish(conn: sqlite3.Connection, challenge: str, code: str, device: str, remember: bool = False) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.id, c.admin_id, c.code_hash, c.device_hash, c.tries, a.name FROM master_codes c "
        "JOIN master_admins a ON a.id = c.admin_id "
        "WHERE c.challenge_hash = ? AND c.expires_at > ? AND a.revoked_at IS NULL",
        (_digest(challenge or ""), _iso(_now()))).fetchone()
    if row is None or row["device_hash"] != _digest(device or ""):
        raise LoginError(CODE_WRONG)
    given = "".join(ch for ch in (code or "") if ch.isdigit())
    if not hmac.compare_digest(_digest(given), row["code_hash"]):
        tries = int(row["tries"]) + 1
        if tries >= CODE_TRIES:
            conn.execute("DELETE FROM master_codes WHERE id = ?", (row["id"],))
        else:
            conn.execute("UPDATE master_codes SET tries = ? WHERE id = ?", (tries, row["id"]))
        conn.commit()
        raise LoginError(CODE_WRONG)
    conn.execute("DELETE FROM master_codes WHERE id = ?", (row["id"],))
    _trust(conn, row["admin_id"], device)
    return _session(conn, row["admin_id"], row["name"], remember)


def session_admin(conn: sqlite3.Connection, token: str) -> dict[str, Any] | None:
    """The master admin behind a live session token, or None. Revoked admins have none."""
    if not (token or "").startswith(SESSION_PREFIX):
        return None
    row = conn.execute(
        "SELECT a.id, a.name FROM master_sessions s JOIN master_admins a ON a.id = s.admin_id "
        "WHERE s.token_hash = ? AND s.expires_at > ? AND a.revoked_at IS NULL",
        (_digest(token), _iso(_now()))).fetchone()
    return {"id": int(row["id"]), "name": row["name"]} if row else None


def sign_out(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM master_sessions WHERE token_hash = ?", (_digest(token or ""),))
    conn.commit()


# ------------------------------------------------------------------ the emails
def compose_invite(name: str, link: str) -> tuple[str, str, str]:
    first = (name or "").split()[0] if name else "there"
    subject = "Your 0FFDAYS master admin sign in"
    text = (f"Hi {first},\n\nYou have been made a master admin of 0FFDAYS. Open this link to choose your password:\n\n"
            f"{link}\n\nThe link works once, for {INVITE_HOURS} hours. After that you sign in at the same page with "
            f"this email address and your password, and the first time on each new device we email you a code.\n\n"
            "A master admin can see every program and every child on 0FFDAYS. Please keep your password to "
            "yourself and use one you do not use anywhere else.")
    html = (f"<p>Hi {escape(first)},</p><p>You have been made a master admin of 0FFDAYS. Open this link to choose "
            f"your password:</p><p><a href=\"{escape(link)}\">Choose my password</a></p>"
            f"<p>The link works once, for {INVITE_HOURS} hours. After that you sign in at the same page with this "
            "email address and your password, and the first time on each new device we email you a code.</p>"
            "<p>A master admin can see every program and every child on 0FFDAYS. Please keep your password to "
            "yourself and use one you do not use anywhere else.</p>")
    return subject, text, html


def compose_code(name: str, code: str) -> tuple[str, str, str]:
    subject = f"Your 0FFDAYS sign in code: {code}"
    text = (f"Your code to finish signing in to the 0FFDAYS master admin page is {code}. It lasts {CODE_MINUTES} "
            "minutes.\n\nIf you did not just sign in, someone has your password: tell Matt Kallberg at once.")
    html = (f"<p>Your code to finish signing in to the 0FFDAYS master admin page is</p>"
            f"<p style=\"font-size:1.6em;letter-spacing:.2em\"><b>{escape(code)}</b></p>"
            f"<p>It lasts {CODE_MINUTES} minutes.</p><p>If you did not just sign in, someone has your password: "
            "tell Matt Kallberg at once.</p>")
    return subject, text, html


def send(conn: sqlite3.Connection, to: str, message: tuple[str, str, str], dedupe: str) -> bool:
    """Queue one email and send it now. True only if the provider took it."""
    from . import mailer

    subject, text, html = message
    if not mailer.CONFIG.smtp_configured:
        return False
    queued = mailer.enqueue(conn, to_email=to, subject=subject, html=html, text=text,
                            kind=mailer.Kind.TRANSACTIONAL, dedupe_key=f"{dedupe}:{secrets.token_hex(6)}")
    if queued is None:
        return False
    mailer.flush(conn, only_ids=[queued])
    row = conn.execute("SELECT status FROM email_outbox WHERE id = ?", (queued,)).fetchone()
    return bool(row and row["status"] == "sent")


def invite_link(token: str) -> str:
    from . import mailer

    base = (mailer.CONFIG.app_base_url or "").rstrip("/")
    return f"{base}{INVITE_PATH}{token}"
