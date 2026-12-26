"""Master admins: the people who run 0FFDAYS, who can look at every program on the platform.

A coach sees a team. A director (and a program's admins) sees one program. A master admin is not in any program: they
are 0FFDAYS itself, and from the master admin page they see every program and can open any one of them and see what
its director sees. That reaches every child in every club, so the rules are tight:

* **Each master admin has their own key.** It is made on the server by `scripts/master_admin.py`, shown once, and
  only its hash is kept. There is no sign-up page and no email reset: a lost key is revoked and a new one made.
* **Looking, not changing.** Opening a program gives a short-lived pass that only reads. Anything that would change
  the program (a send, an edit, a delete) is refused while looking. Changes stay with the program's own people.
* **Every opening is written down** with who, which program and when, and the master admin page shows the list.
* **It is obvious.** The dashboard carries a banner for as long as the pass is in use, and the pass lives in that one
  browser tab only.
* A revoked key stops working at once, and so does every pass it made.

The operator key from the environment (OFFDAYS_ADMIN_KEY_SHA256) still opens the same page, as "Operator".
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

KEY_PREFIX = "0ff_"
PASS_PREFIX = "mview_"
PASS_HOURS = 4
LOG_SHOWN = 100
OPERATOR = "Operator"

#: Requests that only read, although they are POSTs (the dashboard asks for them by itself as it loads). Each one
#: here has been read to make sure it writes and sends nothing. Everything else that is not a GET is refused.
READS_BY_POST = frozenset({"/api/coach/families/invite-preview"})

LOOK_ONLY = ("You are looking at this program as a 0FFDAYS master admin, so nothing can be changed from here. "
             "Changes are made by the program's own director or admins.")


class MasterError(ValueError):
    """Something a master admin asked for that cannot be done. The message is safe to show."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _digest(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ who is a master admin
def add(conn: sqlite3.Connection, name: str) -> dict[str, Any]:
    """Make a master admin. The key is returned once and never again."""
    name = " ".join((name or "").split())[:120]
    if len(name) < 2:
        raise MasterError("Give the person's name.")
    key = KEY_PREFIX + secrets.token_urlsafe(30)
    cur = conn.execute("INSERT INTO master_admins(name, key_hash, created_at) VALUES (?,?,?)",
                       (name, _digest(key), _iso(_now())))
    conn.commit()
    return {"id": int(cur.lastrowid), "name": name, "key": key}


