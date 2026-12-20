"""A second step when a coach or director signs in on a device the program has not seen them use.

A director's password opens every child's record in the program. Passwords get reused and stolen, so a password
alone, typed on a device that has never signed this person in, is not enough: a six digit code is emailed to the
address on the account and has to be typed as well. After that the device is remembered for `TRUST_DAYS` of use,
so the same laptop or phone is not asked again.

When it applies: staff only, with an address they have confirmed (a code sent to an address nobody has proved is
theirs protects nothing and could lock them out), on a server that can send email.

When it does not: when the server has switched it off (`OFFDAYS_SECOND_STEP=0`), and if the email cannot be handed to the mail provider at that moment, sign-in goes ahead on the
password alone and the fact is logged. A program must not be locked out of its own dashboard by a mail outage; the
price is that the second step is only as available as the mail provider.

The code lasts ten minutes, works once, and five wrong tries end it. Only hashes of the code and the device are
kept. "Sign out everywhere" forgets every remembered device.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from html import escape

from . import mailer

logger = logging.getLogger(__name__)

CODE_MINUTES = 10
MAX_TRIES = 5
TRUST_DAYS = 90
#: On unless the server sets OFFDAYS_SECOND_STEP=0 (the switch for a mail provider that is failing). The tests of
#: other things switch it off (tests/conftest.py); the tests of this switch it on.
ENABLED = os.environ.get("OFFDAYS_SECOND_STEP", "1") != "0"
OUT_OF_DATE = "This page is out of date. Refresh it, then sign in again."
WRONG = "That code is not right, or it has run out. Sign in again to get a new one."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(when: datetime) -> str:
    return when.isoformat()


def _digest(value: str) -> str:
    return hashlib.sha256((value or "").strip().encode("utf-8")).hexdigest()


def valid_device(device: str | None) -> bool:
    return isinstance(device, str) and 16 <= len(device.strip()) <= 100


def applies(conn: sqlite3.Connection, user_id: int, role: str) -> bool:
    """Is this someone the second step is for at all?"""
    if not ENABLED or role not in ("coach", "director") or not mailer.CONFIG.smtp_configured:
        return False
    row = conn.execute("SELECT email_verified_at FROM credentials WHERE user_id = ?", (user_id,)).fetchone()
    return bool(row and row["email_verified_at"])


def trusted(conn: sqlite3.Connection, user_id: int, device: str) -> bool:
    """Has this person finished signing in on this device lately? Using it keeps it remembered."""
    cutoff = _iso(_now() - timedelta(days=TRUST_DAYS))
    row = conn.execute(
        "SELECT id FROM trusted_devices WHERE user_id = ? AND device_hash = ? AND last_used_at >= ?",
        (user_id, _digest(device), cutoff)).fetchone()
    if row is None:
        return False
    conn.execute("UPDATE trusted_devices SET last_used_at = ? WHERE id = ?", (_iso(_now()), row["id"]))
    conn.commit()
    return True


def masked(email: str) -> str:
    """m***@example.com: enough to know which inbox, not enough to learn the address."""
    name, _, domain = (email or "").partition("@")
    return f"{name[:1]}***@{domain}" if name and domain else "your email"


def _compose(code: str) -> tuple[str, str, str]:
    subject = f"{code} is your 0FFDAYS sign-in code"
    tail = (f"It works once and lasts {CODE_MINUTES} minutes. If you did not just try to sign in, someone has your "
            "password: sign in and change it, then use \u201cSign out everywhere\u201d.")
    foot = "This message was sent automatically and the mailbox is not monitored, so please do not reply."
    text = f"Your 0FFDAYS sign-in code is {code}\n\nType it on the sign-in page to finish signing in. {tail}\n\n{foot}"
    html = ("<p>Your 0FFDAYS sign-in code is</p>"
            f'<p style="font-size:28px;letter-spacing:4px;font-weight:700">{escape(code)}</p>'
            f"<p>Type it on the sign-in page to finish signing in. {escape(tail)}</p>"
            f'<p style="color:#666;font-size:90%">{escape(foot)}</p>')
    return subject, text, html


def start(conn: sqlite3.Connection, user_id: int, device: str) -> dict[str, str] | None:
    """Email a code and return {"challenge", "sent_to"}; None if the email could not be sent just now."""
    cred = conn.execute("SELECT email FROM credentials WHERE user_id = ?", (user_id,)).fetchone()
    if cred is None:
        return None
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = secrets.token_urlsafe(24)
    now = _now()
    subject, text, html = _compose(code)
    try:
        queued = mailer.enqueue(
            conn, to_email=cred["email"], subject=subject, html=html, text=text, kind=mailer.Kind.TRANSACTIONAL,
            dedupe_key=f"second_step:{user_id}:{secrets.token_hex(6)}", user_id=user_id)
        if queued is None:
            return None
        mailer.flush(conn, only_ids=[queued])
        sent = conn.execute("SELECT status FROM email_outbox WHERE id = ?", (queued,)).fetchone()
        # The code is not left lying in the outbox once it has gone (or failed to).
        conn.execute("UPDATE email_outbox SET subject = ?, html_body = '', text_body = '' WHERE id = ?",
                     ("0FFDAYS sign-in code", queued))
        conn.commit()
        if not (sent and sent["status"] == "sent"):
            # Not sent, and its words are gone: do not let the hourly retry send an empty message.
            conn.execute("DELETE FROM email_outbox WHERE id = ? AND status != 'sent'", (queued,))
            conn.commit()
            logger.warning("second step code could not be emailed to user %s; signing in on the password alone", user_id)
            return None
    except Exception:  # noqa: BLE001 - a mail fault must not take sign-in down with it
        logger.exception("second step failed for user %s; signing in on the password alone", user_id)
        return None
    conn.execute("DELETE FROM login_challenges WHERE user_id = ? OR expires_at < ?", (user_id, _iso(now)))
    conn.execute(
        "INSERT INTO login_challenges(token_hash, user_id, code_hash, device_hash, created_at, expires_at, tries) "
        "VALUES (?,?,?,?,?,?,0)",
        (_digest(challenge), user_id, _digest(code), _digest(device), _iso(now),
         _iso(now + timedelta(minutes=CODE_MINUTES))))
    conn.commit()
    return {"challenge": challenge, "sent_to": masked(cred["email"])}


def finish(conn: sqlite3.Connection, challenge: str, code: str, device: str) -> int | None:
    """Spend the code. Returns the user id and remembers the device, or None."""
    row = conn.execute("SELECT * FROM login_challenges WHERE token_hash = ?", (_digest(challenge),)).fetchone()
    if row is None:
        return None
    expired = datetime.fromisoformat(row["expires_at"]) <= _now()
    if expired or int(row["tries"]) >= MAX_TRIES or row["device_hash"] != _digest(device):
        conn.execute("DELETE FROM login_challenges WHERE token_hash = ?", (row["token_hash"],))
        conn.commit()
        return None
    if not secrets.compare_digest(row["code_hash"], _digest("".join(ch for ch in (code or "") if ch.isdigit()))):
        conn.execute("UPDATE login_challenges SET tries = tries + 1 WHERE token_hash = ?", (row["token_hash"],))
        conn.commit()
        return None
    now = _iso(_now())
    conn.execute("DELETE FROM login_challenges WHERE token_hash = ?", (row["token_hash"],))
    conn.execute(
        "INSERT INTO trusted_devices(user_id, device_hash, created_at, last_used_at) VALUES (?,?,?,?) "
        "ON CONFLICT(user_id, device_hash) DO UPDATE SET last_used_at = excluded.last_used_at",
        (row["user_id"], row["device_hash"], now, now))
    conn.commit()
    return int(row["user_id"])


def forget_devices(conn: sqlite3.Connection, user_id: int) -> int:
    return conn.execute("DELETE FROM trusted_devices WHERE user_id = ?", (user_id,)).rowcount
