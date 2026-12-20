#!/usr/bin/env python3
"""The program the Google Play and Apple reviewers sign in to.

    podman exec offdays_app_1 python scripts/review_account.py           # make it, or check it is there
    podman exec offdays_app_1 python scripts/review_account.py --show    # ... and print the two sign-ins

Everything in it is made up: a program called "0FFDAYS App Review" (no logo), one team, four athletes with three
weeks of generated training, and one parent linked to the first athlete who has already said yes to training. The
reviewer gets two sign-ins, both email and password, typed on the first screen of the app:

* the parent, for the parent page, the permission switches and "Delete my account";
* an athlete, for the training screen.

Coaches and directors are not offered: they also get an emailed code on a new device, which a reviewer cannot read,
and they use the website, not the app.

One sign-in reaches everything: the universal account (the program's director) signs in with an email and a
password and gets a bar at the top of every page, "View as: Director, Coach, Parent, Athlete", that switches the view
in one tap (POST /api/review/view-as, refused for every other program). The parent's and the athlete's own sign-ins
are kept too, for a reviewer who wants to type them.

The email addresses are at example.com, which never receives mail. The passwords are chosen once and kept in
review_account.json beside the database (on the data volume, readable by the app only), so running this again,
for example right after the January 1 pilot wipe, rebuilds the same program with the same sign-ins and nothing
has to change in the store consoles. Run it as often as you like: if the program is there, it only checks the two
passwords still work.

The program is left out of the operator's customer and money pages, the website banner and every list that
compares athletes across programs (offdays/internal_programs.py). No email is sent: the program starts with email
held, like every new program, and the addresses cannot receive any.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from offdays import guardians as guardians_mod  # noqa: E402
from offdays import passwords as passwords_mod  # noqa: E402
from offdays.db import transaction  # noqa: E402
from offdays.drills import get_drill  # noqa: E402
from offdays.internal_programs import REVIEW_PROGRAM  # noqa: E402
from offdays.store import Store  # noqa: E402

PARENT_EMAIL = "review.parent@example.com"
ATHLETE_EMAIL = "review.athlete@example.com"
DIRECTOR_EMAIL = "review.director@example.com"
COACH_EMAIL = "review.coach@example.com"

#: name, dominant hand, sessions a week
ATHLETES = [
    ("Riley Carter", "right", 4),
    ("Sam Patel", "left", 3),
    ("Jamie Brooks", "right", 3),
    ("Taylor Nguyen", "right", 2),
]
PARENT = "Casey Carter"
TEAM = "2031 Review"
#: The two wall ball drills: the rep generator makes their signal; ground balls need movement data it does not make.
DRILLS = ("lax_wall_ball_strong", "lax_wall_ball_offhand")
WEEKS = 3


def creds_path(db_path: Path) -> Path:
    return Path(db_path).resolve().parent / "review_account.json"


def _new_password() -> str:
    return "Review-" + secrets.token_urlsafe(9)


def load_or_make_creds(path: Path) -> dict[str, Any]:
    creds = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    wanted = {"universal": DIRECTOR_EMAIL, "parent": PARENT_EMAIL, "athlete": ATHLETE_EMAIL}
    if all(k in creds for k in wanted):
        return creds
    for key, email in wanted.items():
        creds.setdefault(key, {"email": email, "password": _new_password()})
    path.write_text(json.dumps(creds, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return creds


def _org(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM organizations WHERE name = ? ORDER BY id LIMIT 1", (REVIEW_PROGRAM,)).fetchone()
    return int(row[0]) if row else None


def _history(store: Store, athlete_id: int, per_week: int, hand: str, rng: random.Random) -> int:
    import seed_demo  # the demo seeder's rep generator, so the history looks like real training

    end_of_day = datetime.now(timezone.utc).replace(hour=23, minute=30, second=0, microsecond=0)
    made = 0
    for day_offset in range(WEEKS * 7, 0, -1):
        if rng.random() > per_week / 7.0:
            continue
        when = end_of_day - timedelta(days=day_offset, hours=rng.uniform(0, 10))
        key = rng.choice(DRILLS)
        offhand_bias = 0.95 if key.endswith("offhand") else 0.05
        if hand == "left":
            offhand_bias = 1 - offhand_bias
        reps, duration = seed_demo.synth_reps(rng, key, offhand_bias, False, dominant=hand)
        spec = get_drill(key)
        ball = {}
        if spec.ball is not None and spec.ball.counts:
            ball = {"track_quality": rng.uniform(0.7, 0.9), "ball_contacts": max(1, len(reps) - rng.randint(0, 2)),
                    "ball_travel": rng.uniform(0.9, 2.1)}
        started = store.start_session(athlete_id, key)
        store.submit_session(athlete_id, started["session_id"], started["nonce"], duration_ms=duration, reps=reps,
                             mean_confidence=rng.uniform(0.84, 0.94), client_version="review", device_label="review",
                             **ball)
        iso = when.isoformat(timespec="seconds")
        with transaction(store.conn) as conn:
            conn.execute("UPDATE sessions SET started_at=?, submitted_at=?, completed_at=? WHERE id=?",
                         (iso, iso, iso, started["session_id"]))
            conn.execute("UPDATE xp_ledger SET day=?, created_at=? WHERE session_id=?",
                         (when.date().isoformat(), iso, started["session_id"]))
        made += 1
    store._sync_badges(athlete_id)
    return made


def build(store: Store, creds: dict[str, Any], seed: int = 7) -> dict[str, Any]:
    """Make the review program. Returns what was made."""
    rng = random.Random(seed)
    org_id = store.create_org(REVIEW_PROGRAM, sport="lacrosse")
    director = store.create_user(org_id, "director", "Review Director", email=DIRECTOR_EMAIL)
    team = store.create_team(org_id, TEAM, "2026", age_group="2031")
    coach = store.create_user(org_id, "coach", "Review Coach", email=COACH_EMAIL)
    store.assign_staff_to_team(coach["id"], team["id"])
    # Contact details on file, so neither dashboard opens on a step asking for them.
    store.conn.execute("UPDATE users SET phone = ? WHERE id IN (?, ?)", ("615 555 0101", director["id"], coach["id"]))
    store.conn.commit()
    athletes = []
    sessions = 0
    for i, (name, hand, per_week) in enumerate(ATHLETES):
        a = store.create_user(org_id, "athlete", name, birth_year=2014, dominant_hand=hand,
                              guardian_consent=True)
        store.join_team(team["join_code"], a["id"], jersey=str(4 + i * 7), position="Midfield")
        sessions += _history(store, a["id"], per_week, hand, rng)
        athletes.append(a)
    first = athletes[0]
    invite = guardians_mod.create_invite(store.conn, first["id"], director["id"], email=creds["parent"]["email"])
    parent = guardians_mod.redeem_invite(store.conn, invite["code"], PARENT, creds["parent"]["email"],
                                         phone="615 555 0100")
    for scope in (guardians_mod.Scope.PARTICIPATION, guardians_mod.Scope.DATA_RETENTION):
        guardians_mod.set_consent(store.conn, first["id"], parent["guardian_id"], scope, True)
    passwords_mod.set_first(store.conn, int(parent["guardian_id"]), creds["parent"]["email"],
                            creds["parent"]["password"])
    passwords_mod.set_first(store.conn, int(first["id"]), creds["athlete"]["email"], creds["athlete"]["password"])
    passwords_mod.set_first(store.conn, int(director["id"]), creds["universal"]["email"],
                            creds["universal"]["password"])
    return {"org_id": org_id, "sessions": sessions, "athletes": len(athletes)}


def ensure(store: Store, creds: dict[str, Any]) -> dict[str, Any]:
    """Make the review program if it is not there; either way, check both sign-ins work."""
    org_id = _org(store.conn)
    made = None
    if org_id is None:
        made = build(store, creds)
        org_id = made["org_id"]
    director = store.conn.execute(
        "SELECT id FROM users WHERE org_id = ? AND role = 'director' ORDER BY id LIMIT 1", (org_id,)).fetchone()
    if director is not None and passwords_mod.get(store.conn, int(director["id"])) is None:
        passwords_mod.set_first(store.conn, int(director["id"]), creds["universal"]["email"],
                                creds["universal"]["password"])
    for who in ("universal", "parent", "athlete"):
        uid = passwords_mod.verify_login(store.conn, creds[who]["email"], creds[who]["password"])
        row = store.conn.execute("SELECT org_id, active FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
        if row is None or int(row["org_id"]) != org_id or not row["active"]:
            raise SystemExit(f"the {who} sign-in does not work in the review program; look before submitting")
    return {"org_id": org_id, "made": made}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=None, help="database file (default: the app's own)")
    parser.add_argument("--show", action="store_true", help="print the two sign-ins")
    args = parser.parse_args()
    from offdays.config import CONFIG
    from offdays.db import connect

    db_path = Path(args.db) if args.db else Path(CONFIG.db_path)
    creds = load_or_make_creds(creds_path(db_path))
    store = Store(connect(db_path))
    out = ensure(store, creds)
    if out["made"]:
        print(f"Made {REVIEW_PROGRAM} (program {out['org_id']}): {out['made']['athletes']} athletes, "
              f"{out['made']['sessions']} sessions.")
    else:
        print(f"{REVIEW_PROGRAM} is there (program {out['org_id']}); both sign-ins work.")
    if args.show:
        print(f"  Universal (every view): {creds['universal']['email']}  /  {creds['universal']['password']}")
        print(f"  Parent:  {creds['parent']['email']}  /  {creds['parent']['password']}")
        print(f"  Athlete: {creds['athlete']['email']}  /  {creds['athlete']['password']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