def revoke(conn: sqlite3.Connection, admin_id: int) -> bool:
    cur = conn.execute("UPDATE master_admins SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                       (_iso(_now()), admin_id))
    conn.execute("DELETE FROM master_passes WHERE admin_id = ?", (admin_id,))
    for table in ("master_sessions", "master_codes", "master_devices"):
        conn.execute(f"DELETE FROM {table} WHERE admin_id = ?", (admin_id,))
    conn.commit()
    return cur.rowcount > 0


def everyone(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT id, name, created_at, revoked_at, last_used_at FROM master_admins ORDER BY id")]


def any_active(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM master_admins WHERE revoked_at IS NULL LIMIT 1").fetchone() is not None


def who(conn: sqlite3.Connection, key: str | None) -> dict[str, Any] | None:
    """The master admin this key belongs to, or None."""
    key = (key or "").strip()
    if not key.startswith(KEY_PREFIX) or len(key) < 30:
        return None
    row = conn.execute("SELECT id, name FROM master_admins WHERE key_hash = ? AND revoked_at IS NULL",
                       (_digest(key),)).fetchone()
    if row is None:
        # A session from signing in with an email and password (offdays/master_login.py).
        from . import master_login
        found = master_login.session_admin(conn, key)
        if found is None:
            return None
        row = found
    conn.execute("UPDATE master_admins SET last_used_at = ? WHERE id = ?", (_iso(_now()), row["id"]))
    conn.commit()
    return {"id": int(row["id"]), "name": row["name"]}


# ------------------------------------------------------------------ opening a program
def open_program(conn: sqlite3.Connection, admin: dict[str, Any], org_id: int) -> dict[str, Any]:
    """A pass to look at one program as its director sees it. Written to the log before it is handed over."""
    from . import admins

    org = conn.execute("SELECT id, name FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if org is None:
        raise MasterError("No such program.")
    if admins.owner_id(conn, org_id) is None:
        raise MasterError("That program has no director yet, so there is no dashboard to open.")
    now = _now()
    conn.execute("DELETE FROM master_passes WHERE expires_at < ?", (_iso(now),))
    token = PASS_PREFIX + secrets.token_urlsafe(32)
    expires = now + timedelta(hours=PASS_HOURS)
    conn.execute(
        "INSERT INTO master_passes(token_hash, admin_id, admin_name, org_id, created_at, expires_at) VALUES (?,?,?,?,?,?)",
        (_digest(token), admin.get("id"), admin["name"], org_id, _iso(now), _iso(expires)))
    conn.execute(
        "INSERT INTO master_log(admin_id, admin_name, org_id, org_name, action, at) VALUES (?,?,?,?,?,?)",
        (admin.get("id"), admin["name"], org_id, org["name"], "opened", _iso(now)))
    conn.commit()
    return {"token": token, "program": org["name"], "org_id": int(org_id), "expires_at": _iso(expires),
            "hours": PASS_HOURS}


def passholder(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    """The live pass behind this token, or None. A pass whose master admin was revoked is dead."""
    token = (token or "").strip()
    if not token.startswith(PASS_PREFIX):
        return None
    return conn.execute(
        "SELECT p.id, p.admin_id, p.admin_name, p.org_id, p.expires_at FROM master_passes p "
        "LEFT JOIN master_admins a ON a.id = p.admin_id "
        "WHERE p.token_hash = ? AND p.expires_at > ? AND (p.admin_id IS NULL OR a.revoked_at IS NULL)",
        (_digest(token), _iso(_now()))).fetchone()


def principal(store, row: sqlite3.Row):
    """What the pass lets its holder see: the program, through its owner's eyes. Reading only (the caller enforces)."""
    from . import admins
    from .store import Membership, Principal

    conn = store.conn
    owner = admins.owner_id(conn, int(row["org_id"]))
    org = conn.execute("SELECT name FROM organizations WHERE id = ?", (row["org_id"],)).fetchone()
    if owner is None or org is None:
        return None
    name = conn.execute("SELECT display_name FROM users WHERE id = ?", (owner,)).fetchone()["display_name"]
    return Principal(id=int(owner), org_id=int(row["org_id"]), role="director", display_name=name,
                     dominant_hand=None, memberships=[Membership(int(row["org_id"]), org["name"], "director")],
                     team_ids=None, master_admin=row["admin_name"])


def only_reads(method: str, path: str) -> bool:
    return method in ("GET", "HEAD", "OPTIONS") or (method == "POST" and path in READS_BY_POST)


def refused(conn: sqlite3.Connection, row: sqlite3.Row, method: str, path: str) -> None:
    """Note an attempt to change something while looking. It was refused; the note is so nobody has to wonder."""
    org = conn.execute("SELECT name FROM organizations WHERE id = ?", (row["org_id"],)).fetchone()
    conn.execute(
        "INSERT INTO master_log(admin_id, admin_name, org_id, org_name, action, detail, at) VALUES (?,?,?,?,?,?,?)",
        (row["admin_id"], row["admin_name"], row["org_id"], org["name"] if org else "", "refused",
         f"{method} {path}"[:200], _iso(_now())))
    conn.commit()


def close(conn: sqlite3.Connection, token: str | None) -> None:
    conn.execute("DELETE FROM master_passes WHERE token_hash = ?", (_digest((token or "").strip()),))
    conn.commit()


def log(conn: sqlite3.Connection, limit: int = LOG_SHOWN) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(
        "SELECT admin_name, org_id, org_name, action, detail, at FROM master_log ORDER BY id DESC LIMIT ?", (limit,))]
