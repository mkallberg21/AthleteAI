"""The end of the pilot: every program, director, coach, player and parent removed, the platform left as it is.

Run once, on January 1 2027 at 00:30 Central (scripts/wipe_pilot.py, scheduled in infra/crontab.offdays), so 0FFDAYS
goes to market with an empty customer list. What stays is what holds nobody's data and keeps the app running:

* the master admins, their alert email, their email sign ins, and the wire instructions printed on invoices;
* the platform's own content: the YouTube suggestions the video scout found, and the TV schedule;
* the do-not-email list (bounces and unsubscribes). An address that asked not to be written to stays asked;
* system rows in `meta` (schema version, scout state). The per-program `iq_shelf:<org>` keys go.

Everything else is emptied, table by table. Every table in the schema must be named in KEEP or WIPE: a table added
after this was written stops the wipe, rather than being emptied, or kept, by a guess.

Row ids start again from 1 (the tables do not use AUTOINCREMENT). That is safe because every sign in token, invite
and login link is deleted with them: nothing left on a pilot phone or in an old email can open anything, and the app
never grants access by an id alone. Afterwards the file is vacuumed, so the deleted rows do not linger in free pages.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KEEP = frozenset({
    "meta", "master_admins", "wire_settings", "video_suggestions", "tv_games", "ocsp_staples", "stripe_events",
    "email_suppressions", "prospects", "master_logins", "master_sessions", "master_codes", "master_devices",
})
WIPE = frozenset({
    "access_log", "access_requests", "adaptive_profiles", "assignment_athletes", "assignments", "athlete_drills",
    "athlete_links", "athlete_sports", "auth_attempts", "badges", "billing_events", "challenge_wins", "clip_watches",
    "clips", "coach_drill_locks", "consents", "credentials", "crm_accounts", "crm_notes", "custom_drills",
    "device_tokens", "discomfort_reports", "email_outbox", "email_preferences", "email_tokens", "erasure_log",
    "game_pick_teams", "game_picks", "guardian_contacts", "guardian_invites", "guardians", "household_subscriptions",
    "invoice_documents", "invoiced_athletes", "login_challenges", "login_links", "master_log", "master_passes",
    "memberships", "notifications", "org_drill_prefs", "org_invoices", "organizations", "parent_links",
    "planned_absences", "program_signups", "push_subscriptions", "recognition_templates", "recovery_days",
    "rep_events", "return_plan_events", "return_plans", "roster_imports", "roster_links", "sender_emails", "sessions",
    "shot_speeds", "sponsorship_credits", "staff_sessions", "stripe_customers", "subscriptions", "team_drills",
    "team_goals", "team_members", "team_staff", "teams", "training_log", "trusted_devices", "users",
    "video_suggestion_decisions", "webhook_events", "wellness_checkins", "xp_ledger",
})
DONE_KEY = "pilot_wipe_done"
META_PER_PROGRAM = ("iq_shelf:%",)


class WipeError(Exception):
    """The wipe refused to start, or its checks failed and it was rolled back."""


def tables(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def unclassified(conn: sqlite3.Connection) -> list[str]:
    return [t for t in tables(conn) if t not in KEEP and t not in WIPE]


def _count(conn: sqlite3.Connection, t: str) -> int:
    return int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])


def done_at(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (DONE_KEY,)).fetchone()
    return row[0] if row else ""


def preview(conn: sqlite3.Connection) -> dict[str, Any]:
    """What the wipe would remove and keep. Reads only."""
    present = set(tables(conn))
    people = dict(conn.execute("SELECT role, COUNT(*) FROM users GROUP BY role").fetchall())
    return {
        "programs": _count(conn, "organizations"),
        "people": {"directors": people.get("director", 0), "coaches": people.get("coach", 0),
                   "players": people.get("athlete", 0), "parents": people.get("guardian", 0)},
        "wipe": {t: _count(conn, t) for t in sorted(WIPE & present) if _count(conn, t)},
        "keep": {t: _count(conn, t) for t in sorted(KEEP & present)},
        "unclassified": unclassified(conn),
        "done_at": done_at(conn),
    }


def wipe(conn: sqlite3.Connection, uploads_dir: Path | None = None) -> dict[str, Any]:
    """Empty every WIPE table in one transaction, check the result, then vacuum. Raises WipeError and changes nothing
    if a check fails."""
    if done_at(conn):
        raise WipeError(f"already wiped at {done_at(conn)}")
    odd = unclassified(conn)
    if odd:
        raise WipeError(f"tables nobody decided about: {', '.join(odd)}. Add each to KEEP or WIPE.")
    before = preview(conn)
    admins = conn.execute("SELECT COUNT(*) FROM master_admins WHERE revoked_at IS NULL").fetchone()[0]
    present = set(tables(conn))
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")  # one transaction empties both sides; checked below before commit
    try:
        conn.execute("BEGIN IMMEDIATE")
        for t in sorted(WIPE & present):
            conn.execute(f'DELETE FROM "{t}"')
        for pattern in META_PER_PROGRAM:
            conn.execute("DELETE FROM meta WHERE key LIKE ?", (pattern,))
        left = {t: _count(conn, t) for t in WIPE & present if _count(conn, t)}
        broken = conn.execute("PRAGMA foreign_key_check").fetchall()
        kept = {t: _count(conn, t) for t in sorted(KEEP & present)}
        changed = {t for t in kept if t != "meta" and kept[t] != before["keep"][t]}
        if left or broken or changed:
            raise WipeError(f"checks failed, nothing changed: left={left} broken={[tuple(b) for b in broken][:5]} "
                            f"changed={sorted(changed)}")
        if conn.execute("SELECT COUNT(*) FROM master_admins WHERE revoked_at IS NULL").fetchone()[0] != admins:
            raise WipeError("the master admins changed, nothing changed")
        at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (DONE_KEY, at))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.execute("VACUUM")
    # In WAL mode the vacuumed pages sit in the -wal file until a checkpoint; fold them into the main file now.
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    removed_files = []
    if uploads_dir is not None and Path(uploads_dir).is_dir():
        for f in sorted(Path(uploads_dir).glob("org-*")):
            if f.is_file():
                f.unlink()
                removed_files.append(f.name)
    return {"at": at, "before": before, "after": preview(conn), "integrity": ok, "badge_files_removed": removed_files}


def summary_text(result: dict[str, Any], *, preview_only: bool) -> tuple[str, str]:
    b = result if preview_only else result["before"]
    p = b["people"]
    head = (f"{b['programs']} programs, {p['directors']} directors, {p['coaches']} coaches, {p['players']} players "
            f"and {p['parents']} parents")
    if preview_only:
        subject = "0FFDAYS: the pilot data is wiped January 1 at 12:30am Central"
        body = [f"On January 1 at 12:30am Central, 0FFDAYS removes {head}, with everything they made: workouts, "
                "messages, invites, emails, invoices and the customer list.",
                "Kept: your master admin sign in, your alert email, the wire instructions, the video suggestions and "
                "the do-not-email list.",
                "A backup is taken just before. To stop it, remove the wipe line from infra/crontab.offdays and deploy."]
        if b["unclassified"]:
            body.append(f"Warning: it will refuse to run until these tables are sorted: {', '.join(b['unclassified'])}.")
    else:
        a = result["after"]
        subject = "0FFDAYS: the pilot data is wiped"
        body = [f"Removed {head}, with everything they made.",
                f"Now: {a['programs']} programs and {sum(a['people'].values())} accounts. Database check: "
                f"{result['integrity']}. Badge images removed: {len(result['badge_files_removed'])}.",
                "Your master admin sign in, alert email and wire instructions are unchanged."]
    return subject, "\n\n".join(body)
