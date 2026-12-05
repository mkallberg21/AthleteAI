"""Notifications on the phone, for people who have the 0FFDAYS app.

The app (mobile-expo/) hands the server a device token when someone signs in on it. Anything that lands in that
person's alerts is then also sent to the phone: a note from a coach, a new challenge, a badge, and for a parent the
copy of what their child was sent.

Rules, and why:

* **Daytime only.** Nothing is sent to a phone before 8am or from 9pm, by the program's clock. Most of these phones
  belong to children, and the weekly challenge is made just after midnight on Monday. What is held overnight goes
  out in the morning.
* **Nothing old.** An alert older than `MAX_AGE_HOURS` is never sent. Turning this on must not replay weeks of
  alerts onto a phone, and a "train today" from yesterday is wrong by the time it arrives.
* **Nothing from before the phone signed in,** and nothing already read in the app.
* **A dead token is retired** the first time the push service says the app is gone, so it is not tried for ever.
* **It never gets in the way.** A failure here is logged and the alert is still in the app.

Delivery is through Expo's push service, which carries to Apple and Google. The message is the alert's own title
and text, so what a phone shows is exactly what the app shows.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from . import clock

log = logging.getLogger(__name__)

EXPO_URL = "https://exp.host/--/api/v2/push/send"
#: Local hours a phone may be sent something: from 8:00 up to, not including, 21:00.
DAY_STARTS = 8
DAY_ENDS = 21
MAX_AGE_HOURS = 18
MAX_DEVICES_PER_USER = 5
#: Send right after a request that made an alert. Tests switch this off (tests/conftest.py) so none of them can
#: reach the real push service; OFFDAYS_APP_PUSH=0 switches it off on a server.
LIVE = os.environ.get("OFFDAYS_APP_PUSH", "1") != "0"
BATCH = 100

Poster = Callable[[list[dict[str, Any]]], list[dict[str, Any]]]


def _iso(when: datetime) -> str:
    # Whole seconds, like the alerts' own timestamps: an alert made in the same second a phone signed in is "after".
    return when.replace(microsecond=0).isoformat()


def valid_token(token: str) -> bool:
    """An Expo push token and nothing else: this string is sent to a third party, so it is not taken on trust."""
    if not isinstance(token, str) or len(token) > 200:
        return False
    for head in ("ExponentPushToken[", "ExpoPushToken["):
        if token.startswith(head) and token.endswith("]"):
            inner = token[len(head):-1]
            return 10 <= len(inner) <= 160 and all(c.isalnum() or c in "-_" for c in inner)
    return False


def save_device(conn: sqlite3.Connection, user_id: int, token: str, platform: str = "") -> None:
    """Remember this phone for this person. A phone belongs to whoever signed in on it last."""
    now = _iso(datetime.now(timezone.utc))
    platform = platform if platform in ("ios", "android") else ""
    conn.execute(
        "INSERT INTO device_tokens(user_id, token, platform, created_at, seen_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(token) DO UPDATE SET user_id = excluded.user_id, platform = excluded.platform, "
        "seen_at = excluded.seen_at, failed_at = NULL, "
        "created_at = CASE WHEN device_tokens.user_id = excluded.user_id THEN device_tokens.created_at ELSE excluded.created_at END",
        (user_id, token, platform, now, now))
    # Keep the newest few: a person who has been through six phones is not sent six copies.
    conn.execute(
        "DELETE FROM device_tokens WHERE user_id = ? AND id NOT IN "
        "(SELECT id FROM device_tokens WHERE user_id = ? ORDER BY seen_at DESC, id DESC LIMIT ?)",
        (user_id, user_id, MAX_DEVICES_PER_USER))
    conn.commit()


def forget_device(conn: sqlite3.Connection, user_id: int, token: str) -> bool:
    """Signing out on a phone stops alerts to that phone. Only the person it is registered to can do it."""
    n = conn.execute("DELETE FROM device_tokens WHERE token = ? AND user_id = ?", (token, user_id)).rowcount
    conn.commit()
    return n > 0


def is_daytime(now: datetime | None = None) -> bool:
    local = (now or datetime.now(timezone.utc)).astimezone(clock.zone())
    return DAY_STARTS <= local.hour < DAY_ENDS


def _http_post(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    req = urllib.request.Request(
        EXPO_URL, data=json.dumps(messages).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed https address above
        return list(json.loads(resp.read().decode("utf-8")).get("data") or [])


def pending(conn: sqlite3.Connection, now: datetime | None = None, limit: int = 500) -> list[sqlite3.Row]:
    """Alerts that should go to a phone and have not: one row per alert per phone."""
    now = now or datetime.now(timezone.utc)
    cutoff = _iso(now - timedelta(hours=MAX_AGE_HOURS))
    return conn.execute(
        "SELECT n.id, n.title, n.body, n.link, d.id AS device_id, d.token FROM notifications n "
        "JOIN device_tokens d ON d.user_id = n.user_id AND d.failed_at IS NULL "
        "WHERE n.app_pushed_at IS NULL AND n.read_at IS NULL AND n.created_at >= ? AND n.created_at >= d.created_at "
        "ORDER BY n.id, d.id LIMIT ?", (cutoff, limit)).fetchall()


def dispatch(conn: sqlite3.Connection, now: datetime | None = None, post: Poster | None = None) -> dict[str, int]:
    """Send what is waiting. Safe to run as often as wanted: an alert goes to a phone once."""
    stats = {"sent": 0, "held_for_morning": 0, "failed": 0, "retired": 0}
    now = now or datetime.now(timezone.utc)
    rows = pending(conn, now)
    if not rows:
        return stats
    if not is_daytime(now):
        stats["held_for_morning"] = len({r["id"] for r in rows})
        return stats
    post = post or _http_post
    for start in range(0, len(rows), BATCH):
        chunk = rows[start:start + BATCH]
        # Marked BEFORE the send: two runs at once (the hourly job and one fired by a request) must not both send it.
        # An alert whose send then fails is not retried; it is still in the app, and a late repeat is worse than none.
        ids = sorted({r["id"] for r in chunk})
        took = conn.execute(
            f"UPDATE notifications SET app_pushed_at = ? WHERE app_pushed_at IS NULL AND id IN ({','.join('?' * len(ids))})",
            (_iso(now), *ids)).rowcount
        conn.commit()
        if took != len(ids):
            # Another run took some of these a moment ago. Leave the whole batch to it rather than send twice.
            continue
        messages = [{"to": r["token"], "title": r["title"], "body": r["body"] or "", "sound": "default",
                     "data": {"link": r["link"] or ""}} for r in chunk]
        try:
            tickets = post(messages)
        except Exception as exc:  # noqa: BLE001 - the alert is still in the app
            log.warning("app push failed for %s messages: %s", len(messages), exc)
            stats["failed"] += len(messages)
            continue
        for row, ticket in zip(chunk, tickets):
            if (ticket or {}).get("status") == "ok":
                stats["sent"] += 1
                continue
            stats["failed"] += 1
            if ((ticket or {}).get("details") or {}).get("error") == "DeviceNotRegistered":
                conn.execute("UPDATE device_tokens SET failed_at = ? WHERE id = ? AND failed_at IS NULL",
                             (_iso(now), row["device_id"]))
                stats["retired"] += 1
        stats["failed"] += max(0, len(chunk) - len(tickets))
        conn.commit()
    return stats


def dispatch_soon(conn: sqlite3.Connection, enabled: bool | None = None) -> bool:
    """Called after a request that may have made an alert: send it now rather than at the next hourly run.

    One cheap read decides; when there is something, the sending happens on its own thread with its own database
    connection, so a slow push service never holds up a request or shares a transaction with one.
    """
    if not (LIVE if enabled is None else enabled):
        return False
    try:
        if not pending(conn, limit=1) or not is_daytime():
            return False
        from .db import path_of

        path = path_of(conn)
    except Exception:  # noqa: BLE001
        return False
    if not path:
        return False

    def run() -> None:
        from .db import connect

        own = None
        try:
            own = connect(path)
            dispatch(own)
        except Exception:  # noqa: BLE001
            log.exception("app push dispatch failed")
        finally:
            if own is not None:
                own.close()

    threading.Thread(target=run, name="app-push", daemon=True).start()
    return True
