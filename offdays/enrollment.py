"""The director says "these are all my teams", and the operator is emailed each morning to invoice.

A program is billed per rostered athlete per day of its season (billing.py). The operator should send the season
invoice once, for the whole program, not the day the first of six rosters lands. So the director confirms, on the
setup walkthrough or the Teams card, that every team the program is enrolling is in and has its roster; from then
on the operator's daily email lists the program until its season invoice exists. Players added after the invoice show
in the same email as a catch-up invoice to make.

Rules:

* **Director only**, and only when it is true enough to bill: both season dates set, at least one team, and every
  team has at least one player. A team with nobody on it is either a roster still to come or a team to delete;
  either way the program is not finished.
* **A new team undoes it.** The confirmation is the list of teams that existed when the director said so. A team
  made afterwards means the director was not finished, so the program drops off the operator's email until the
  director confirms again. Deleting a team does not undo it.
* **The email goes to the operator only**: master admins who gave an alert address on the admin page. Never a
  director, coach or parent.
* **At once, then each morning.** The moment a director confirms, the operator is emailed about that program, so
  the invoice can go out the same day. After that, a morning reminder (from 8 on the program clock, at most one a
  day) lists every program still waiting. A program confirmed today is left off today's reminder: the operator has
  just been told.
* Nothing here creates, sends or changes an invoice. It tells the operator; the operator invoices on the Money tab.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from html import escape
from typing import Any

from . import billing as billing_mod
from . import clock
from . import mailer
from .config import CONFIG

logger = logging.getLogger(__name__)

#: The operator's email goes out from this hour on the program clock.
SEND_FROM_HOUR = 8
ADMIN_PAGE = "/app/admin.html"


class EnrollmentError(Exception):
    """The director may not confirm yet; the message says why, in words for the director."""


# ------------------------------------------------------------------ the teams
def _teams(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT t.id, t.name, "
        "  (SELECT COUNT(*) FROM team_members tm JOIN users u ON u.id = tm.user_id "
        "   WHERE tm.team_id = t.id AND u.role = 'athlete' AND u.active = 1) AS players "
        "FROM teams t WHERE t.org_id = ? ORDER BY t.name, t.id", (org_id,)).fetchall()
    return [{"id": int(r["id"]), "name": r["name"], "players": int(r["players"] or 0)} for r in rows]


def _confirmed(conn: sqlite3.Connection, org_id: int) -> tuple[str, list[int]]:
    row = conn.execute("SELECT teams_confirmed_at, teams_confirmed_ids FROM organizations WHERE id = ?",
                       (org_id,)).fetchone()
    if row is None or not row["teams_confirmed_at"]:
        return "", []
    try:
        ids = [int(x) for x in json.loads(row["teams_confirmed_ids"] or "[]")]
    except (ValueError, TypeError):
        ids = []
    return row["teams_confirmed_at"], ids


def status(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    """What the director's "these are all my teams" card shows."""
    teams = _teams(conn, org_id)
    at, ids = _confirmed(conn, org_id)
    new_teams = [t for t in teams if t["id"] not in ids] if at else []
    confirmed = bool(at) and not new_teams
    starts, ends = billing_mod.season_window(conn, org_id)
    season = bool(billing_mod.season_days(starts, ends))
    empty = [t for t in teams if not t["players"]]
    blockers = []
    if not season:
        blockers.append("Set the season's start and end dates.")
    if not teams:
        blockers.append("Add your teams.")
    elif empty:
        names = ", ".join(t["name"] for t in empty)
        blockers.append(f"Add the roster for {names}, or delete {'that team' if len(empty) == 1 else 'those teams'}.")
    return {
        "teams": teams,
        "players": sum(t["players"] for t in teams),
        "season_set": season,
        "confirmed": confirmed,
        "confirmed_at": at if confirmed else "",
        # Confirmed once, then a team was added: say so, rather than silently showing "not confirmed".
        "added_since": [t["name"] for t in new_teams],
        "can_confirm": not blockers,
        "blockers": blockers,
    }


