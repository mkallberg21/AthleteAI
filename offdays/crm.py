"""The operator's customer list: every program, everything it has set up, and what needs a call.

Built for one person, the operator, on the master admin page. Nothing here is typed in by hand to keep it current:
a program appears the moment a director presses "Start a program", and its coaches, teams, roster, parents and
training roll up under it as the director adds them. The operator adds only what the app cannot know: notes from a
call, and a date to follow up.

Rules:

* **Operator only.** Every route sits behind the master admin door (`admin.enter`). No director, coach, parent or
  athlete response carries a note, a follow-up or another program's numbers.
* **Reads, never writes, the program.** Opening the customer list changes nothing in any program.
* **Parents' contact details carry their marketing answer** (yes / no / not asked) wherever they leave the page,
  because a list of parents is not permission to contact them about anything but their child's training.
* **Every CSV cell goes through `csv_safe.cell`.**
* **Test programs are not customers.** The UI health check's throwaway programs are left out, as on the money page.
"""
from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import clock
from . import csv_safe
from . import wire_invoice as wire_invoice_mod
from . import enrollment as enrollment_mod
from . import funnel as funnel_mod
from . import sports as sports_mod

#: Programs whose name starts with one of these are test programs, not customers.
from .internal_programs import PREFIXES as NOT_CUSTOMERS  # noqa: E402

#: How long a step may sit before the program is flagged for a call.
STUCK_DAYS = {"no_team": 3, "no_roster": 7, "no_parents": 7, "no_training": 7}
#: Training this week below this share of last week, with at least `DROP_FLOOR` sessions last week, is a drop.
DROP_SHARE = 0.5
DROP_FLOOR = 5
#: A season ending within this many days is a renewal conversation.
RENEWAL_DAYS = 30
#: Trained within this many days counts as "training now".
ACTIVE_DAYS = 14

STAGES = (
    ("signed_up", "Signed up"),
    ("setting_up", "Setting up"),
    ("roster_in", "Roster in"),
    ("families_joining", "Families joining"),
    ("training", "Training"),
    ("gone_quiet", "Gone quiet"),
)
STAGE_LABEL = dict(STAGES)


# ------------------------------------------------------------------ helpers
def _now() -> datetime:
    return clock.now_utc()


