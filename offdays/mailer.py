"""Outbound email: queueing, retries, suppression, and unsubscribe.

Composing a digest and actually getting it into a coach's inbox are different
problems, and the second one is where weekly email quietly stops working.

Four things this exists to get right:

* **Queue, then send.** A Monday job that mails a hundred coaches inside one
  SMTP session loses the whole week when the ninetieth times out. Composition
  writes rows; delivery drains them and can be re-run.
* **Idempotent queueing.** Every message carries a dedupe key. A cron that
  fires twice on a Monday queues once, so nobody gets the same digest twice.
* **Retry the transient, give up on the permanent.** A connection reset is
  worth another go in ten minutes; "no such mailbox" never will be, and
  retrying it forever damages the sending domain for everyone else.
* **An unsubscribe that works in one click.** Legally required for anything
  commercial, and the alternative to someone marking the mail as spam -- which
  costs far more than the one recipient.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import sqlite3
from html import escape
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from .config import CONFIG

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5

# Minutes to wait before each retry. Deliberately spread over hours rather than
# minutes: a mail server that is refusing connections now is usually still
# refusing them in sixty seconds, and hammering it makes the block worse.
BACKOFF_MINUTES = (5, 20, 60, 240)


class Kind:
    COACH_DIGEST = "coach_digest"
    GUARDIAN_DIGEST = "guardian_digest"
    #: A parent's copy of a message their child was sent (message_copy.py). A parent can switch this one off.
    MESSAGE_COPY = "message_copy"
    TRANSACTIONAL = "transactional"


# Mail a person cannot opt out of, because it is a direct response to something
# they did rather than a periodic broadcast.
ALWAYS_SEND = {Kind.TRANSACTIONAL}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Unsubscribe tokens
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    """Signing key for unsubscribe links.

    Falls back to a per-database constant when unset so links still work in
    development; a real deployment sets OFFDAYS_SECRET, and an unset secret
    means links are forgeable, not broken.
    """
    return (CONFIG.secret_key or "offdays-dev-secret").encode("utf-8")


def unsubscribe_token(user_id: int, kind: str) -> str:
    """A signed token identifying one person and one kind of mail.

    Signed rather than random so it needs no storage and cannot be enumerated:
    guessing another coach's unsubscribe link would otherwise let anyone switch
    off someone else's mail.
    """
    payload = f"{user_id}:{kind}"
    signature = hmac.new(_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{user_id}.{kind}.{signature}"


def verify_unsubscribe(token: str) -> tuple[int, str] | None:
    """Return (user_id, kind) if the token is genuine, else None."""
    try:
        user_part, kind, signature = token.split(".", 2)
        user_id = int(user_part)
    except (ValueError, AttributeError):
        return None
    expected = unsubscribe_token(user_id, kind).rsplit(".", 1)[-1]
    # Constant-time: a timing oracle here would let someone forge a token.
    if not hmac.compare_digest(signature, expected):
        return None
    return user_id, kind


def unsubscribe_url(user_id: int, kind: str) -> str:
    base = CONFIG.app_base_url.rstrip("/") if CONFIG.app_base_url else ""
    return f"{base}/api/email/unsubscribe?token={unsubscribe_token(user_id, kind)}"


def stop_token(email: str) -> str:
    """A signed token naming one ADDRESS, for mail to someone with no account (a parent who has not signed up)."""
    address = email.strip().lower()
    signature = hmac.new(_secret(), f"stop:{address}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{address.encode('utf-8').hex()}.{signature}"


def verify_stop(token: str) -> str | None:
    """The address if the token is genuine, else None."""
    try:
        packed, signature = token.split(".", 1)
        address = bytes.fromhex(packed).decode("utf-8")
    except (ValueError, AttributeError):
        return None
    if not hmac.compare_digest(signature, stop_token(address).rsplit(".", 1)[-1]):
        return None
    return address


def stop_url(email: str) -> str:
    base = CONFIG.app_base_url.rstrip("/") if CONFIG.app_base_url else ""
    return f"{base}/api/email/stop?token={stop_token(email)}"


# ---------------------------------------------------------------------------
# Preferences and suppression
# ---------------------------------------------------------------------------

def set_preference(
    conn: sqlite3.Connection, user_id: int, kind: str, enabled: bool
) -> None:
    conn.execute(
        "INSERT INTO email_preferences(user_id, kind, enabled, updated_at) "
        "VALUES (?,?,?,?) ON CONFLICT(user_id, kind) DO UPDATE SET "
        "enabled = excluded.enabled, updated_at = excluded.updated_at",
        (user_id, kind, 1 if enabled else 0, _iso(_now())),
    )
    conn.commit()


def wants(conn: sqlite3.Connection, user_id: int | None, kind: str) -> bool:
    """Whether this person still wants this kind of mail. Absent means yes."""
    if kind in ALWAYS_SEND or user_id is None:
        return True
    row = conn.execute(
        "SELECT enabled FROM email_preferences WHERE user_id = ? AND kind = ?",
        (user_id, kind),
    ).fetchone()
    return True if row is None else bool(row["enabled"])


def preferences(conn: sqlite3.Connection, user_id: int) -> dict[str, bool]:
    state = {Kind.COACH_DIGEST: True, Kind.GUARDIAN_DIGEST: True}
    for row in conn.execute(
        "SELECT kind, enabled FROM email_preferences WHERE user_id = ?", (user_id,)
    ):
        state[row["kind"]] = bool(row["enabled"])
    return state


def suppress(conn: sqlite3.Connection, email: str, reason: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO email_suppressions(email, reason, created_at) "
        "VALUES (?,?,?)",
        (email.strip().lower(), reason, _iso(_now())),
    )
    conn.commit()


def unsuppress(conn: sqlite3.Connection, email: str) -> None:
    conn.execute(
        "DELETE FROM email_suppressions WHERE email = ?", (email.strip().lower(),)
    )
    conn.commit()


def is_suppressed(conn: sqlite3.Connection, email: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM email_suppressions WHERE email = ?", (email.strip().lower(),)
    ).fetchone() is not None


# ---------------------------------------------------------------------------
# Queueing
# ---------------------------------------------------------------------------

def looks_like_email(value: str | None) -> bool:
    if not value:
        return False
    value = value.strip()
    if " " in value or value.count("@") != 1:
        return False
    local, _, domain = value.partition("@")
    return bool(local) and "." in domain and not domain.endswith(".")


def mail_held(conn: sqlite3.Connection, org_id: int | None) -> bool:
    """True while this program's email is on hold (the default).

    A program that cannot be found is held: when in doubt, nothing is sent.
    """
    if org_id is None:
        return True
    row = conn.execute(
        "SELECT mail_hold FROM organizations WHERE id = ?", (org_id,)
    ).fetchone()
    return row is None or bool(row["mail_hold"])


def link_fallback_html(url: str) -> str:
    """The link written out under a button, and itself a hyperlink.

    A button is a hyperlink too, but some mail programs strip button styling or show only its label. Writing the
    address out as clickable text means the link works in every one of them, and a person can still see where it goes.
    """
    u = escape(url)
    return (f'<p style="color:#555;font-size:90%;word-break:break-all">If the button does not work, open this link: '
            f'<a href="{u}">{u}</a></p>')


def clean_display_name(value: str | None, limit: int = 90) -> str:
    """A sender name that cannot break a header: no line breaks, quotes or angle brackets, bounded length."""
    cleaned = "".join(" " if c in "\r\n\t" else c for c in (value or ""))
    cleaned = cleaned.replace('"', "").replace("<", "").replace(">", "").replace("\\", "")
    return " ".join(cleaned.split())[:limit].strip()


def provider_ready() -> bool:
    """The server has a mail provider (whether or not any program has released its hold)."""
    return CONFIG.smtp_configured


def can_send(conn: sqlite3.Connection, org_id: int | None) -> bool:
    """The server has a mail provider AND the director has released the hold."""
    return CONFIG.smtp_configured and not mail_held(conn, org_id)


def enqueue(
    conn: sqlite3.Connection,
    *,
    to_email: str,
    subject: str,
    html: str,
    text: str,
    kind: str,
    dedupe_key: str,
    user_id: int | None = None,
    from_name: str = "",
    reply_to: str = "",
    attachment: str = "",
) -> int | None:
    """Queue one message. Returns its id, or None if it was not queued.

    `from_name` / `reply_to` make it a message sent by 0FFDAYS on behalf of a person: the sender line reads
    "<from_name>" on the program's own mail address, and a reply goes to `reply_to` (their coach), not to a
    mailbox nobody reads.

    Not queued means one of: a duplicate, an opt-out, a suppressed address, or
    an address that is not an address. All four are ordinary outcomes rather
    than errors -- a weekly job runs over everyone and most weeks some of them
    do not get mail.
    """
    if not looks_like_email(to_email):
        return None
    if not wants(conn, user_id, kind):
        return None
    if is_suppressed(conn, to_email):
        return None

    now = _now()
    from_name = clean_display_name(from_name)
    reply_to = (reply_to or "").strip()
    if reply_to and (not looks_like_email(reply_to) or any(c in reply_to for c in "\r\n,;<>")):
        reply_to = ""
    try:
        cur = conn.execute(
            "INSERT INTO email_outbox(user_id, to_email, subject, html_body, text_body, "
            "kind, dedupe_key, queued_at, next_attempt_at, from_name, reply_to, attachment) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                user_id, to_email.strip(), subject, html, text, kind,
                dedupe_key, _iso(now), _iso(now), from_name, reply_to, attachment,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        # Already queued this exact message. The cron ran twice; that is fine.
        return None


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

@dataclass
class SendResult:
    ok: bool
    permanent: bool = False
    error: str = ""


class Transport(Protocol):
    """Where a mail provider plugs in."""

    def send(
        self, to_email: str, subject: str, html: str, text: str, headers: dict[str, str]
    ) -> SendResult:
        ...


class SmtpTransport:
    """Delivery over SMTP using the standard library."""

    def send(
        self, to_email: str, subject: str, html: str, text: str, headers: dict[str, str],
        attachments: list[tuple[str, str, bytes]] | None = None,
    ) -> SendResult:
        import smtplib
        import ssl
        from email.message import EmailMessage

        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = headers.get("From") or CONFIG.smtp_from
        message["To"] = to_email
        for name, value in headers.items():
            if name != "From":
                message[name] = value
        message.set_content(text)
        message.add_alternative(html, subtype="html")
        for filename, mime, data in attachments or ():
            maintype, _, subtype = mime.partition("/")
            message.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=filename)

        try:
            with smtplib.SMTP(CONFIG.smtp_host, CONFIG.smtp_port, timeout=20) as server:
                # A context of our own, so the mail server's certificate and name are checked. Called bare,
                # starttls() encrypts without checking either, and anyone in the path could stand in for it.
                server.starttls(context=ssl.create_default_context())
                if CONFIG.smtp_user:
                    server.login(CONFIG.smtp_user, CONFIG.smtp_password)
                server.send_message(message)
            return SendResult(ok=True)
        except smtplib.SMTPRecipientsRefused as exc:
            return SendResult(ok=False, permanent=True, error=str(exc))
        except smtplib.SMTPResponseException as exc:
            # 5xx is the server saying "never"; 4xx is "not right now".
            return SendResult(
                ok=False, permanent=500 <= exc.smtp_code < 600, error=str(exc)
            )
        except Exception as exc:  # noqa: BLE001 -- network faults are transient
            return SendResult(ok=False, error=str(exc))


class ConsoleTransport:
    """Logs instead of sending. The default when no SMTP host is configured.

    Deliberately reports success: in development the queue should drain and be
    observable, not pile up pretending the mail server is down.
    """

    def send(
        self, to_email: str, subject: str, html: str, text: str, headers: dict[str, str],
        attachments: list[tuple[str, str, bytes]] | None = None,
    ) -> SendResult:
        log.info("[email] to=%s subject=%s attachments=%d", to_email, subject, len(attachments or ()))
        return SendResult(ok=True)


def default_transport() -> Transport:
    return SmtpTransport() if CONFIG.smtp_configured else ConsoleTransport()


def _headers(row: sqlite3.Row) -> dict[str, str]:
    """Headers every message carries.

    List-Unsubscribe is what turns a "this is spam" click into a quiet opt-out
    in most modern clients, which protects deliverability for every other
    recipient on the domain.
    """
    headers = {
        "Message-ID": (
            f"<{row['kind']}-{row['id']}-"
            f"{hashlib.sha256(row['dedupe_key'].encode()).hexdigest()[:12]}"
            f"@offdays>"
        ),
        "Auto-Submitted": "auto-generated",
    }
    # Sent by 0FFDAYS on behalf of a person: their name on the program's own address, replies to them.
    keys = row.keys()
    if "from_name" in keys and row["from_name"]:
        from email.utils import formataddr, parseaddr
        address = parseaddr(CONFIG.smtp_from)[1]
        if address:
            headers["From"] = formataddr((row["from_name"], address))
    if "reply_to" in keys and row["reply_to"]:
        headers["Reply-To"] = row["reply_to"]
    if row["user_id"] and row["kind"] not in ALWAYS_SEND:
        url = unsubscribe_url(row["user_id"], row["kind"])
        if url.startswith("http"):
            headers["List-Unsubscribe"] = f"<{url}>"
            headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    return headers


def _attachments(conn: sqlite3.Connection, row: sqlite3.Row) -> list[tuple[str, str, bytes]]:
    """What a queued message carries, made now. A failure here sends the message without it rather than not at all."""
    if "attachment" not in row.keys() or not row["attachment"]:
        return []
    try:
        if row["attachment"].startswith("invoice:"):
            from . import wire_invoice
            return wire_invoice.attachments_for(conn, row["attachment"])
        from . import parent_guide
        return parent_guide.attachments_for(conn, row["attachment"])
    except Exception:  # noqa: BLE001
        log.warning("could not make the attachment for outbox message %s", row["id"], exc_info=True)
        return []


def _takes_attachments(transport: Any) -> bool:
    """A transport written before attachments existed has the old five-argument `send`; leave it alone."""
    import inspect
    try:
        params = inspect.signature(transport.send).parameters
    except (TypeError, ValueError):
        return False
    return "attachments" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def flush(
    conn: sqlite3.Connection,
    transport: Transport | None = None,
    limit: int = 100,
    now: datetime | None = None,
    only_ids: list[int] | None = None,
) -> dict[str, int]:
    """Attempt delivery of everything due. Safe to call repeatedly.

    `only_ids` narrows it to those messages and nothing else. A request that has
    just queued one message uses it to send that one at once without also sending
    whatever else happens to be waiting for the hourly run.
    """
    transport = transport or default_transport()
    now = now or _now()
    stats = {"sent": 0, "retrying": 0, "failed": 0, "suppressed": 0}

    if only_ids is not None and not only_ids:
        return stats
    narrow = ""
    params: list[Any] = [_iso(now)]
    if only_ids:
        narrow = f"AND id IN ({','.join('?' * len(only_ids))}) "
        params += list(only_ids)
    rows = conn.execute(
        "SELECT * FROM email_outbox WHERE status = 'queued' AND next_attempt_at <= ? "
        + narrow + "ORDER BY queued_at LIMIT ?",
        (*params, limit),
    ).fetchall()

    for row in rows:
        # Someone may have unsubscribed between queueing and sending.
        if is_suppressed(conn, row["to_email"]) or not wants(
            conn, row["user_id"], row["kind"]
        ):
            conn.execute(
                "UPDATE email_outbox SET status = 'suppressed' WHERE id = ?", (row["id"],)
            )
            stats["suppressed"] += 1
            continue

        extra: dict[str, Any] = {}
        attachments = _attachments(conn, row)
        if attachments and _takes_attachments(transport):
            extra["attachments"] = attachments
        result = transport.send(
            row["to_email"], row["subject"], row["html_body"],
            row["text_body"], _headers(row), **extra,
        )
        attempts = int(row["attempts"]) + 1

        if result.ok:
            conn.execute(
                "UPDATE email_outbox SET status = 'sent', attempts = ?, sent_at = ? "
                "WHERE id = ?",
                (attempts, _iso(now), row["id"]),
            )
            stats["sent"] += 1
            continue

        give_up = result.permanent or attempts >= MAX_ATTEMPTS
        if give_up:
            conn.execute(
                "UPDATE email_outbox SET status = 'failed', attempts = ?, last_error = ? "
                "WHERE id = ?",
                (attempts, result.error[:500], row["id"]),
            )
            stats["failed"] += 1
            # A permanently rejected address is retired so the next weekly run
            # does not queue for it again.
            if result.permanent:
                suppress(conn, row["to_email"], f"hard bounce: {result.error[:200]}")
        else:
            delay = BACKOFF_MINUTES[min(attempts - 1, len(BACKOFF_MINUTES) - 1)]
            conn.execute(
                "UPDATE email_outbox SET attempts = ?, last_error = ?, next_attempt_at = ? "
                "WHERE id = ?",
                (
                    attempts, result.error[:500],
                    _iso(now + timedelta(minutes=delay)), row["id"],
                ),
            )
            stats["retrying"] += 1

    conn.commit()
    return stats


def outbox_summary(conn: sqlite3.Connection, limit: int = 50) -> dict[str, Any]:
    """What has been sent, what is stuck, and why.

    Exists so "did the coach actually get it?" has an answer other than a
    shrug.
    """
    counts = {
        row["status"]: row["n"]
        for row in conn.execute(
            "SELECT status, COUNT(*) AS n FROM email_outbox GROUP BY status"
        )
    }
    recent = [
        dict(r)
        for r in conn.execute(
            "SELECT id, to_email, subject, kind, status, attempts, last_error, "
            "       queued_at, sent_at FROM email_outbox "
            "ORDER BY queued_at DESC LIMIT ?",
            (limit,),
        )
    ]
    return {"counts": counts, "recent": recent}


def prune(conn: sqlite3.Connection, days: int = 90) -> int:
    """Drop delivered mail past the retention window. Failures are kept."""
    cutoff = _iso(_now() - timedelta(days=days))
    cur = conn.execute(
        "DELETE FROM email_outbox WHERE status = 'sent' AND sent_at < ?", (cutoff,)
    )
    conn.commit()
    return cur.rowcount