def confirm(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    st = status(conn, org_id)
    if st["blockers"]:
        raise EnrollmentError(" ".join(st["blockers"]))
    conn.execute("UPDATE organizations SET teams_confirmed_at = ?, teams_confirmed_ids = ? WHERE id = ?",
                 (datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  json.dumps([t["id"] for t in st["teams"]]), org_id))
    conn.commit()
    return status(conn, org_id)


def reopen(conn: sqlite3.Connection, org_id: int) -> dict[str, Any]:
    """The director has more teams to add after all."""
    conn.execute("UPDATE organizations SET teams_confirmed_at = '', teams_confirmed_ids = '' WHERE id = ?",
                 (org_id,))
    conn.commit()
    return status(conn, org_id)


# ------------------------------------------------------- what to invoice today
def due(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Programs whose director has confirmed every team, with what the operator should invoice.

    `season`: no season invoice yet, so make one. `send`: made as a draft and never sent. `catch_up`: the season invoice exists and players have been added
    since, so make a catch-up invoice. A program with neither is not listed.
    """
    from . import admin as admin_mod   # here, not at the top: admin imports crm, which reads this module

    out = []
    for org in admin_mod._real_programs(conn):
        org_id = int(org["id"])
        if not status(conn, org_id)["confirmed"]:
            continue
        row = admin_mod._program_row(conn, org)
        if row["status"] == "ready":
            out.append({**_line(conn, org_id, row), "what": "season"})
        elif row["status"] == "draft":
            # Made on the Money tab and never sent: the club has not been asked for anything yet.
            out.append({**_line(conn, org_id, row), "what": "send"})
        elif row["status"] not in ("needs_roster", "needs_season", "void") and row["catch_up_athletes"]:
            out.append({**_line(conn, org_id, row), "what": "catch_up"})
    return out


def _line(conn: sqlite3.Connection, org_id: int, row: dict[str, Any]) -> dict[str, Any]:
    st = status(conn, org_id)
    return {"org_id": org_id, "name": row["name"], "director": row["director"],
            "director_email": row["director_email"], "teams": len(st["teams"]), "athletes": row["athletes"],
            "season_starts_on": row["season_starts_on"], "season_ends_on": row["season_ends_on"],
            "amount_cents": row["amount_cents"], "catch_up_athletes": row["catch_up_athletes"],
            "confirmed_at": st["confirmed_at"]}


# ------------------------------------------------------------ who is emailed
def recipients(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [{"id": int(r["id"]), "name": r["name"], "email": r["alert_email"]} for r in conn.execute(
        "SELECT id, name, alert_email FROM master_admins WHERE revoked_at IS NULL AND alert_email <> '' ORDER BY id")]


def alert_email(conn: sqlite3.Connection, admin_id: int) -> str:
    row = conn.execute("SELECT alert_email FROM master_admins WHERE id = ?", (admin_id,)).fetchone()
    return (row["alert_email"] or "") if row else ""


def set_alert_email(conn: sqlite3.Connection, admin_id: int, email: str) -> str:
    email = (email or "").strip()
    if email and not mailer.looks_like_email(email):
        raise EnrollmentError("That does not look like an email address.")
    conn.execute("UPDATE master_admins SET alert_email = ? WHERE id = ?", (email, admin_id))
    conn.commit()
    return email


# ------------------------------------------------------------------ the email
def _money(cents: int) -> str:
    return f"${int(cents or 0) / 100:,.2f}"


def compose(lines: list[dict[str, Any]], *, now: bool = False,
            invoice: dict[str, Any] | None = None) -> tuple[str, str, str]:
    base = (CONFIG.app_base_url or "https://app.0ffdays.com").rstrip("/")
    link = base + ADMIN_PAGE
    n = len(lines)
    subject = (f"0FFDAYS: {lines[0]['name']} confirmed every team, ready to invoice" if now
               else f"0FFDAYS: {n} program{'s' if n != 1 else ''} ready to invoice")
    if invoice and invoice.get("issued"):
        subject = f"0FFDAYS: {lines[0]['name']} confirmed every team, invoice {invoice['number']} sent"
        footer = (f"Invoice {invoice['number']} for {_money(invoice['amount_cents'])}, due {invoice['due_on']}, was "
                  f"emailed to {invoice['to']} with your wire instructions, and you were copied. It is saved under the "
                  "program in Customers. Mark it paid on the Money tab when the wire arrives.")
    elif invoice is not None:
        footer = (f"No invoice was sent: {invoice.get('why', 'unknown reason')}. Make it on the Money tab. Each "
                  "morning you get a reminder while a program is still waiting.")
    else:
        footer = ("Each morning you get a reminder while a program is still waiting. Nothing has been invoiced or sent."
                  if now else
                  "You get this email each morning while a program is waiting. Nothing has been invoiced or sent.")
    text_rows, html_rows = [], []
    for p in lines:
        season = f"{p['season_starts_on']} to {p['season_ends_on']}"
        who = p["director"] + (f" ({p['director_email']})" if p["director_email"] else "")
        if p["what"] == "season":
            what = (f"Season invoice: {p['athletes']} athletes on {p['teams']} team{'s' if p['teams'] != 1 else ''}, "
                    f"{season}, {_money(p['amount_cents'])}")
        elif p["what"] == "send":
            what = "Season invoice made but not sent yet: send it"
        else:
            what = f"Catch-up invoice: {p['catch_up_athletes']} athletes added since the season invoice"
        text_rows.append(f"{p['name']}\n  Director: {who}\n  {what}")
        html_rows.append(
            f"<tr><td style=\"padding:10px 0;border-bottom:1px solid #e5e7eb\"><b>{escape(p['name'])}</b><br>"
            f"<span style=\"color:#555\">Director: {escape(who)}</span><br>{escape(what)}</td></tr>")
    text = ("The director of each program below has confirmed every team they are enrolling, with its roster.\n\n"
            + "\n\n".join(text_rows)
            + f"\n\nMake and send the invoices on the Money tab: {link}\n\n"
              + footer)
    html = (
        "<div style=\"font-family:Arial,sans-serif;font-size:15px;color:#111;max-width:560px\">"
        "<p>The director of each program below has confirmed every team they are enrolling, with its roster.</p>"
        f"<table style=\"width:100%;border-collapse:collapse\">{''.join(html_rows)}</table>"
        f"<p style=\"margin:20px 0\"><a href=\"{escape(link)}\" style=\"background:#008BFD;color:#fff;"
        "padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:bold\">Open the Money tab</a></p>"
        f"<p style=\"color:#555;font-size:13px\">Or open <a href=\"{escape(link)}\">{escape(link)}</a>. "
        f"{escape(footer)}</p></div>")
    return subject, text, html


def line_for(conn: sqlite3.Connection, org_id: int) -> dict[str, Any] | None:
    """What the operator would be told about this program, read before anything is invoiced."""
    return next((d for d in due(conn) if d["org_id"] == org_id), None)


def confirmed_now(conn: sqlite3.Connection, org_id: int, *, line: dict[str, Any] | None = None,
                  invoice: dict[str, Any] | None = None) -> list[int]:
    """Email the operator straight away that this program's director confirmed every team, and what happened to the
    invoice. Returns the queued ids, for the caller to send now; the hourly job retries anything that does not go."""
    line = line or line_for(conn, org_id)
    if line is None:
        return []
    subject, text, html = compose([line], now=True, invoice=invoice)
    queued = []
    for r in recipients(conn):
        made = mailer.enqueue(conn, to_email=r["email"], subject=subject, html=html, text=text,
                              kind=mailer.Kind.TRANSACTIONAL,
                              dedupe_key=f"operator_confirmed:{org_id}:{line['confirmed_at']}:{r['id']}")
        if made is not None:
            queued.append(made)
    return queued


def _confirmed_today(line: dict[str, Any], local_day) -> bool:
    try:
        at = datetime.fromisoformat(line["confirmed_at"])
    except (TypeError, ValueError):
        return False
    return at.astimezone(clock.zone()).date() == local_day


def daily(conn: sqlite3.Connection, now: datetime | None = None, *, dry_run: bool = False) -> dict[str, int]:
    """Queue today's reminder to each operator, once a day, when something is waiting. The hourly job flushes it."""
    now = now or clock.now_utc()
    local = now.astimezone(clock.zone())
    if local.hour < SEND_FROM_HOUR:
        return {"queued": 0, "programs": 0}
    lines = [d for d in due(conn) if not (d["what"] == "season" and _confirmed_today(d, local.date()))]
    if not lines:
        return {"queued": 0, "programs": 0}
    subject, text, html = compose(lines)
    queued = 0
    for r in recipients(conn):
        if dry_run:
            queued += 1
            continue
        made = mailer.enqueue(conn, to_email=r["email"], subject=subject, html=html, text=text,
                              kind=mailer.Kind.TRANSACTIONAL,
                              dedupe_key=f"operator_invoice:{local.date().isoformat()}:{r['id']}")
        queued += made is not None
    return {"queued": queued, "programs": len(lines)}