def _day(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _days_since(value: str | None, today: date) -> int | None:
    d = _day(value)
    return None if d is None else (today - d).days


def _since(days: int) -> str:
    return (_now() - timedelta(days=days)).isoformat()


def sport_label(key: str | None) -> str:
    s = sports_mod.BY_KEY.get(key or "")
    return s.label if s else (key or "Unknown").replace("_", " ").title()


def _customers(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT id, name, sport, kind, created_at, terms_accepted_at, season_starts_on, season_ends_on "
        "FROM organizations ORDER BY id").fetchall()
    return [r for r in rows if not any((r["name"] or "").startswith(p) for p in NOT_CUSTOMERS)]


def _staff(conn: sqlite3.Connection, org_id: int, role: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT u.id, u.display_name, u.email, u.phone, u.last_seen_at, m.created_at, "
        "  (SELECT GROUP_CONCAT(t.name, '; ') FROM team_staff ts JOIN teams t ON t.id = ts.team_id "
        "   WHERE ts.user_id = u.id AND t.org_id = m.org_id) AS teams "
        "FROM memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.org_id = ? AND m.role = ? AND m.active = 1 AND u.active = 1 ORDER BY m.created_at, u.id",
        (org_id, role)).fetchall()
    return [{"id": int(r["id"]), "name": r["display_name"] or "", "email": r["email"] or "",
             "phone": r["phone"] or "", "last_seen_at": r["last_seen_at"] or "", "added_at": r["created_at"] or "",
             "teams": r["teams"] or ""} for r in rows]


def _counts(conn: sqlite3.Connection, org_id: int) -> dict[str, int]:
    week, fortnight = _since(7), _since(14)
    q = conn.execute(
        "SELECT "
        "  (SELECT COUNT(*) FROM teams WHERE org_id = :o) AS teams, "
        "  (SELECT COUNT(*) FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.org_id = :o "
        "     AND m.role = 'coach' AND m.active = 1 AND u.active = 1) AS coaches, "
        "  (SELECT COUNT(*) FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.org_id = :o "
        "     AND m.role = 'athlete' AND m.active = 1 AND u.active = 1) AS athletes, "
        "  (SELECT COUNT(*) FROM guardian_contacts c JOIN users a ON a.id = c.athlete_id "
        "     WHERE c.org_id = :o AND a.active = 1) AS parents, "
        "  (SELECT COUNT(DISTINCT g.guardian_id) FROM guardians g JOIN users a ON a.id = g.athlete_id "
        "     WHERE a.org_id = :o AND a.active = 1) AS parent_accounts, "
        "  (SELECT COUNT(DISTINCT s.athlete_id) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted' AND s.started_at >= :w) AS active_7d, "
        "  (SELECT COUNT(*) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted' AND s.started_at >= :w) AS sessions_7d, "
        "  (SELECT COUNT(*) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted' AND s.started_at >= :f AND s.started_at < :w) "
        "     AS sessions_prev_7d, "
        "  (SELECT COUNT(*) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted') AS sessions_all",
        {"o": org_id, "w": week, "f": fortnight}).fetchone()
    return {k: int(q[k] or 0) for k in q.keys()}


def _moments(conn: sqlite3.Connection, org_id: int) -> dict[str, str]:
    """When each setup step first happened, for the stage and the stuck flags."""
    r = conn.execute(
        "SELECT "
        "  (SELECT MIN(created_at) FROM teams WHERE org_id = :o) AS first_team, "
        "  (SELECT MIN(created_at) FROM roster_imports WHERE org_id = :o AND deleted_at IS NULL) AS first_roster, "
        "  (SELECT MIN(m.created_at) FROM memberships m WHERE m.org_id = :o AND m.role = 'athlete') "
        "     AS first_athlete, "
        "  (SELECT MIN(g.linked_at) FROM guardians g JOIN users a ON a.id = g.athlete_id WHERE a.org_id = :o) "
        "     AS first_parent, "
        "  (SELECT MIN(s.started_at) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted') AS first_session, "
        "  (SELECT MAX(s.started_at) FROM sessions s JOIN users a ON a.id = s.athlete_id "
        "     WHERE a.org_id = :o AND s.status = 'counted') AS last_session, "
        "  (SELECT MAX(u.last_seen_at) FROM memberships m JOIN users u ON u.id = m.user_id "
        "     WHERE m.org_id = :o AND m.role IN ('director', 'coach')) AS staff_seen",
        {"o": org_id}).fetchone()
    return {k: (r[k] or "") for k in r.keys()}


def stage_of(counts: dict[str, int], moments: dict[str, str], today: date) -> str:
    if counts["sessions_all"]:
        quiet = _days_since(moments["last_session"], today)
        return "training" if quiet is not None and quiet <= ACTIVE_DAYS else "gone_quiet"
    if counts["parent_accounts"]:
        return "families_joining"
    if counts["athletes"]:
        return "roster_in"
    if counts["teams"]:
        return "setting_up"
    return "signed_up"


def flags_of(org: sqlite3.Row, counts: dict[str, int], moments: dict[str, str], today: date,
             billing: dict[str, Any] | None, follow_up: dict[str, Any] | None,
             enrolled: bool = False) -> list[dict[str, str]]:
    """What the operator might call about, most pressing first. Each flag is a short sentence."""
    out: list[dict[str, str]] = []

    def add(key: str, text: str) -> None:
        out.append({"key": key, "text": text})

    if enrolled and billing and billing.get("status") == "ready":
        add("invoice", "Director confirmed every team: ready for the season invoice")
    elif enrolled and billing and billing.get("status") == "draft":
        add("invoice", "Director confirmed every team: the season invoice is made, send it")
    if follow_up and follow_up.get("on") and _day(follow_up["on"]) and _day(follow_up["on"]) <= today:
        add("follow_up", f"Follow up today: {follow_up.get('what') or 'you set a reminder'}")
    if billing and billing.get("status") == "overdue":
        add("overdue", "Invoice is overdue")
    age = _days_since(org["created_at"], today) or 0
    if not counts["teams"] and age >= STUCK_DAYS["no_team"]:
        add("no_team", f"Signed up {age} days ago and has no team yet")
    team_age = _days_since(moments["first_team"], today)
    if counts["teams"] and not counts["athletes"] and team_age is not None and team_age >= STUCK_DAYS["no_roster"]:
        add("no_roster", f"Teams made {team_age} days ago, no roster yet")
    roster_age = _days_since(moments["first_roster"] or moments["first_athlete"], today)
    if (counts["athletes"] and not counts["parent_accounts"] and roster_age is not None
            and roster_age >= STUCK_DAYS["no_parents"]):
        add("no_parents", f"Roster in for {roster_age} days and no parent has joined")
    parent_age = _days_since(moments["first_parent"], today)
    if (counts["parent_accounts"] and not counts["sessions_all"] and parent_age is not None
            and parent_age >= STUCK_DAYS["no_training"]):
        add("no_training", f"Parents joined {parent_age} days ago and nobody has trained")
    quiet = _days_since(moments["last_session"], today)
    if counts["sessions_all"] and quiet is not None and quiet > ACTIVE_DAYS:
        add("quiet", f"Nobody has trained in {quiet} days")
    if counts["sessions_prev_7d"] >= DROP_FLOOR and counts["sessions_7d"] < counts["sessions_prev_7d"] * DROP_SHARE:
        add("dropping", f"Training fell from {counts['sessions_prev_7d']} sessions last week "
                        f"to {counts['sessions_7d']} this week")
    if counts["athletes"] and not (org["season_starts_on"] and org["season_ends_on"]):
        add("no_season", "Has a roster but no season dates, so it cannot be invoiced")
    ends = _day(org["season_ends_on"])
    if ends is not None and 0 <= (ends - today).days <= RENEWAL_DAYS:
        add("renewal", f"Season ends in {(ends - today).days} days: talk about next season")
    return out


def _follow_ups(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    return {int(r["org_id"]): {"on": r["follow_up_on"] or "", "what": r["follow_up_what"] or ""}
            for r in conn.execute("SELECT org_id, follow_up_on, follow_up_what FROM crm_accounts")}


# ----------------------------------------------------------------- the list
def summary(conn: sqlite3.Connection, org: sqlite3.Row, today: date, billing: dict[str, Any] | None = None,
            follow_up: dict[str, Any] | None = None) -> dict[str, Any]:
    org_id = int(org["id"])
    counts = _counts(conn, org_id)
    moments = _moments(conn, org_id)
    directors = _staff(conn, org_id, "director")
    fam = funnel_mod.funnel(conn, org_id) if counts["athletes"] else {"counts": {}, "total": 0}
    stage = stage_of(counts, moments, today)
    enrolled = enrollment_mod.status(conn, org_id)["confirmed"]
    last = max([v for v in (moments["last_session"], moments["staff_seen"], org["created_at"] or "") if v] or [""])
    return {
        "org_id": org_id, "name": org["name"], "sport": org["sport"] or "", "sport_label": sport_label(org["sport"]),
        "kind": org["kind"] or "program", "created_at": org["created_at"] or "",
        "director": directors[0] if directors else None,
        "counts": counts,
        "families_training": int(fam["counts"].get("training", 0)), "families_total": int(fam["total"]),
        "stage": stage, "stage_label": STAGE_LABEL[stage],
        "last_activity": last,
        "season_starts_on": org["season_starts_on"] or "", "season_ends_on": org["season_ends_on"] or "",
        "billing": billing or None,
        "follow_up": follow_up or {"on": "", "what": ""},
        "teams_confirmed": enrolled,
        "flags": flags_of(org, counts, moments, today, billing, follow_up, enrolled),
    }


def overview(conn: sqlite3.Connection, billing: dict[int, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Every customer program with its numbers, stage and flags, and the breakdown by sport."""
    today = clock.today()
    billing = billing or {}
    follow = _follow_ups(conn)
    rows = [summary(conn, o, today, billing.get(int(o["id"])), follow.get(int(o["id"]))) for o in _customers(conn)]
    rows.sort(key=lambda p: p["last_activity"], reverse=True)
    rows.sort(key=lambda p: not p["flags"])          # stable: flagged first, each group newest activity first
    return {"programs": rows, "sports": by_sport(rows), "stages": [{"key": k, "label": v} for k, v in STAGES],
            "totals": _totals(rows), "today": today.isoformat()}


def _totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    def s(k: str) -> int:
        return sum(p["counts"][k] for p in rows)
    week = (clock.today() - timedelta(days=7)).isoformat()
    return {"programs": len(rows), "new_7d": sum(1 for p in rows if (p["created_at"] or "")[:10] >= week),
            "teams": s("teams"), "coaches": s("coaches"), "athletes": s("athletes"), "parents": s("parents"),
            "parent_accounts": s("parent_accounts"), "active_7d": s("active_7d"),
            "needs_me": sum(1 for p in rows if p["flags"])}


def by_sport(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in rows:
        b = out.setdefault(p["sport"], {"sport": p["sport"], "label": p["sport_label"], "programs": 0, "teams": 0,
                                         "coaches": 0, "athletes": 0, "parents": 0, "parent_accounts": 0,
                                         "active_7d": 0, "training_programs": 0,
                                         "invoiced_cents": 0, "paid_cents": 0})
        b["programs"] += 1
        for k in ("teams", "coaches", "athletes", "parents", "parent_accounts", "active_7d"):
            b[k] += p["counts"][k]
        b["training_programs"] += p["stage"] == "training"
        if p["billing"]:
            b["invoiced_cents"] += int(p["billing"].get("invoiced_cents") or 0)
            b["paid_cents"] += int(p["billing"].get("paid_cents") or 0)
    return sorted(out.values(), key=lambda b: (-b["programs"], b["label"]))


# --------------------------------------------------------------- one program
def detail(conn: sqlite3.Connection, org_id: int, billing: dict[str, Any] | None = None) -> dict[str, Any] | None:
    org = next((o for o in _customers(conn) if int(o["id"]) == org_id), None)
    if org is None:
        return None
    today = clock.today()
    follow = _follow_ups(conn).get(org_id)
    head = summary(conn, org, today, billing, follow)
    fortnight = _since(ACTIVE_DAYS)
    teams = []
    for t in conn.execute("SELECT id, name, age_group, created_at FROM teams WHERE org_id = ? ORDER BY name, id",
                          (org_id,)).fetchall():
        players = conn.execute(
            "SELECT u.id, u.display_name, tm.jersey, tm.position, "
            "  EXISTS (SELECT 1 FROM sessions s WHERE s.athlete_id = u.id AND s.status = 'counted' "
            "          AND s.started_at >= ?) AS trained, "
            "  EXISTS (SELECT 1 FROM guardians g WHERE g.athlete_id = u.id) AS parent_joined "
            "FROM team_members tm JOIN users u ON u.id = tm.user_id "
            "WHERE tm.team_id = ? AND u.active = 1 ORDER BY u.display_name",
            (fortnight, t["id"])).fetchall()
        coaches = [r[0] for r in conn.execute(
            "SELECT u.display_name FROM team_staff ts JOIN users u ON u.id = ts.user_id "
            "WHERE ts.team_id = ? AND u.active = 1 ORDER BY u.display_name", (t["id"],))]
        teams.append({"id": int(t["id"]), "name": t["name"], "age_group": t["age_group"] or "",
                      "created_at": t["created_at"] or "", "coaches": coaches,
                      "players": [{"name": p["display_name"], "jersey": p["jersey"] or "",
                                   "position": p["position"] or "", "trained": bool(p["trained"]),
                                   "parent_joined": bool(p["parent_joined"])} for p in players]})
    return {**head,
            "directors": _staff(conn, org_id, "director"), "coaches": _staff(conn, org_id, "coach"),
            "teams": teams, "parents": _parents(conn, org_id),
            "invoices": wire_invoice_mod.for_program(conn, org_id),
            "timeline": timeline(conn, org_id), "notes": notes(conn, org_id)}


def _parents(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    from . import contacts as contacts_mod
    return [{"name": r["name"] or "", "email": r["email"] or "", "phone": r["phone"] or "",
             "relationship": r["relationship"] or "", "player": r["athlete_name"] or "", "teams": r["teams"],
             "has_account": r["has_account"], "marketing": r["marketing"]}
            for r in contacts_mod.for_org(conn, org_id)]


def timeline(conn: sqlite3.Connection, org_id: int, limit: int = 80) -> list[dict[str, str]]:
    """What happened in the program, newest first, built from what the app already records."""
    ev: list[tuple[str, str]] = []
    org = conn.execute("SELECT created_at, terms_accepted_at FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if org and org["created_at"]:
        ev.append((org["created_at"], "Program started"))
    for r in conn.execute("SELECT name, created_at FROM teams WHERE org_id = ?", (org_id,)):
        ev.append((r["created_at"] or "", f"Team added: {r['name']}"))
    for r in conn.execute(
            "SELECT u.display_name, m.role, m.created_at FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.org_id = ? AND m.role IN ('coach', 'director')", (org_id,)):
        ev.append((r["created_at"] or "", f"{'Coach' if r['role'] == 'coach' else 'Director'} added: "
                                          f"{r['display_name']}"))
    for r in conn.execute("SELECT filename, created_at, created_ids, deleted_at FROM roster_imports "
                          "WHERE org_id = ?", (org_id,)):
        n = len([x for x in (r["created_ids"] or "").strip("[]").split(",") if x.strip()])
        ev.append((r["created_at"] or "", f"Roster uploaded: {r['filename'] or 'typed in'} ({n} new players)"))
        if r["deleted_at"]:
            ev.append((r["deleted_at"], f"Roster removed: {r['filename'] or 'typed in'}"))
    m = _moments(conn, org_id)
    if m["first_parent"]:
        ev.append((m["first_parent"], "First parent joined"))
    if m["first_session"]:
        ev.append((m["first_session"], "First training session"))
    for r in conn.execute("SELECT kind, amount_cents, created_at, sent_at, paid_at, status FROM org_invoices "
                          "WHERE org_id = ?", (org_id,)):
        amount = f"${int(r['amount_cents'] or 0) / 100:,.2f}"
        ev.append((r["created_at"] or "", f"Invoice made ({r['kind']}, {amount})"))
        if r["sent_at"]:
            ev.append((r["sent_at"], f"Invoice sent ({amount})"))
        if r["paid_at"]:
            ev.append((r["paid_at"], f"Invoice paid ({amount})"))
    for r in conn.execute("SELECT author, body, created_at FROM crm_notes WHERE org_id = ?", (org_id,)):
        ev.append((r["created_at"] or "", f"Note from {r['author']}: {r['body'][:80]}"))
    ev = [e for e in ev if e[0]]
    ev.sort(key=lambda e: e[0], reverse=True)
    return [{"at": at, "what": what} for at, what in ev[:limit]]


# ------------------------------------------------------- notes and follow-up
def notes(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    return [{"id": int(r["id"]), "author": r["author"], "body": r["body"], "at": r["created_at"]}
            for r in conn.execute("SELECT id, author, body, created_at FROM crm_notes WHERE org_id = ? "
                                  "ORDER BY id DESC", (org_id,))]


def _exists(conn: sqlite3.Connection, org_id: int) -> bool:
    return any(int(o["id"]) == org_id for o in _customers(conn))


def add_note(conn: sqlite3.Connection, org_id: int, author: str, body: str) -> dict[str, Any] | None:
    if not _exists(conn, org_id):
        return None
    cur = conn.execute("INSERT INTO crm_notes(org_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                       (org_id, author, body.strip(), datetime.now(timezone.utc).isoformat()))
    conn.commit()
    return {"id": int(cur.lastrowid)}


def delete_note(conn: sqlite3.Connection, org_id: int, note_id: int) -> bool:
    cur = conn.execute("DELETE FROM crm_notes WHERE id = ? AND org_id = ?", (note_id, org_id))
    conn.commit()
    return cur.rowcount > 0


def set_follow_up(conn: sqlite3.Connection, org_id: int, on: str, what: str) -> bool:
    """Set or clear (blank date) the day to follow up with a program."""
    if not _exists(conn, org_id):
        return False
    conn.execute(
        "INSERT INTO crm_accounts(org_id, follow_up_on, follow_up_what, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(org_id) DO UPDATE SET follow_up_on = excluded.follow_up_on, "
        "follow_up_what = excluded.follow_up_what, updated_at = excluded.updated_at",
        (org_id, on or "", (what or "").strip() if on else "", datetime.now(timezone.utc).isoformat()))
    conn.commit()
    return True


# ------------------------------------------------------------------- export
CSV_COLUMNS = ("program", "sport", "role", "name", "email", "phone", "teams", "player", "has_account",
               "marketing", "added_on", "last_seen")


def contacts_csv(conn: sqlite3.Connection, sport: str = "", role: str = "") -> str:
    """Directors, coaches and parents of every program, one row each. Parents carry their marketing answer;
    staff read "n/a" there because they are the club's people, not a list to market to either."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)

    def tri(v: bool | None) -> str:
        return "not asked" if v is None else ("yes" if v else "no")

    for o in _customers(conn):
        if sport and (o["sport"] or "") != sport:
            continue
        org_id = int(o["id"])
        label = sport_label(o["sport"])
        for r_role in ("director", "coach"):
            if role and role != r_role:
                continue
            for s in _staff(conn, org_id, r_role):
                w.writerow([csv_safe.cell(v) for v in (o["name"], label, r_role, s["name"], s["email"], s["phone"],
                                                       s["teams"], "", "yes", "n/a", s["added_at"][:10],
                                                       s["last_seen_at"][:10])])
        if role and role != "parent":
            continue
        for p in _parents(conn, org_id):
            w.writerow([csv_safe.cell(v) for v in (o["name"], label, "parent", p["name"], p["email"], p["phone"],
                                                   p["teams"], p["player"], "yes" if p["has_account"] else "no",
                                                   tri(p["marketing"]), "", "")])
    return buf.getvalue()
