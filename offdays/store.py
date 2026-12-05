"""Data access: the only module that talks SQL.

Everything above this layer works in domain objects. Everything below is
SQLite. Keeping that boundary sharp is what makes a later move to Postgres a
contained change.
"""

from __future__ import annotations

import json
import logging
import pathlib
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import clock
from .config import CONFIG
from . import linked as linked_mod
from . import sports
from . import ball as ball_mod
from . import footwork
from . import shooting
from . import sweep
from . import rhythm
from . import shotspeed
from . import distance as distance_mod
from . import movement
from . import goalie
from . import rewatch
from . import notifications
from . import recognition
from . import challenges as challenges_mod
from . import leaderboard as leaderboard_mod
from . import library
from .drills.catalog import ALL_DRILLS
from . import family
from . import film
from . import staff_film
from . import clip_for
from . import beat_last
from . import signin_life
from . import iq_shelf
from . import rtp
from . import wellness
from .db import (connect, fresh_token, hash_token, init_db, new_join_code,
                  new_nonce, new_token, transaction)
from .drills import DRILLS_BY_KEY, get_drill
from .drills.base import Metric, SignalKind
from . import assignments as assignments_mod
from . import billing as billing_mod
from . import guardians as guardians_mod
from . import passwords as passwords_mod
from . import invites as invites_mod
from . import contacts as contacts_mod
from . import load as load_mod
from . import roster as roster_mod
from . import absence
from . import adaptive
from . import i18n
from . import injury_history
from . import roster_sync
from . import technique
from . import notifications as notify
from .integrity import SINGLE_HAND_DRILLS, RepEvent, SessionClaim, evaluate, settle_hands
from .quality import QualityReport, RepFeature, analyze as analyze_quality
from .scoring import (
    AthleteStats,
    BADGES_BY_KEY,
    RepCredit,
    compute_streak,
    credit_reps,
    daily_cap_for,
    badge_progress as scoring_badge_progress,
    earned_badges,
    level_progress,
    pool_cap,
    pool_members,
    score_session,
)
from . import week_plan

log = logging.getLogger(__name__)

#: Where a club's badge lives. Served as a static file like any other asset.
TEAM_LOGOS = pathlib.Path(__file__).parent / "web" / "static" / "teams"

#: A squad bigger than this is not a squad. Generous, because the whole point
#: is that a coach can outrun their own roster size.
MAX_WORDINGS = 60

#: One recognition message, on a phone, read by a child. Longer than this and
#: it is a letter.
MAX_WORDING_CHARS = 320


def _cap_note(credit: RepCredit, drill, chosen: int | None = None) -> str:
    """Why fewer reps counted than the camera saw, in the athlete's terms.
    `chosen` is the program's own number for an age-table drill, if the
    director set one."""
    what = (f"{drill.name}" if credit.cap_scope == "drill"
            else f"{drill.name} and the drills it shares a limit with")
    minutes = drill.scoring.daily_cap_minutes
    if minutes and credit.cap_scope == "drill":
        how_much = f"about {minutes:g} minutes of work for your age"
    elif drill.scoring.daily_cap_by_age is not None and credit.cap_scope == "drill":
        # Stated as the guidance it is, the way a pitch count is told to a
        # kid: the program's number when the director set one and it bound,
        # otherwise a day's shots for your age. Never a figure to beat.
        unit = "shots" if getattr(drill, "shot", None) is not None else "reps"
        if chosen and credit.cap == chosen:
            how_much = f"{credit.cap} {unit} a day, the number your program set"
        else:
            how_much = f"about {credit.cap} {unit} a day for your age"
    else:
        how_much = f"{credit.cap} reps"
    return (
        f"The camera counted {credit.seen_total} reps and {credit.total} of them "
        f"count toward today. {what} counts up to {how_much} a day, so the "
        f"rest is practice, not points. Tomorrow starts fresh."
    )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _opt_float(value: Any) -> float | None:
    """Coerce a client-supplied number, treating anything unusable as absent."""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _opt_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


# How far back a device-reported completion time may be honoured. Past this
# the claim is unverifiable, so the session is credited to the day it arrived.
OFFLINE_BACKDATE_LIMIT_DAYS = 14
# Things an athlete may log by hand in one day; only the first earns XP.
MAX_LOGGED_PER_DAY = 4


#: Carried in the response and shown on the screen, the way `second_looks`
#: carries its own. A grid of children's names with a column headed "not yet"
#: will be read as a naughty list unless it says plainly that it is not one.
_COVERAGE_NOTE = (
    "Coverage, not compliance. This says which clips have reached the squad, "
    "so you know what you can build on at practice and what still needs "
    "showing. An athlete under \u201cnot yet\u201d has a clip left to watch, "
    "which is a fact about the clip rather than about them."
)




class StoreError(Exception):
    """A request that is well-formed but not permissible."""


@dataclass
class Membership:
    org_id: int
    org_name: str
    role: str


@dataclass
class Principal:
    """The authenticated caller, in one program at a time."""

    id: int
    org_id: int
    role: str
    display_name: str
    dominant_hand: str | None
    memberships: list[Membership] = field(default_factory=list)
    # Teams this caller may see. None means every team in the program.
    team_ids: list[int] | None = None
    # Set when this is not the director at all but a 0FFDAYS master admin looking at the program through the
    # director's eyes (offdays/master.py). Reading only; the name is who is looking.
    master_admin: str = ""

    @property
    def is_staff(self) -> bool:
        return self.role in ("coach", "director")

    @property
    def is_director(self) -> bool:
        return self.role == "director"

    @property
    def team_scoped(self) -> bool:
        return self.team_ids is not None

    def can_see_team(self, team_id: int | None) -> bool:
        if self.team_ids is None:
            return True
        return team_id in self.team_ids

    def scope_filter(self) -> tuple[str, list[Any]]:
        """SQL fragment restricting a query to this caller's teams.

        Returns an empty fragment for unscoped callers so the same query text
        works for a director and a single-team assistant coach.
        """
        if self.team_ids is None:
            return "", []
        if not self.team_ids:
            # Scoped to nothing: a condition that is false rather than one that
            # is absent, so an empty scope cannot silently mean "everything".
            return " AND 1 = 0", []
        placeholders = ",".join("?" for _ in self.team_ids)
        return (
            f" AND EXISTS (SELECT 1 FROM team_members tmx WHERE tmx.user_id = u.id "
            f"AND tmx.team_id IN ({placeholders}))",
            list(self.team_ids),
        )


def _write_imported_sports(
    conn: sqlite3.Connection, athlete_id: int, keys: list[str], now: str
) -> None:
    """Record sports from a roster import, without seasons.

    Seasons are left empty on purpose. A roster column will not carry them,
    and inventing a plausible season span would relax the specialisation gate
    on data nobody actually gave us. An empty season list scores as a short
    year, which is the cautious direction: it never makes an athlete look more
    single-sport than they are, and the athlete can fill in the real seasons.
    """
    if not keys:
        return
    conn.executemany(
        "INSERT OR REPLACE INTO athlete_sports(athlete_id, sport, seasons, "
        "is_primary, updated_at) VALUES (?,?,?,?,?)",
        [(athlete_id, key, "", int(i == 0), now) for i, key in enumerate(keys)],
    )


class Store:
    def __init__(self, conn: sqlite3.Connection | None = None) -> None:
        self.conn = conn or connect()
        init_db(self.conn)
        # Coaches' own drills are real DrillSpecs and have to resolve by key
        # before anything asks for one, or an athlete's own history breaks the
        # moment they open it.
        library.load_all(self.conn)

    def close(self) -> None:
        """Release the connection. Safe to call twice.

        No checkpoint here: health.py owns WAL maintenance, and a checkpoint
        on close contends with any other open handle on the same file.
        """
        conn, self.conn = self.conn, None
        if conn is not None:
            conn.close()

    # ------------------------------------------------------------------
    # Multi-sport participation
    # ------------------------------------------------------------------

    def set_athlete_sports(
        self, athlete_id: int, entries: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Replace an athlete's recorded sports.

        A full replace rather than a merge: the picker this backs shows the
        whole list, so what comes back *is* the answer. Merging would leave a
        sport a kid deliberately unticked sitting in the table, which is the
        direction that matters -- a stale extra sport makes them look more
        multi-sport than they are, and that relaxes the specialisation gate.
        """
        cleaned: list[tuple[str, str, int]] = []
        seen: set[str] = set()
        primary_taken = False
        for entry in entries or []:
            sport = sports.normalize(entry.get("sport"))
            if sport is None or sport.key in seen:
                continue
            seen.add(sport.key)
            seasons = sports.clean_seasons(entry.get("seasons"))
            is_primary = bool(entry.get("is_primary")) and not primary_taken
            primary_taken = primary_taken or is_primary
            cleaned.append((sport.key, ",".join(seasons), int(is_primary)))

        # Exactly one primary. Falling back to the sport with the longest
        # season keeps `assess` from having to invent one, and keeps the
        # stored rows honest about what the athlete was actually asked.
        if cleaned and not primary_taken:
            widest = max(range(len(cleaned)), key=lambda i: len(cleaned[i][1]))
            key, seasons, _ = cleaned[widest]
            cleaned[widest] = (key, seasons, 1)

        now = _iso(_now())
        with transaction(self.conn) as conn:
            conn.execute("DELETE FROM athlete_sports WHERE athlete_id = ?", (athlete_id,))
            conn.executemany(
                "INSERT INTO athlete_sports(athlete_id, sport, seasons, is_primary, "
                "updated_at) VALUES (?,?,?,?,?)",
                [(athlete_id, key, seasons, primary, now) for key, seasons, primary in cleaned],
            )
        return self.athlete_sports(athlete_id)

    def athlete_sports(self, athlete_id: int) -> list[dict[str, Any]]:
        return [
            {
                "sport": row["sport"],
                "seasons": [s for s in (row["seasons"] or "").split(",") if s],
                "is_primary": bool(row["is_primary"]),
            }
            for row in self.conn.execute(
                "SELECT sport, seasons, is_primary FROM athlete_sports "
                "WHERE athlete_id = ? ORDER BY is_primary DESC, sport",
                (athlete_id,),
            )
        ]

    # ------------------------------------------------------------------
    # Soreness and injury
    # ------------------------------------------------------------------

    def check_in(
        self, athlete_id: int, soreness: str, day: date | None = None
    ) -> dict[str, Any]:
        """Record how an athlete feels today.

        Awards nothing and costs nothing. It protects the streak the same way
        a recovery day does, which is the point: an athlete who loses a streak
        by admitting they are sore learns to tick "fine", and then the whole
        feature is a machine for producing false reassurance.
        """
        if soreness not in wellness.Severity.ORDER:
            raise StoreError(f"unknown soreness value: {soreness}")
        day = day or clock.today()
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO wellness_checkins(athlete_id, day, soreness, "
                "created_at) VALUES (?,?,?,?)",
                (athlete_id, day.isoformat(), soreness, _iso(_now())),
            )
        return {"day": day.isoformat(), "soreness": soreness, "counts_toward_streak": True}

    def report_discomfort(
        self,
        athlete_id: int,
        area: str,
        severity: str,
        *,
        side: str = "",
        flags: list[str] | None = None,
        note: str = "",
        started_on: date | None = None,
        day: date | None = None,
    ) -> dict[str, Any]:
        """Log something that hurts, or update today's report for that area.

        One open report per area: a second report on the same knee is the same
        knee, and stacking rows would make "days running" meaningless and the
        coach view a wall of duplicates.
        """
        if area not in wellness.AREAS_BY_KEY:
            raise StoreError(f"unknown body area: {area}")
        if severity not in wellness.Severity.ORDER:
            raise StoreError(f"unknown severity: {severity}")
        if side not in wellness.SIDES:
            raise StoreError(f"unknown side: {side}")

        day = day or clock.today()
        kept = [f for f in (flags or []) if f in wellness.FLAGS]
        open_row = self.conn.execute(
            "SELECT id, severity, previous_severity, started_on FROM discomfort_reports "
            "WHERE athlete_id = ? AND area = ? AND resolved_on IS NULL "
            "ORDER BY reported_on DESC LIMIT 1",
            (athlete_id, area),
        ).fetchone()

        with transaction(self.conn) as conn:
            if open_row is not None:
                # Only moved when the severity actually changes: a kid fixing a
                # typo in today's report must not overwrite the real previous
                # reading and erase the trend.
                previous = (
                    open_row["severity"] if open_row["severity"] != severity
                    else open_row["previous_severity"]
                )
                conn.execute(
                    "UPDATE discomfort_reports SET severity = ?, side = ?, flags = ?, "
                    "note = ?, reported_on = ?, previous_severity = ? WHERE id = ?",
                    (severity, side, ",".join(kept), note, day.isoformat(),
                     previous, open_row["id"]),
                )
                report_id = int(open_row["id"])
            else:
                cur = conn.execute(
                    "INSERT INTO discomfort_reports(athlete_id, area, side, severity, "
                    "flags, note, started_on, reported_on, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (athlete_id, area, side, severity, ",".join(kept), note,
                     (started_on or day).isoformat(), day.isoformat(), _iso(_now())),
                )
                report_id = int(cur.lastrowid)

        # Reporting it is itself a check-in. Asking a kid who just described a
        # sore knee to also tick a mood face is friction with no information
        # behind it, and friction is what stops the next report happening.
        self.check_in(athlete_id, max(severity, "sore", key=wellness.Severity.rank), day)

        # A live ramp on this area steps back rather than carrying on as if
        # nothing happened -- and it steps back one stage, not to the start.
        setback = None
        if severity != wellness.Severity.FINE:
            setback = self.record_setback(athlete_id, area, day)

        previous = open_row["severity"] if open_row is not None else None
        return {"id": report_id, "previous": previous, "setback": setback}

    def resolve_discomfort(
        self, athlete_id: int, report_id: int, day: date | None = None
    ) -> dict[str, Any]:
        """Close a report. Something serious opens a ramp rather than ending.

        An athlete saying "better now" about a knee that gave way is not the
        same event as saying it about a stiff thigh, and treating them the same
        is how a kid walks straight from an injury back into full training. The
        report still closes -- what changes is that a plan opens behind it, and
        the plan needs an adult.
        """
        day = day or clock.today()
        status = self.wellness_status(athlete_id, day)
        pair = next(
            ((r, a) for r, a in zip(status.reports, status.assessments) if r.id == report_id),
            None,
        )

        with transaction(self.conn) as conn:
            changed = conn.execute(
                "UPDATE discomfort_reports SET resolved_on = ? "
                "WHERE id = ? AND athlete_id = ? AND resolved_on IS NULL",
                (day.isoformat(), report_id, athlete_id),
            ).rowcount
        if not changed or pair is None:
            return {"resolved": bool(changed), "plan": None}

        report, assessment = pair
        clearance = rtp.required_clearance(report.area.urgent, assessment.action)
        if clearance == rtp.Clearance.NONE:
            return {"resolved": True, "plan": None}

        opened = self.open_return_plan(
            athlete_id, report_id, report.area.key, clearance, day
        )
        return {
            "resolved": True,
            "plan": self.return_plan(opened["id"], day) if opened else None,
        }

    def wellness_status(
        self, athlete_id: int, today: date | None = None
    ) -> wellness.Status:
        """Open reports for an athlete, with what to do about each."""
        today = today or clock.today()
        stale = (today - timedelta(days=wellness.STALE_AFTER_DAYS)).isoformat()
        rows = self.conn.execute(
            "SELECT * FROM discomfort_reports WHERE athlete_id = ? "
            "AND resolved_on IS NULL AND reported_on >= ? ORDER BY reported_on DESC",
            (athlete_id, stale),
        ).fetchall()

        reports, assessments = [], []
        for row in rows:
            report = wellness.Report(
                id=int(row["id"]),
                athlete_id=athlete_id,
                area=wellness.AREAS_BY_KEY[row["area"]],
                side=row["side"] or "",
                severity=row["severity"],
                started_on=date.fromisoformat(row["started_on"]),
                reported_on=date.fromisoformat(row["reported_on"]),
                flags=tuple(f for f in (row["flags"] or "").split(",") if f),
                note=row["note"] or "",
                previous=row["previous_severity"],
            )
            reports.append(report)
            assessments.append(wellness.assess(report))

        checked = self.conn.execute(
            "SELECT 1 FROM wellness_checkins WHERE athlete_id = ? AND day = ?",
            (athlete_id, today.isoformat()),
        ).fetchone()
        return wellness.Status(
            reports, assessments, checked is not None,
            plans=self.active_return_plans(athlete_id, today),
            today=today,
        )

    def _checkin_days(self, athlete_id: int) -> list[date]:
        return [
            date.fromisoformat(r["day"])
            for r in self.conn.execute(
                "SELECT day FROM wellness_checkins WHERE athlete_id = ?", (athlete_id,)
            )
        ]

    # ------------------------------------------------------------------
    # Returning to training
    # ------------------------------------------------------------------

    def _log_plan_event(
        self, conn, plan_id: int, kind: str, detail: str = "",
        actor_id: int | None = None, actor_name: str = "", day: date | None = None,
    ) -> None:
        conn.execute(
            "INSERT INTO return_plan_events(plan_id, kind, detail, actor_id, "
            "actor_name, day, created_at) VALUES (?,?,?,?,?,?,?)",
            (plan_id, kind, detail, actor_id, actor_name,
             (day or clock.today()).isoformat(), _iso(_now())),
        )

    def open_return_plan(
        self,
        athlete_id: int,
        report_id: int,
        area: str,
        clearance: str,
        day: date | None = None,
    ) -> dict[str, Any] | None:
        """Start a ramp back. Returns None if one is already open for this area.

        Called from `resolve_discomfort` rather than exposed on its own: a plan
        exists because an athlete tried to say they were better after something
        serious, and inventing plans any other way would let one be started
        without a report behind it.
        """
        day = day or clock.today()
        existing = self.conn.execute(
            "SELECT id FROM return_plans WHERE athlete_id = ? AND area = ? "
            "AND completed_on IS NULL",
            (athlete_id, area),
        ).fetchone()
        if existing is not None:
            return None

        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO return_plans(athlete_id, report_id, area, stage, "
                "clearance, started_on, stage_started_on, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (athlete_id, report_id, area, rtp.FIRST_STAGE.key, clearance,
                 day.isoformat(), day.isoformat(), _iso(_now())),
            )
            plan_id = int(cur.lastrowid)
            self._log_plan_event(
                conn, plan_id, "opened", f"clearance required: {clearance}", day=day
            )
        return {"id": plan_id, "clearance": clearance}

    def clear_return_plan(
        self,
        plan_id: int,
        actor_id: int,
        actor_name: str,
        clinician_name: str = "",
        day: date | None = None,
    ) -> dict[str, Any]:
        """Record that a human said this athlete can start their ramp.

        The app is storing someone else's decision, never making one. For a
        plan that needs a clinician, a name is required -- not because we can
        check it, but because typing one makes the step deliberate rather than
        a tap on the way to the pitch.
        """
        day = day or clock.today()
        row = self.conn.execute(
            "SELECT * FROM return_plans WHERE id = ?", (plan_id,)
        ).fetchone()
        if row is None or row["completed_on"] is not None:
            raise StoreError("no open return plan with that id")
        if row["cleared_on"] is not None:
            raise StoreError("that return plan has already been cleared")
        if row["clearance"] == rtp.Clearance.CLINICIAN and not clinician_name.strip():
            raise StoreError(
                "this return needs the name of the doctor or physio who cleared them"
            )

        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE return_plans SET cleared_on = ?, cleared_by = ?, "
                "cleared_by_name = ?, clinician_name = ?, stage = ?, "
                "stage_started_on = ? WHERE id = ?",
                (day.isoformat(), actor_id, actor_name, clinician_name.strip(),
                 rtp.next_stage(row["stage"]).key, day.isoformat(), plan_id),
            )
            detail = f"cleared by {actor_name}"
            if clinician_name.strip():
                detail += f", attested clinician: {clinician_name.strip()}"
            self._log_plan_event(
                conn, plan_id, "cleared", detail, actor_id, actor_name, day
            )
        return self.return_plan(plan_id)

    def advance_return_plan(
        self, athlete_id: int, plan_id: int, day: date | None = None
    ) -> dict[str, Any]:
        day = day or clock.today()
        plan = self._load_plan(plan_id, athlete_id)
        gate = rtp.can_advance(plan, day)
        if not gate["ok"]:
            raise StoreError(gate["reason"])

        moved = rtp.next_stage(plan.stage)
        done = moved.key == rtp.LAST_STAGE.key
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE return_plans SET stage = ?, stage_started_on = ?, "
                "completed_on = ? WHERE id = ?",
                (moved.key, day.isoformat(), day.isoformat() if done else None, plan_id),
            )
            self._log_plan_event(
                conn, plan_id, "advanced", f"{plan.stage} -> {moved.key}", day=day
            )
        return self.return_plan(plan_id)

    def record_setback(
        self, athlete_id: int, area: str, day: date | None = None
    ) -> dict[str, Any] | None:
        """Step an active plan back one stage because symptoms returned.

        One stage, never back to the start. Resetting the plan is the same
        mistake as charging a streak for reporting soreness: if speaking up
        costs a week, a kid who wants to play on Saturday stops speaking up.
        """
        day = day or clock.today()
        row = self.conn.execute(
            "SELECT * FROM return_plans WHERE athlete_id = ? AND area = ? "
            "AND completed_on IS NULL AND cleared_on IS NOT NULL",
            (athlete_id, area),
        ).fetchone()
        if row is None or row["stage"] == rtp.FIRST_STAGE.key:
            return None

        dropped = rtp.previous_stage(row["stage"])
        setbacks = int(row["setbacks"]) + 1
        # Two is the point where the ramp itself is not the answer any more.
        needs_reclearance = setbacks >= rtp.SETBACKS_BEFORE_RECLEARANCE
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE return_plans SET stage = ?, stage_started_on = ?, "
                "setbacks = ?, cleared_on = ? WHERE id = ?",
                (dropped.key, day.isoformat(), setbacks,
                 None if needs_reclearance else row["cleared_on"], row["id"]),
            )
            self._log_plan_event(
                conn, row["id"], "setback",
                f"{row['stage']} -> {dropped.key} (setback {setbacks})", day=day,
            )
        return self.return_plan(int(row["id"]))

    def _load_plan(self, plan_id: int, athlete_id: int | None = None) -> rtp.Plan:
        sql = "SELECT * FROM return_plans WHERE id = ?"
        params: list[Any] = [plan_id]
        if athlete_id is not None:
            sql += " AND athlete_id = ?"
            params.append(athlete_id)
        row = self.conn.execute(sql, params).fetchone()
        if row is None:
            raise StoreError("no return plan with that id")

        started = date.fromisoformat(row["started_on"])
        clear_days = tuple(
            date.fromisoformat(r["day"])
            for r in self.conn.execute(
                "SELECT day FROM wellness_checkins WHERE athlete_id = ? AND day >= ? "
                "AND soreness IN ('fine', 'niggle')",
                (row["athlete_id"], started.isoformat()),
            )
        )
        return rtp.Plan(
            id=int(row["id"]),
            athlete_id=int(row["athlete_id"]),
            area=row["area"],
            area_label=wellness.AREAS_BY_KEY[row["area"]].label,
            stage=row["stage"],
            started_on=started,
            stage_started_on=date.fromisoformat(row["stage_started_on"]),
            clearance=row["clearance"],
            cleared_on=date.fromisoformat(row["cleared_on"]) if row["cleared_on"] else None,
            cleared_by_name=row["cleared_by_name"] or "",
            clinician_name=row["clinician_name"] or "",
            setbacks=int(row["setbacks"]),
            completed_on=(
                date.fromisoformat(row["completed_on"]) if row["completed_on"] else None
            ),
            clear_days=clear_days,
        )

    def return_plan(self, plan_id: int, today: date | None = None) -> dict[str, Any]:
        return self._load_plan(plan_id).to_dict(today or clock.today())

    def active_return_plans(
        self, athlete_id: int, today: date | None = None
    ) -> list[rtp.Plan]:
        """Live ramps, ignoring any the athlete has clearly walked away from."""
        today = today or clock.today()
        stale = (today - timedelta(days=rtp.STALE_AFTER_DAYS)).isoformat()
        return [
            self._load_plan(int(row["id"]))
            for row in self.conn.execute(
                "SELECT id FROM return_plans WHERE athlete_id = ? "
                "AND completed_on IS NULL AND stage_started_on >= ? ORDER BY id",
                (athlete_id, stale),
            )
        ]

    def plan_history(self, plan_id: int) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self.conn.execute(
                "SELECT kind, detail, actor_name, day FROM return_plan_events "
                "WHERE plan_id = ? ORDER BY id",
                (plan_id,),
            )
        ]

    # ------------------------------------------------------------------
    # Film study
    # ------------------------------------------------------------------

    def create_clip(
        self,
        org_id: int,
        raw_video: str,
        title: str,
        *,
        focus: str = "",
        provider: str = "youtube",
        start_s: int = 0,
        end_s: int | None = None,
        positions: list[str] | None = None,
        min_age: int = 0,
        max_age: int = 200,
        question: dict[str, Any] | None = None,
        created_by: int | None = None,
        media_bytes: int = 0,
        for_team_id: int | None = None,
        for_athlete_id: int | None = None,
    ) -> dict[str, Any]:
        """Curate a clip. Coaches paste a link; this works out what it is."""
        try:
            clip_for.check(self.conn, org_id, for_team_id, for_athlete_id)
        except clip_for.AudienceError as exc:
            raise StoreError(str(exc)) from exc
        if provider not in film.PROVIDERS:
            raise StoreError(f"unknown clip provider: {provider}")
        if provider == "youtube":
            video_id = film.parse_youtube_id(raw_video)
            if video_id is None:
                raise StoreError("that does not look like a YouTube link or video id")
        elif provider == "instagram":
            video_id = film.parse_instagram(raw_video)
            if video_id is None:
                raise StoreError("that does not look like a link to an Instagram post or reel")
            # Instagram's player gives no start, end or length, so there is nothing to trim and nothing to time.
            start_s, end_s = 0, None
            min_age = max(int(min_age), film.INSTAGRAM_MIN_AGE)
        elif provider == "facebook":
            # Only ever a pointer to Facebook's own player: the kind and the number. The video is not fetched or kept.
            video_id = film.parse_facebook(raw_video)
            if video_id is None:
                raise StoreError("that does not look like a link to a Facebook video or reel")
            start_s, end_s = 0, None
            min_age = max(int(min_age), film.FACEBOOK_MIN_AGE)
        elif provider == "upload":
            video_id = (raw_video or "").strip()
            if staff_film.path_for(video_id) is None:
                raise StoreError("that video file is not here")
            if not end_s:
                raise StoreError("the video's length is needed")
            start_s = 0
        else:
            video_id = (raw_video or "").strip()
            if not video_id.startswith("https://"):
                raise StoreError("a self-hosted clip needs an https link")

        if end_s is not None and end_s <= start_s:
            raise StoreError("the clip has to end after it starts")

        # The length cap is a product rule, not a preference: a ten-minute
        # "short clip" is how a film feature turns into homework.
        longest = max(b.clip_max_s for b in film.BANDS)
        if end_s is not None and (end_s - start_s) > longest:
            raise StoreError(
                f"clips are capped at {longest} seconds, so trim it to the moment "
                "that actually teaches something"
            )

        # A highlight reel is not a bad video; it is a video that teaches
        # nothing while looking exactly like film study. It fills the shelf, it
        # earns the same XP, and the athlete comes away having watched somebody
        # else be good at lacrosse. Refused rather than warned about, because a
        # warning on a screen a coach sees once is a warning nobody reads -- and
        # the fix is to retitle it, which costs nothing.
        marker = film.looks_like_highlights(title)
        if marker is not None:
            raise StoreError(
                f"\u201c{marker}\u201d in the title -- this shelf is for clips that "
                "teach a decision, not for highlight reels. " + film.WHAT_TO_CUT
                + " If it really does teach something, give it a title that "
                "says what."
            )

        parsed = film.Question(**question) if question else None
        if parsed is not None and not (0 <= parsed.answer < len(parsed.options)):
            raise StoreError("the answer has to be one of the options")

        if for_athlete_id is not None:
            # A clip picked for one player who would never be shown it is refused, with the reason, rather than
            # saved where nobody will see it.
            probe = film.Clip(
                id=0, org_id=org_id, provider=provider, video_id=video_id, title=title.strip(), focus=focus.strip(),
                start_s=int(start_s), end_s=end_s, min_age=int(min_age), max_age=int(max_age))
            reason = clip_for.why_not(self.conn, probe, for_athlete_id)
            if reason:
                raise StoreError(f"This player would not be shown that clip: {reason}.")

        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO clips(org_id, provider, video_id, title, focus, start_s, "
                "end_s, positions, min_age, max_age, question, created_by, created_at, media_bytes, rights_ok_at, "
                "for_team_id, for_athlete_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (org_id, provider, video_id, title.strip(), focus.strip(), int(start_s),
                 end_s, ",".join(positions or []), int(min_age), int(max_age),
                 json.dumps(question) if question else None, created_by, _iso(_now()),
                 int(media_bytes) if provider == "upload" else 0, _iso(_now()) if provider == "upload" else None,
                 for_team_id, for_athlete_id),
            )
        return self.clip(int(cur.lastrowid))

    def _row_to_clip(self, row) -> film.Clip:
        raw = json.loads(row["question"]) if row["question"] else None
        return film.Clip(
            id=int(row["id"]), org_id=int(row["org_id"]), provider=row["provider"],
            video_id=row["video_id"], title=row["title"], focus=row["focus"] or "",
            start_s=int(row["start_s"]), end_s=row["end_s"],
            positions=tuple(p for p in (row["positions"] or "").split(",") if p),
            min_age=int(row["min_age"]), max_age=int(row["max_age"]),
            question=film.Question(
                prompt=raw["prompt"], options=tuple(raw["options"]),
                answer=int(raw["answer"]), because=raw.get("because", ""),
            ) if raw else None,
            active=bool(row["active"]),
            shelf=row["shelf"] or "", credit=row["credit"] or "",
        )

    def clip(self, clip_id: int) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
        if row is None:
            raise StoreError("no clip with that id")
        return self._row_to_clip(row).to_dict()

    def retire_clip(self, org_id: int, clip_id: int) -> bool:
        row = self.conn.execute(
            "SELECT provider, video_id FROM clips WHERE id = ? AND org_id = ?", (clip_id, org_id)).fetchone()
        with transaction(self.conn) as conn:
            size = conn.execute(
                "SELECT media_bytes FROM clips WHERE id = ? AND org_id = ?", (clip_id, org_id)).fetchone()
            done = bool(conn.execute(
                "UPDATE clips SET active = 0, media_bytes = 0 WHERE id = ? AND org_id = ?",
                (clip_id, org_id),
            ).rowcount)
            # Another team may have been sent the same uploaded video (offdays/clip_share.py): one file, several
            # clips. The file stays while any of them is live, and its size moves to one that is.
            other = conn.execute(
                "SELECT id FROM clips WHERE org_id = ? AND provider = 'upload' AND video_id = ? AND active = 1 "
                "ORDER BY id LIMIT 1", (org_id, row["video_id"])).fetchone() \
                if done and row is not None and row["provider"] == "upload" else None
            if other is not None and size is not None and int(size["media_bytes"] or 0):
                conn.execute("UPDATE clips SET media_bytes = ? WHERE id = ?", (int(size["media_bytes"]), other["id"]))
        # A coach's own file is deleted with the last clip that uses it, not kept: removing it has to mean it is gone.
        if done and row is not None and row["provider"] == "upload" and other is None:
            staff_film.remove(row["video_id"])
        return done

    def uploaded_video_bytes(self, org_id: int) -> int:
        """How much of the program's allowance its coaches' own videos are using."""
        return int(self.conn.execute(
            "SELECT COALESCE(SUM(media_bytes), 0) FROM clips WHERE org_id = ? AND provider = 'upload' AND active = 1",
            (org_id,)).fetchone()[0])

    def in_program(self, user_id: int, org_id: int) -> bool:
        """An active person who belongs to this program (their home program, or a membership in it)."""
        return self.conn.execute(
            "SELECT 1 FROM users u WHERE u.id = ? AND u.active = 1 AND (u.org_id = ? OR EXISTS ("
            "SELECT 1 FROM memberships m WHERE m.user_id = u.id AND m.org_id = ? AND m.active = 1))",
            (user_id, org_id, org_id)).fetchone() is not None

    def uploaded_clip_file(self, clip_id: int, user_id: int) -> tuple[pathlib.Path, str] | None:
        """(path, mime) of a coach's uploaded clip, if it is still on the shelf and this person may see it."""
        row = self.conn.execute(
            "SELECT org_id, video_id, for_team_id, for_athlete_id FROM clips "
            "WHERE id = ? AND active = 1 AND provider = 'upload'",
            (clip_id,)).fetchone()
        if row is None or not self.in_program(user_id, int(row["org_id"])):
            return None
        # A clip for one team or one player plays for staff and for the athletes it is for, nobody else.
        who = self.conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if who is not None and who["role"] in ("athlete", "guardian") and not clip_for.can_watch(self.conn, row, user_id):
            return None
        path = staff_film.path_for(row["video_id"])
        return (path, staff_film.mime_for(row["video_id"])) if path is not None else None

    def set_shelf_clip_hidden(self, org_id: int, clip_id: int, hidden: bool) -> bool:
        """Hide a built-in clip from this program, or bring it back. False if it is not one of theirs.

        Only default-shelf rows: a program's own clips are retired with `retire_clip`. Restoring
        also forgets the complaints about it, so a link that has been fixed gets a clean start.
        """
        with transaction(self.conn) as conn:
            changed = bool(conn.execute(
                "UPDATE clips SET active = ? WHERE id = ? AND org_id = ? AND shelf = 'default'",
                (0 if hidden else 1, clip_id, org_id),
            ).rowcount)
            if changed and not hidden:
                conn.execute("UPDATE clips SET unavailable_n = 0 WHERE id = ?", (clip_id,))
                conn.execute("UPDATE clip_watches SET unplayable = 0 WHERE clip_id = ?", (clip_id,))
        return changed

    def set_default_shelf(self, org_id: int, on: bool) -> None:
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE organizations SET default_shelf = ? WHERE id = ?", (1 if on else 0, org_id)
            )

    #: Seconds of real playback after which a "could not play" report is not believed:
    #: it played, so there is nothing to give back and no reason to blame the video.
    PLAYED_S = 5.0

    def report_unplayable(self, athlete_id: int, watch_id: int) -> dict[str, Any]:
        """The player could not load the video (taken down, embedding switched off, blocked).

        Gives the athlete their allowance slot back (a dead link must not cost one of two clips a
        day), keeps the clip from being offered to them again, and counts the athlete -- once, no
        matter how many times they retry -- against the clip. Enough different athletes and a
        built-in clip stops being offered to the whole program.
        """
        row = self.conn.execute(
            "SELECT w.id, w.clip_id, w.watched_s FROM clip_watches w "
            "WHERE w.id = ? AND w.athlete_id = ?", (watch_id, athlete_id),
        ).fetchone()
        if row is None:
            raise StoreError("no watch with that id")
        if float(row["watched_s"]) >= self.PLAYED_S:
            return {"counted": False, "reports": 0}
        with transaction(self.conn) as conn:
            conn.execute("UPDATE clip_watches SET unplayable = 1 WHERE id = ?", (watch_id,))
            reports = int(conn.execute(
                "SELECT COUNT(DISTINCT athlete_id) FROM clip_watches "
                "WHERE clip_id = ? AND unplayable = 1", (row["clip_id"],),
            ).fetchone()[0])
            conn.execute(
                "UPDATE clips SET unavailable_n = ? WHERE id = ?", (reports, row["clip_id"])
            )
        return {"counted": True, "reports": reports}

    def film_day(self, athlete_id: int, day: date | None = None) -> film.DayState:
        """How much film this athlete has had today, against their allowance."""
        day = day or clock.today()
        profile = self.conn.execute(
            "SELECT birth_year, birth_year_estimated FROM users WHERE id = ?",
            (athlete_id,),
        ).fetchone()
        age = None
        if profile is not None and profile["birth_year"]:
            age = day.year - int(profile["birth_year"])
        band = film.band_for(
            age, bool(profile["birth_year_estimated"]) if profile else False
        )
        row = self.conn.execute(
            "SELECT COALESCE(SUM(watched_s), 0) AS secs, COUNT(*) AS n "
            "FROM clip_watches WHERE athlete_id = ? AND day = ? AND unplayable = 0",
            (athlete_id, day.isoformat()),
        ).fetchone()
        return film.DayState(band, float(row["secs"]) / 60.0, int(row["n"]))

    def clips_for_athlete(
        self, athlete_id: int, org_id: int, day: date | None = None, limit: int = 12
    ) -> dict[str, Any]:
        """Today's shortlist, already filtered by age and by what is left.

        The program's own clips come first. The built-in shelf (`iq_shelf`) fills only
        the room those leave in today's allowance, so a program that added nothing still
        has something to watch and a program that added plenty never sees filler.

        Returns an empty list once the day's allowance is gone rather than a
        list with a disabled flag: a grid of clips an athlete cannot watch is
        an invitation to find them somewhere else.
        """
        day = day or clock.today()
        state = self.film_day(athlete_id, day)
        profile = self.conn.execute(
            "SELECT birth_year, birth_year_estimated FROM users WHERE id = ?", (athlete_id,)
        ).fetchone()
        age = day.year - int(profile["birth_year"]) if profile and profile["birth_year"] else None
        estimated = bool(profile["birth_year_estimated"]) if profile else False

        # A clip this athlete's phone could not play is never offered to them again,
        # and does not count as having been seen.
        dead = {
            int(r["clip_id"]) for r in self.conn.execute(
                "SELECT DISTINCT clip_id FROM clip_watches WHERE athlete_id = ? AND unplayable = 1",
                (athlete_id,),
            )
        }
        seen = {
            int(r["clip_id"]) for r in self.conn.execute(
                "SELECT clip_id FROM clip_watches WHERE athlete_id = ? AND day = ? AND unplayable = 0",
                (athlete_id, day.isoformat()),
            )
        }
        out: list[dict[str, Any]] = []
        # Anything already watched, offered back rather than hidden. Going over
        # a clip a second time is what film study is; a feed that removed a
        # clip the moment it was watched made the one thing an athlete is most
        # likely to want -- another look before practice -- the one thing the
        # screen would not give them.
        #
        # Kept in its own list so a revisit never displaces a new clip, and so
        # the screen can say plainly which is which.
        again: list[dict[str, Any]] = []
        for row in self.conn.execute(
            "SELECT * FROM clips WHERE org_id = ? AND active = 1 AND shelf = '' ORDER BY id DESC",
            (org_id,),
        ):
            clip = self._row_to_clip(row)
            if clip.id in dead or not clip.suits(age, state.band, estimated):
                continue
            # A clip for another team or another player is not this athlete's to see (offdays/clip_for.py).
            if not clip_for.can_watch(self.conn, row, athlete_id):
                continue
            picked = clip_for.picked(row)
            if clip.id in seen:
                again.append({
                    **clip.to_dict(), "picked": picked,
                    "looks": rewatch.for_athlete(self.conn, athlete_id, clip.id),
                })
                continue
            if state.spent:
                continue
            out.append({**clip.to_dict(), "picked": picked})
        # What a coach picked for this player comes first, then what was picked for their team, then the rest.
        out.sort(key=lambda c: {"you": 0, "team": 1}.get(c["picked"], 2))
        del out[limit:]

        if iq_shelf.is_on(self.conn, org_id):
            self._offer_shelf(athlete_id, org_id, day, age, state, dead, out, again, limit)

        return {
            "day": state.to_dict(),
            "clips": out,
            "again": again,
            # Said before anything is recorded. Nothing else in this product
            # watches a child quietly and this will not be the first thing.
            "rewatch_notice": rewatch.NOTICE,
        }

    def _offer_shelf(
        self, athlete_id: int, org_id: int, day: date, age: int | None,
        state: film.DayState, dead: set[int], out: list[dict[str, Any]],
        again: list[dict[str, Any]], limit: int,
    ) -> None:
        """Add today's built-in clips to `out` (new ones, and old ones that are due again)."""
        iq_shelf.ensure(self.conn, org_id)
        # An unknown age is treated as the top of the 11-12 band, the same conservative
        # default every other age limit uses, so nobody is shown what a 15-year-old would be.
        effective_age = age if age is not None else film.DEFAULT_BAND.max_age

        sport_row = self.conn.execute(
            "SELECT sport FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        sport = (sport_row["sport"] if sport_row else None) or "lacrosse"
        position_row = self.conn.execute(
            "SELECT position FROM team_members WHERE user_id = ? AND position != '' "
            "ORDER BY joined_at DESC LIMIT 1", (athlete_id,),
        ).fetchone()
        from . import positions as _positions_mod

        resolved = _positions_mod.normalize(position_row["position"], sport) if position_row else None
        position_key = resolved.key if resolved else None

        history: dict[int, tuple[str, bool]] = {}
        for r in self.conn.execute(
            "SELECT clip_id, day, answered, answer_ok FROM clip_watches "
            "WHERE athlete_id = ? AND unplayable = 0 ORDER BY day ASC, id ASC", (athlete_id,),
        ):
            history[int(r["clip_id"])] = (r["day"], r["answered"] is not None and r["answer_ok"] == 0)

        candidates: list[film.Clip] = []
        for row in self.conn.execute(
            "SELECT * FROM clips WHERE org_id = ? AND active = 1 AND shelf = 'default' "
            "AND unavailable_n < ? ORDER BY id", (org_id, iq_shelf.UNAVAILABLE_LIMIT),
        ):
            clip = self._row_to_clip(row)
            if clip.id in dead or not clip.suits(effective_age, state.band):
                continue
            # A goalie clip is for goalies. Unknown position sees none of them.
            if clip.positions and position_key not in clip.positions:
                continue
            candidates.append(clip)

        today_iso = day.isoformat()
        watched_today = {c.id for c in candidates if history.get(c.id, ("", False))[0] == today_iso}
        for clip in candidates:
            if clip.id in watched_today:
                again.append({
                    **clip.to_dict(),
                    "looks": rewatch.for_athlete(self.conn, athlete_id, clip.id),
                })

        if state.spent:
            return
        room = min(limit - len(out), state.clips_left - len(out))
        picked = iq_shelf.pick(
            [c for c in candidates if c.id not in watched_today], history,
            today=day, room=room, young=effective_age <= iq_shelf.FUNDAMENTAL_MAX_AGE,
            age=effective_age,
        )
        for clip, days_since in picked:
            out.append({**clip.to_dict(), "days_since": days_since})

    def start_watch(
        self, athlete_id: int, clip_id: int, day: date | None = None
    ) -> dict[str, Any]:
        day = day or clock.today()
        clip = self.conn.execute(
            "SELECT * FROM clips WHERE id = ? AND active = 1", (clip_id,)
        ).fetchone()
        if clip is None:
            raise StoreError("no clip with that id")
        # Checked here as well as on the shortlist: a clip for another team or player cannot be opened by its number.
        if not clip_for.can_watch(self.conn, clip, athlete_id):
            raise StoreError("no clip with that id")
        provider = clip["provider"]
        if provider in film.EMBEDDED:
            # Checked here as well as on the shortlist: the shortlist is only what the screen shows.
            who = self.conn.execute(
                "SELECT birth_year, birth_year_estimated FROM users WHERE id = ?", (athlete_id,)).fetchone()
            age = day.year - int(who["birth_year"]) if who and who["birth_year"] else None
            if film.embed_too_young(provider, age, bool(who and who["birth_year_estimated"])):
                raise StoreError("no clip with that id")
        if provider == "upload" and not self.in_program(athlete_id, int(clip["org_id"])):
            raise StoreError("no clip with that id")
        extra: dict[str, Any] = {}
        if provider == "upload":
            extra["media_url"] = staff_film.media_url(clip_id, athlete_id)
            extra["media_type"] = staff_film.mime_for(clip["video_id"])

        state = self.film_day(athlete_id, day)
        existing = self.conn.execute(
            "SELECT id, looks, verdict FROM clip_watches "
            "WHERE athlete_id = ? AND clip_id = ? AND day = ?",
            (athlete_id, clip_id, day.isoformat()),
        ).fetchone()
        # The cap gates starting something new. Finishing a clip already begun
        # is never blocked -- stopping a kid halfway through is a worse
        # outcome than a minute over.
        if existing is None and state.spent:
            raise StoreError(state.message())

        now = _iso(_now())
        if existing is not None:
            looks = int(existing["looks"])
            # A clip already covered and started again is a deliberate second
            # pass, not a resume. Counted, never blocked: the daily cap exists
            # against burning a kid out on new material, and refusing to let
            # them re-check something they have already seen would make this
            # feature useless exactly when it matters, the night before a game.
            #
            # Nothing about the watch state is reset. Coverage stays where it
            # was, so a second pass cannot manufacture credit that a first one
            # did not earn.
            if existing["verdict"] in (film.Verdict.WATCHED, film.Verdict.OPENED):
                looks += 1
                with transaction(self.conn) as conn:
                    conn.execute(
                        "UPDATE clip_watches SET looks = ? WHERE id = ?",
                        (looks, int(existing["id"])),
                    )
            return {
                "watch_id": int(existing["id"]),
                "resumed": True,
                "looks": looks,
                "rewatch_notice": rewatch.NOTICE,
                **extra,
            }
        # An Instagram clip is "opened" from the start and stays that way: its player says nothing about what was
        # played, so it is never called watched and never earns film XP.
        first = film.Verdict.OPENED if provider in film.EMBEDDED else film.Verdict.PARTIAL
        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO clip_watches(athlete_id, clip_id, day, started_at, "
                "last_beat_at, verdict) VALUES (?,?,?,?,?,?)",
                (athlete_id, clip_id, day.isoformat(), now, now, first),
            )
        return {
            "watch_id": int(cur.lastrowid),
            "resumed": False,
            "looks": rewatch.for_athlete(self.conn, athlete_id, clip_id),
            "rewatch_notice": rewatch.NOTICE,
            **extra,
        }

    def record_beat(
        self,
        athlete_id: int,
        watch_id: int,
        position_s: float,
        *,
        muted: bool = False,
        hidden: bool = False,
        rate: float = 1.0,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Fold one heartbeat into a watch and re-score it.

        The wall-clock gap comes from the server's own record of the last beat,
        never from the client: a payload that reports its own elapsed time can
        report whatever makes the numbers work.
        """
        row = self.conn.execute(
            "SELECT w.*, c.start_s, c.end_s, c.provider FROM clip_watches w "
            "JOIN clips c ON c.id = w.clip_id WHERE w.id = ? AND w.athlete_id = ?",
            (watch_id, athlete_id),
        ).fetchone()
        if row is None:
            raise StoreError("no watch with that id")
        if row["provider"] not in film.TRACKED:
            # Nothing a client says about an untracked player can be checked, so nothing is credited.
            raise StoreError("no watch with that id")

        now = now or _now()
        gap = (now - datetime.fromisoformat(row["last_beat_at"])).total_seconds()
        length = max(0, int(row["end_s"] - row["start_s"])) if row["end_s"] else 0

        state = film.WatchState(
            length_s=length,
            position_s=float(row["position_s"]),
            watched_s=float(row["watched_s"]),
            audible_s=float(row["audible_s"]),
            focused_s=float(row["focused_s"]),
            wall_s=float(row["wall_s"]),
            seeks=int(row["seeks"]),
            max_rate=float(row["max_rate"]),
            seen=set(json.loads(row["seen_json"] or "[]")),
        )
        film.apply_beat(
            state, position_s, gap, muted=muted, hidden=hidden, rate=rate,
        )
        verdict = film.assess(state)

        awarded = int(row["xp_awarded"])
        if verdict == film.Verdict.WATCHED and not awarded:
            awarded = self._award_film_xp(athlete_id, watch_id, clock.day_of(now))

        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE clip_watches SET position_s = ?, watched_s = ?, audible_s = ?, "
                "focused_s = ?, wall_s = ?, seeks = ?, max_rate = ?, seen_json = ?, "
                "verdict = ?, xp_awarded = ?, last_beat_at = ? WHERE id = ?",
                (state.position_s, state.watched_s, state.audible_s, state.focused_s,
                 state.wall_s, state.seeks, state.max_rate,
                 json.dumps(sorted(state.seen)), verdict, awarded,
                 _iso(now), watch_id),
            )
        return {
            "watch_id": watch_id, "verdict": verdict, "xp_awarded": awarded,
            **state.to_dict(),
            "day": self.film_day(athlete_id, clock.day_of(now)).to_dict(),
        }

    def _award_film_xp(self, athlete_id: int, watch_id: int, day: date) -> int:
        """Small, capped, and the same whether the answer was right.

        Being wrong about a slide is the entire reason to watch film, so the
        reward is for attention rather than correctness -- and it is capped
        low so that a kid cannot out-earn training by watching video.

        Paid once per clip, ever. Rewatching is deliberately outside the
        economy: the moment it pays, the cheapest XP in the product is
        replaying yesterday's clip with the sound on, and the second look --
        the behaviour this whole feature exists to encourage -- stops meaning
        anything the moment it is worth points.
        """
        paid = self.conn.execute(
            "SELECT 1 FROM clip_watches w "
            "WHERE w.athlete_id = ? AND w.xp_awarded > 0 AND w.id != ? "
            "  AND w.clip_id = (SELECT clip_id FROM clip_watches WHERE id = ?)",
            (athlete_id, watch_id, watch_id),
        ).fetchone()
        if paid is not None:
            return 0

        already = self.conn.execute(
            "SELECT COALESCE(SUM(xp_awarded), 0) AS t FROM clip_watches "
            "WHERE athlete_id = ? AND day = ?",
            (athlete_id, day.isoformat()),
        ).fetchone()
        room = max(0, film.XP_DAILY_CAP - int(already["t"]))
        amount = min(film.XP_PER_WATCH, room)
        if amount <= 0:
            return 0
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO xp_ledger(athlete_id, session_id, amount, reason, day, "
                "created_at) VALUES (?,?,?,?,?,?)",
                (athlete_id, None, amount, f"film:{watch_id}", day.isoformat(),
                 _iso(_now())),
            )
        return amount

    def answer_clip(
        self, athlete_id: int, watch_id: int, choice: int
    ) -> dict[str, Any]:
        """Record what they picked, and tell them why.

        Getting it wrong costs nothing and is not reported to a coach as a
        score. What a coach sees is who is watching, not who is clever.
        """
        row = self.conn.execute(
            "SELECT w.id, c.question FROM clip_watches w JOIN clips c ON c.id = w.clip_id "
            "WHERE w.id = ? AND w.athlete_id = ?",
            (watch_id, athlete_id),
        ).fetchone()
        if row is None:
            raise StoreError("no watch with that id")
        if not row["question"]:
            raise StoreError("that clip has no question")

        question = json.loads(row["question"])
        correct = int(choice) == int(question["answer"])
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE clip_watches SET answered = ?, answer_ok = ? WHERE id = ?",
                (int(choice), int(correct), watch_id),
            )
        return {
            "correct": correct,
            "answer": int(question["answer"]),
            "because": question.get("because", ""),
        }

    def second_looks(
        self, athlete_ids: list[int], days: int = 28
    ) -> dict[str, Any]:
        """Clips these athletes went back to, grouped by clip.

        Grouped by clip rather than by athlete because the useful output is a
        practice plan. The same rows sorted athlete-first would be a list of
        the kids who need the most help, which nobody asked for and which
        would be read that way whatever it was labelled.
        """
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        clips = rewatch.for_clips(self.conn, athlete_ids, since=start)
        return {
            "days": days,
            "clips": [clip.to_dict() for clip in clips],
            # Said on the coach's screen too, so nobody reads this list as a
            # list of athletes who are behind.
            "how_to_read": (
                "Going back to a clip is the film module working. These are "
                "the athletes checking their own understanding, and the clips "
                "worth a few minutes at practice -- not a list of who is "
                "struggling."
            ),
        }

    def film_watch_log(self, athlete_id: int, days: int = 30) -> dict[str, Any]:
        """The clips one athlete watched, and how many times each, for the coach of a team they are on.

        One row per clip, most recently watched first. Never ordered by how often a clip was watched: the film module tells the
        athlete (rewatch.NOTICE) that a coach can see a second look and that it reads as making sure, and a list sorted by count
        would read as a list of who is slow. A clip the player's phone could not play is left out, since nothing was watched.
        Whether the question was answered right is not here: that stays reported per clip, never per athlete.
        """
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        rows = self.conn.execute(
            "SELECT c.id AS clip_id, c.title, c.credit, w.day, w.looks, w.verdict, w.watched_s, w.id AS wid "
            "FROM clip_watches w JOIN clips c ON c.id = w.clip_id "
            "WHERE w.athlete_id = ? AND w.day >= ? AND w.unplayable = 0 ORDER BY w.day, w.id",
            (athlete_id, start)).fetchall()
        by_clip: dict[int, dict[str, Any]] = {}
        for r in rows:
            c = by_clip.setdefault(int(r["clip_id"]), {
                "clip_id": int(r["clip_id"]), "title": r["title"], "credit": r["credit"], "times": 0, "days": 0,
                "first_on": r["day"], "last_on": r["day"], "last_verdict": r["verdict"], "seconds": 0.0})
            c["times"] += max(1, int(r["looks"]))
            c["days"] += 1
            c["last_on"] = r["day"]
            c["last_verdict"] = r["verdict"]
            c["seconds"] += float(r["watched_s"] or 0)
        clips = sorted(by_clip.values(), key=lambda c: (c["last_on"], c["clip_id"]), reverse=True)
        for c in clips:
            c["minutes"] = round(c.pop("seconds") / 60.0, 1)
        return {
            "clips": clips,
            "total_clips": len(clips),
            "total_times": sum(c["times"] for c in clips),
            "again": sum(1 for c in clips if c["times"] > 1),
        }

    def film_history(
        self, athlete_id: int, days: int = 28
    ) -> dict[str, Any]:
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        rows = self.conn.execute(
            "SELECT w.day, w.verdict, w.watched_s, c.title FROM clip_watches w "
            "JOIN clips c ON c.id = w.clip_id "
            "WHERE w.athlete_id = ? AND w.day >= ? ORDER BY w.day DESC, w.id DESC",
            (athlete_id, start),
        ).fetchall()
        watched = [r for r in rows if r["verdict"] == film.Verdict.WATCHED]
        # Film keeps its own streak rather than feeding the training one. A
        # clip is worth less XP than the streak threshold on purpose: letting
        # film hold the training streak would mean a streak maintained from
        # the sofa, which is the opposite of what the streak is for.
        watched_days = sorted({date.fromisoformat(r["day"]) for r in watched})
        # Paused by an absence too. A child on a family holiday is not
        # expected to keep up with the app at all, and a film streak that
        # survives the trip while the training streak does not would be an
        # odd thing to teach them.
        streak = compute_streak(
            watched_days, clock.today(),
            paused=absence.paused_days(self.conn, athlete_id),
        )
        return {
            "streak": streak.current,
            "longest_streak": streak.longest,
            "days": len({r["day"] for r in watched}),
            "clips": len(watched),
            "minutes": round(sum(float(r["watched_s"]) for r in watched) / 60.0, 1),
            "recent": [
                {"day": r["day"], "title": r["title"], "verdict": r["verdict"]}
                for r in rows[:20]
            ],
        }

    def clip_coverage(
        self, org_id: int, athlete_ids: list[int], days: int = 28
    ) -> dict[str, Any]:
        """Who has seen each clip, and who has not.

        The question a coach actually has before practice is "I want to talk
        about the man-down slide -- has everyone seen it?". `team_film` cannot
        answer it: it reports how many clips each athlete finished, never
        which. So this is grouped by clip, the way `second_looks` is, and for
        the same reason -- the same rows sorted athlete-first are a list of
        who is behind, and would be read that way whatever the heading said.

        Within a clip the names are alphabetical, never ordered by minutes or
        by how much was seen. The buckets are coverage, not a mark: an athlete
        appears under "not yet" because the clip is still to watch, which is a
        fact about the clip's reach and not a judgement of the child.

        Question results are reported per clip and never per athlete. Whether
        nine of eleven got it right tells a coach if the point landed, which
        is worth knowing; who got it wrong turns one comprehension question
        into a grade book, which this module deliberately is not.
        """
        if not athlete_ids:
            return {"days": days, "clips": [], "roster_count": 0,
                    "how_to_read": _COVERAGE_NOTE}
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        marks = ",".join("?" for _ in athlete_ids)

        clips = self.conn.execute(
            "SELECT id, title, focus, question, provider, for_team_id, for_athlete_id FROM clips "
            "WHERE org_id = ? AND active = 1 AND shelf = '' ORDER BY id DESC",
            (org_id,),
        ).fetchall()
        names = {
            int(r["id"]): r["display_name"]
            for r in self.conn.execute(
                f"SELECT id, display_name FROM users WHERE id IN ({marks})",
                tuple(athlete_ids),
            ).fetchall()
        }

        # One pass over the watches rather than a query per clip: a roster of
        # thirty and a shelf of forty clips is twelve hundred round trips the
        # obvious way round.
        watches: dict[int, dict[int, sqlite3.Row]] = {}
        for r in self.conn.execute(
            f"SELECT clip_id, athlete_id, verdict, looks, seen_json, answered, "
            f"  answer_ok FROM clip_watches "
            f"WHERE athlete_id IN ({marks}) AND day >= ?",
            (*athlete_ids, start),
        ).fetchall():
            # An athlete may watch the same clip on more than one day. The
            # best verdict wins: having watched it properly once is having
            # watched it, and a later partial re-open does not undo that.
            seen = watches.setdefault(int(r["clip_id"]), {})
            prev = seen.get(int(r["athlete_id"]))
            if prev is None or (
                r["verdict"] == film.Verdict.WATCHED
                and prev["verdict"] != film.Verdict.WATCHED
            ):
                seen[int(r["athlete_id"])] = r

        out = []
        for clip in clips:
            rows = watches.get(int(clip["id"]), {})
            watched, started, not_yet = [], [], []
            asked = correct = 0
            # A clip for one team or one player is only "not yet" for the athletes it is for. One that is for
            # nobody on this roster is left out.
            only = clip_for.members(self.conn, clip)
            if only is not None and not (only & set(names)):
                continue
            for athlete_id, name in names.items():
                if only is not None and athlete_id not in only:
                    continue
                row = rows.get(athlete_id)
                if row is None:
                    not_yet.append({"athlete_id": athlete_id, "display_name": name})
                    continue
                if row["answered"] is not None:
                    asked += 1
                    correct += 1 if row["answer_ok"] else 0
                entry = {
                    "athlete_id": athlete_id,
                    "display_name": name,
                    "looks": int(row["looks"] or 1),
                    "verdict": row["verdict"],
                }
                if row["verdict"] == film.Verdict.WATCHED:
                    watched.append(entry)
                else:
                    started.append(entry)
            key = lambda a: a["display_name"].lower()  # noqa: E731
            out.append({
                "clip_id": int(clip["id"]),
                "title": clip["title"],
                "focus": clip["focus"],
                "has_question": bool(clip["question"]),
                "provider": clip["provider"],
                "tracked": clip["provider"] in film.TRACKED,
                "for": clip_for.label(self.conn, clip),
                "watched": sorted(watched, key=key),
                "started": sorted(started, key=key),
                "not_yet": sorted(not_yet, key=key),
                "watched_count": len(watched),
                "answered_count": asked,
                "answered_right": correct,
            })
        return {
            "days": days,
            "roster_count": len(names),
            "clips": out,
            "how_to_read": _COVERAGE_NOTE,
        }

    def team_film(
        self, athlete_ids: list[int], days: int = 7
    ) -> dict[str, Any]:
        """Who is putting the time in, without ranking anyone by minutes."""
        if not athlete_ids:
            return {"athletes": [], "clips_watched": 0, "days": days}
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        marks = ",".join("?" for _ in athlete_ids)
        rows = self.conn.execute(
            f"SELECT w.athlete_id, u.display_name, "
            f"  SUM(CASE WHEN w.verdict = 'watched' THEN 1 ELSE 0 END) AS watched, "
            f"  COUNT(*) AS started, "
            f"  COUNT(DISTINCT CASE WHEN w.verdict = 'watched' THEN w.day END) AS days "
            f"FROM clip_watches w JOIN users u ON u.id = w.athlete_id "
            f"WHERE w.athlete_id IN ({marks}) AND w.day >= ? "
            f"GROUP BY w.athlete_id ORDER BY days DESC, watched DESC",
            (*athlete_ids, start),
        ).fetchall()
        return {
            "days": days,
            "clips_watched": sum(int(r["watched"]) for r in rows),
            "athletes": [
                {
                    "athlete_id": int(r["athlete_id"]),
                    "display_name": r["display_name"],
                    "clips_watched": int(r["watched"]),
                    "clips_started": int(r["started"]),
                    "days_with_film": int(r["days"]),
                }
                for r in rows
            ],
        }

    def team_ball_drills(
        self, athlete_ids: list[int], days: int = 14
    ) -> dict[str, Any]:
        """Skill work, and who needs help pointing their phone.

        The framing figure is the useful half. An athlete whose sessions keep
        coming back with the ball barely visible is not slacking and is not
        cheating -- they have propped their phone somewhere it cannot see, and
        that is two minutes of a coach's time to fix. Nothing else in this
        product can tell a coach that.

        Reports touches rather than minutes, and does not rank by volume, for
        the same reason every other board here does not.
        """
        if not athlete_ids:
            return {"days": days, "athletes": [], "drills": [], "needs_framing_help": []}

        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        marks = ",".join("?" for _ in athlete_ids)
        ball_keys = [d.key for d in ALL_DRILLS if d.ball is not None]
        if not ball_keys:
            return {"days": days, "athletes": [], "drills": [], "needs_framing_help": []}
        drill_marks = ",".join("?" for _ in ball_keys)

        rows = self.conn.execute(
            f"SELECT s.athlete_id, u.display_name, s.drill_key, s.status, "
            f"       s.reps_total, s.reps_left, s.reps_right, s.mean_confidence, "
            f"       s.duration_ms, s.day AS day "
            f"FROM ("
            f"  SELECT *, local_day(COALESCE(completed_at, submitted_at)) AS day "
            f"  FROM sessions WHERE athlete_id IN ({marks}) "
            f"  AND drill_key IN ({drill_marks}) AND status != 'open'"
            f") s JOIN users u ON u.id = s.athlete_id "
            f"WHERE s.day >= ? ORDER BY s.athlete_id",
            (*athlete_ids, *ball_keys, start),
        ).fetchall()

        by_athlete: dict[int, dict[str, Any]] = {}
        by_drill: dict[str, dict[str, Any]] = {}
        for row in rows:
            athlete = by_athlete.setdefault(int(row["athlete_id"]), {
                "athlete_id": int(row["athlete_id"]),
                "display_name": row["display_name"],
                "touches": 0, "sessions": 0, "held": 0,
                "left": 0, "right": 0,
                "framing_sum": 0.0, "framing_n": 0,
                "drills": set(),
            })
            athlete["sessions"] += 1
            athlete["drills"].add(row["drill_key"])
            if row["status"] == "counted":
                athlete["touches"] += int(row["reps_total"] or 0)
                athlete["left"] += int(row["reps_left"] or 0)
                athlete["right"] += int(row["reps_right"] or 0)
            elif row["status"] == "review":
                athlete["held"] += 1
            # Ball drills store the track quality in mean_confidence, which is
            # what the client sends for them.
            athlete["framing_sum"] += float(row["mean_confidence"] or 0)
            athlete["framing_n"] += 1

            drill = by_drill.setdefault(row["drill_key"], {
                "drill_key": row["drill_key"],
                "name": DRILLS_BY_KEY[row["drill_key"]].name,
                "sport": DRILLS_BY_KEY[row["drill_key"]].sport,
                "athletes": set(), "touches": 0, "sessions": 0,
            })
            drill["athletes"].add(int(row["athlete_id"]))
            drill["sessions"] += 1
            if row["status"] == "counted":
                drill["touches"] += int(row["reps_total"] or 0)

        athletes = []
        for entry in by_athlete.values():
            framing = entry["framing_sum"] / entry["framing_n"] if entry["framing_n"] else 0
            hands = entry["left"] + entry["right"]
            athletes.append({
                **{k: v for k, v in entry.items()
                   if k not in ("framing_sum", "framing_n", "drills", "left", "right")},
                "drills": sorted(entry["drills"]),
                "framing": round(framing, 3),
                # Only reported where the drill attributes a side at all, and
                # as a share rather than a ranking.
                "weak_side_share": round(entry["left"] / hands, 3) if hands else None,
            })
        athletes.sort(key=lambda a: -a["touches"])

        drills = [
            {**d, "athletes": len(d["athletes"])}
            for d in sorted(by_drill.values(), key=lambda d: -d["sessions"])
        ]

        # The actionable list. Two or more sessions, because one badly propped
        # phone is an accident and three is a habit worth a word about.
        help_needed = [
            a for a in athletes
            if a["sessions"] >= 2 and a["framing"] < 0.30
        ]
        return {
            "days": days,
            "athletes": athletes,
            "drills": drills,
            "needs_framing_help": help_needed,
        }

    # ------------------------------------------------------------------
    # Coach recognition
    # ------------------------------------------------------------------

    def org_branding(self, org_id: int) -> dict[str, str]:
        """The club's name and badge, for the top of every screen.

        An athlete opens this app to train for *their* club, not for us. The
        program's mark leads and the 0FFDAYS one sits behind it -- a child
        should see their own badge first, and a director handing this to
        parents should see their program rather than a vendor.
        """
        row = self.conn.execute(
            "SELECT name, logo_file FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        if row is None:
            return {"name": "", "logo": ""}
        logo = (row["logo_file"] or "").strip()
        # Only serve a file that is actually there. A broken image in the
        # header is worse than no image at all. Two homes: a file shipped in
        # the repo under teams/, or one the director uploaded, which lives
        # beside the database and is served at /uploads/.
        if logo and (CONFIG.uploads_dir / logo).exists():
            return {"name": row["name"], "logo": f"/uploads/{logo}"}
        if logo and not (TEAM_LOGOS / logo).exists():
            logo = ""
        return {"name": row["name"], "logo": f"teams/{logo}" if logo else ""}

    def set_org_logo(self, org_id: int, filename: str) -> dict[str, str]:
        name = (filename or "").strip()
        if name and ("/" in name or "\\" in name or name.startswith(".")):
            raise StoreError("a logo is a file name, not a path")
        if name and not ((TEAM_LOGOS / name).exists() or (CONFIG.uploads_dir / name).exists()):
            raise StoreError(f"no such logo: {name}")
        with transaction(self.conn) as conn:
            # Any new or removed image drops the website approval: what was
            # looked at is no longer what is stored, even when the file name
            # (org-<id>.png) happens to be the same.
            conn.execute("UPDATE organizations SET logo_file = ?, showcase_approved_logo = NULL "
                         "WHERE id = ?", (name or None, org_id))
        return self.org_branding(org_id)

    # ------------------------------------------------ terms and the website wall
    TERMS_VERSION = "2026-11"
    _NOT_PUBLIC = ("UI health",)

    def showcase_status(self, org_id: int) -> dict[str, Any]:
        """What the director is told about their place on the website."""
        row = self.conn.execute(
            "SELECT showcase_ok, logo_file, showcase_approved_logo FROM organizations WHERE id = ?",
            (org_id,)).fetchone()
        if row is None:
            raise StoreError("unknown program")
        allowed = bool(row["showcase_ok"])
        logo = (row["logo_file"] or "").strip()
        if not allowed:
            status = "withdrawn"
        elif not logo:
            status = "no_logo"
        elif row["showcase_approved_logo"] == logo:
            status = "live"
        elif row["showcase_approved_logo"] == "!" + logo:
            status = "declined"
        else:
            status = "waiting"
        return {"allowed": allowed, "status": status}

    def set_showcase_allowed(self, org_id: int, allowed: bool) -> dict[str, Any]:
        with transaction(self.conn) as conn:
            conn.execute("UPDATE organizations SET showcase_ok = ? WHERE id = ?",
                         (1 if allowed else 0, org_id))
        return self.showcase_status(org_id)

    def _showcase_rows(self) -> list[sqlite3.Row]:
        rows = self.conn.execute(
            "SELECT id, name, sport, logo_file, showcase_ok, showcase_approved_logo FROM organizations "
            "WHERE showcase_ok = 1 AND COALESCE(logo_file, '') <> '' ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
        return [r for r in rows
                if not any((r["name"] or "").startswith(p) for p in self._NOT_PUBLIC)
                and (CONFIG.uploads_dir / r["logo_file"]).exists()]

    def public_showcase(self) -> list[dict[str, str]]:
        """The wall on the website: only what has been looked at and approved."""
        out = []
        for r in self._showcase_rows():
            if r["showcase_approved_logo"] != r["logo_file"]:
                continue
            sport = sports.normalize(r["sport"])
            out.append({"name": r["name"], "sport": sport.label if sport else "",
                        "logo": f"/uploads/{r['logo_file']}"})
        return out

    def showcase_review(self) -> dict[str, list[dict[str, Any]]]:
        """For the operator: images waiting for a look, and the ones live now."""
        waiting, live = [], []
        for r in self._showcase_rows():
            item = {"org_id": r["id"], "name": r["name"], "logo": f"/uploads/{r['logo_file']}"}
            if r["showcase_approved_logo"] == "!" + r["logo_file"]:
                continue  # hidden by the operator: stays down until a different image is uploaded
            (live if r["showcase_approved_logo"] == r["logo_file"] else waiting).append(item)
        return {"waiting": waiting, "live": live}

    def approve_showcase(self, org_id: int) -> None:
        row = self.conn.execute(
            "SELECT showcase_ok, logo_file FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if row is None:
            raise StoreError("unknown program")
        if not row["showcase_ok"] or not (row["logo_file"] or "").strip():
            return  # nothing to approve: no permission, or no image
        with transaction(self.conn) as conn:
            conn.execute("UPDATE organizations SET showcase_approved_logo = logo_file WHERE id = ?",
                         (org_id,))

    def hide_showcase(self, org_id: int) -> None:
        if self.conn.execute("SELECT 1 FROM organizations WHERE id = ?", (org_id,)).fetchone() is None:
            raise StoreError("unknown program")
        with transaction(self.conn) as conn:
            # "!" + file marks this exact image as declined. A new upload resets the
            # column, so it is looked at again; the same image is not queued again.
            conn.execute("UPDATE organizations SET showcase_approved_logo = '!' || COALESCE(logo_file, '') "
                         "WHERE id = ?", (org_id,))

    def recognition_templates(self, org_id: int) -> list[dict[str, Any]]:
        """Every milestone, with the writer's own words where they wrote any.

        The shipped defaults differ for a household: a parent saying "see you
        at practice" sounds like a parent trying to talk like a coach, and a
        child hears the difference.
        """
        kind = "family" if self.is_family(org_id) else "program"
        squad = int(self.conn.execute(
            "SELECT COUNT(*) FROM users WHERE org_id = ? AND role = 'athlete' "
            "AND active = 1", (org_id,)
        ).fetchone()[0])
        rows = {
            r["milestone"]: r for r in self.conn.execute(
                "SELECT * FROM recognition_templates WHERE org_id = ?", (org_id,)
            )
        }
        out = []
        for milestone in recognition.MILESTONES:
            row = rows.get(milestone.key)
            entry = milestone.to_dict(
                body=row["body"] if row else "",
                customised=row is not None,
                from_voice=row["from_voice"] if row else "",
                kind=kind,
            )
            entry["enabled"] = bool(row["enabled"]) if row else True
            # How many different ways this milestone can be said, against how
            # many athletes could cross it. A coach who cannot see this number
            # finds out about it from two parents in a car park.
            pool = (recognition.variants(row["body"]) if row
                    else milestone.pool(kind))
            # The whole pool, so the box a coach edits contains every wording
            # rather than the first of twelve. Saving what is shown used to
            # collapse the pool to one message without saying so.
            entry["bodies"] = list(pool)
            entry["wordings"] = len(pool)
            entry["short_by"] = max(0, squad - len(pool))
            out.append(entry)
        return out

    def set_recognition_template(
        self, org_id: int, milestone: str, body: str, enabled: bool, actor_id: int,
        from_voice: str = recognition.Voice.COACH,
    ) -> dict[str, Any]:
        if milestone not in recognition.BY_KEY:
            raise StoreError(f"unknown milestone: {milestone!r}")
        if from_voice not in recognition.Voice.ALL:
            raise StoreError(f"unknown voice: {from_voice!r}")
        text = (body or "").strip()
        if enabled and not text:
            raise StoreError("a message needs some words, or turn the milestone off")
        # One message per paragraph. Checked here rather than at the edge
        # because this is where the splitting rule lives, and a limit on the
        # whole box would let one enormous message through and reject forty
        # good short ones.
        broken = recognition.bad_tokens(text)
        if broken:
            fields = ", ".join(recognition.TOKEN_LABELS[t] for t in recognition.TOKENS)
            raise StoreError(
                f"{broken[0]} is not a field. The fields are {fields}; use the buttons under the box so they "
                "fill in the right name")
        wordings = recognition.variants(text)
        if len(wordings) > MAX_WORDINGS:
            raise StoreError(
                f"that is {len(wordings)} wordings; {MAX_WORDINGS} is the most "
                "this holds")
        for one in wordings:
            if len(one) > MAX_WORDING_CHARS:
                raise StoreError(
                    f"one of these runs to {len(one)} characters; keep each "
                    f"under {MAX_WORDING_CHARS} so it reads on a phone")
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO recognition_templates(org_id, milestone, body, enabled, "
                "from_voice, updated_by, updated_at) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(org_id, milestone) DO UPDATE SET "
                "body = excluded.body, enabled = excluded.enabled, "
                "from_voice = excluded.from_voice, "
                "updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                (org_id, milestone, text, 1 if enabled else 0, from_voice,
                 actor_id, _iso(_now())),
            )
        return {
            "milestone": milestone, "body": text,
            "enabled": enabled, "from_voice": from_voice,
        }

    def recognition_sent(self, org_id: int, limit: int = 40) -> list[dict[str, Any]]:
        """Recognition already sent to this program's athletes.

        The athlete's own copy rather than a guardian's, so a household with
        two parents linked does not read as two messages.
        """
        rows = self.conn.execute(
            "SELECT n.title, n.body, n.from_name, n.created_at, u.display_name "
            "FROM notifications n JOIN users u ON u.id = n.user_id "
            "WHERE n.kind = ? AND n.is_copy = 0 AND u.org_id = ? "
            "ORDER BY n.id DESC LIMIT ?",
            (notifications.Kind.RECOGNITION, org_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def preview_recognition(
        self, org_id: int, body: str, athlete_id: int | None = None,
    ) -> dict[str, Any]:
        """Show exactly what a message will look like when it lands.

        Rendered by the same function that sends it rather than a copy in the
        browser, so what a parent reads in the preview and what their child
        reads on the day cannot drift apart.
        """
        athlete = None
        if athlete_id is not None:
            athlete = self.conn.execute(
                "SELECT display_name, org_id FROM users WHERE id = ? AND org_id = ?",
                (athlete_id, org_id),
            ).fetchone()
        if athlete is None:
            athlete = self.conn.execute(
                "SELECT display_name, org_id FROM users WHERE org_id = ? "
                "AND role = 'athlete' AND active = 1 ORDER BY id LIMIT 1",
                (org_id,),
            ).fetchone()

        name = (athlete["display_name"] if athlete else "") or "Your athlete"
        first_name = name.split()[0]
        sender_id, sender = (
            self._recognising_coach(int(athlete["id"]), org_id)
            if athlete and "id" in athlete.keys()
            else (None, "")
        )
        if not sender:
            row = self.conn.execute(
                "SELECT display_name FROM users WHERE org_id = ? AND role = 'director' AND active = 1 "
                "ORDER BY (id = COALESCE((SELECT owner_user_id FROM organizations WHERE id = ?), 0)) DESC, id LIMIT 1",
                (org_id, org_id),
            ).fetchone()
            sender = row["display_name"] if row else "Your coach"

        team = self.conn.execute(
            "SELECT name FROM teams WHERE org_id = ? ORDER BY id LIMIT 1", (org_id,)
        ).fetchone()
        return {
            "preview": recognition.render(
                body, first_name=first_name, streak=10,
                coach=sender, team=team["name"] if team else "",
            ),
            "as_read_by": first_name,
            "signed": sender,
        }

    def set_program_voice(self, org_id: int, name: str, title: str) -> dict[str, Any]:
        """Name the senior figure whose recognition carries extra weight."""
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE organizations SET voice_name = ?, voice_title = ? WHERE id = ?",
                (name.strip()[:120], title.strip()[:120], org_id),
            )
        return self.program_voice(org_id)

    def program_voice(self, org_id: int) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT voice_name, voice_title FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return {
            "name": row["voice_name"] if row else "",
            "title": row["voice_title"] if row else "",
        }

    def _recognising_coach(self, athlete_id: int, org_id: int) -> tuple[int | None, str]:
        """Whose name goes on the message.

        The coach assigned to the athlete's team if there is one, else a
        director. A name matters more than picking the perfect person: a kid
        reading "Coach Ada noticed" does not audit the org chart.
        """
        row = self.conn.execute(
            "SELECT u.id, u.display_name FROM team_staff ts "
            "JOIN users u ON u.id = ts.user_id "
            "JOIN team_members tm ON tm.team_id = ts.team_id "
            "WHERE tm.user_id = ? ORDER BY ts.created_at LIMIT 1",
            (athlete_id,),
        ).fetchone()
        if row is None:
            row = self.conn.execute(
                "SELECT id, display_name FROM users WHERE org_id = ? AND role = 'director' AND active = 1 "
                "ORDER BY (id = COALESCE((SELECT owner_user_id FROM organizations WHERE id = ?), 0)) DESC, id LIMIT 1",
                (org_id, org_id),
            ).fetchone()
        if row is None:
            return None, "Your coach"
        return int(row["id"]), row["display_name"]

    def _team_name(self, athlete_id: int) -> str:
        row = self.conn.execute(
            "SELECT t.name FROM team_members tm JOIN teams t ON t.id = tm.team_id "
            "WHERE tm.user_id = ? ORDER BY tm.joined_at DESC LIMIT 1",
            (athlete_id,),
        ).fetchone()
        return row["name"] if row else ""

    def award_recognition(
        self, athlete_id: int, sessions_before: int, today: date | None = None
    ) -> list[str]:
        """Send whatever this session just earned. Returns the milestone keys.

        Called from the submit path rather than a nightly job, because "well
        done" an hour after a driveway session lands and "well done" the next
        morning is a report.

        `today` is the day the *session* counts for, not the wall clock. A
        session trained on Sunday in a dead zone and synced on Monday earns
        Sunday's streak, the same rule the rest of scoring follows.
        """
        today = today or clock.today()
        days = sorted(set(self._streak_days(athlete_id)))
        streak = compute_streak(
            days, today, paused=absence.paused_days(self.conn, athlete_id))

        # The first day of the current run, derived from the days themselves
        # rather than counted back from today.
        #
        # Counting back from today was a real bug and a nasty one: a run's
        # start moved by a day every day it continued, so the dedupe key
        # changed, and a ten-day streak sent the same "ten days straight"
        # message again on day eleven and day twelve. A child would learn to
        # ignore the app inside a week.
        start = None
        if streak.current > 0 and days:
            start = days[-1] - timedelta(days=streak.current - 1)

        crossed = recognition.earned(
            sessions_before=sessions_before,
            streak=streak.current,
            streak_start=start,
        )
        if not crossed:
            return []

        athlete = self.conn.execute(
            "SELECT display_name, org_id FROM users WHERE id = ?", (athlete_id,)
        ).fetchone()
        if athlete is None:
            return []
        first_name = (athlete["display_name"] or "").split()[0] if athlete["display_name"] else ""
        coach_id, coach_name = self._recognising_coach(athlete_id, int(athlete["org_id"]))
        team = self._team_name(athlete_id)
        templates = {
            t["key"]: t for t in self.recognition_templates(int(athlete["org_id"]))
        }

        voice = self.program_voice(int(athlete["org_id"]))

        sent = []
        for milestone, key in crossed:
            template = templates.get(milestone.key, {})
            if not template.get("enabled", True):
                continue

            # A senior figure's name only where the program has actually named
            # one. Falling back to the coach means a program that never fills
            # this in still sends something signed by a real person, rather
            # than a message from nobody.
            wants_voice = template.get("from_voice") == recognition.Voice.VOICE
            if wants_voice and voice["name"]:
                sender = voice["name"]
                title = voice["title"]
            else:
                sender = coach_name
                title = ""

            # Which wording, out of the several this milestone has.
            #
            # Two athletes on one squad opening the same sentence in the same
            # week is the failure this guards against: the whole value of
            # "coach noticed" is that it reads as written to you, and it
            # survives exactly as long as it takes two of them to hold their
            # phones side by side.
            kind = ("family" if self.is_family(int(athlete["org_id"]))
                    else "program")
            # `customised` rather than a truthy body: the template dict always
            # carries a body, because it falls back to the shipped default for
            # display. Reading that as "the coach wrote one wording" made the
            # pool one deep and sent an entire squad the same sentence, which
            # is the exact failure this whole mechanism exists to prevent.
            own = (recognition.variants(template.get("body", ""))
                   if template.get("customised") else ())
            pool = own or milestone.pool(kind)

            chosen, collision = recognition.pick_variant(
                pool_size=len(pool),
                athlete_id=athlete_id,
                used_by_athlete=self._variants_used_by(athlete_id, key),
                used_recently=self._variants_used_recently(
                    int(athlete["org_id"]), milestone.key),
            )
            chosen_body = pool[chosen]

            # A translated program takes the translation over the variety.
            # Reading a message in your own language matters more than reading
            # a different one from your team-mate, and only the first wording
            # of each milestone is translated so far. A Spanish-reading squad
            # therefore gets one wording until somebody writes more, which is
            # what the coach view's count is for.
            if not own:
                translated = milestone.body_for(kind, self.locale_for(athlete_id))
                if translated != milestone.pool(kind)[0]:
                    chosen_body = translated

            # The athlete's language, because the message is written to them.
            # A guardian gets this copy as sent rather than a re-translation:
            # showing a parent different words from the ones their child read
            # would make one message look like two.
            body = recognition.render(
                chosen_body,
                first_name=first_name, streak=streak.current,
                coach=sender, team=team,
            )
            made = notifications.enqueue(
                self.conn,
                athlete_id,
                notifications.Kind.RECOGNITION,
                f"{sender} noticed" if not title else f"{sender}, {title}",
                body,
                link="/",
                dedupe_key=f"recognition:{key}",
                from_name=sender,
                variant=chosen,
            )
            if made:
                sent.append(milestone.key)
                if collision:
                    log.info(
                        "recognition wording repeated (%s) for athlete %s on %s: "
                        "the pool has %d wordings",
                        collision, athlete_id, milestone.key, len(pool),
                    )
        return sent

    def _variants_used_by(self, athlete_id: int, dedupe_stem: str) -> set[int]:
        """Wordings this athlete has already had for this milestone.

        Keyed on the milestone rather than the run, so an athlete who builds a
        ten-day streak twice in a season is congratulated twice and never in
        the same words.
        """
        stem = dedupe_stem.split(":")[0]
        rows = self.conn.execute(
            "SELECT variant FROM notifications "
            "WHERE about_athlete_id = ? AND kind = ? AND is_copy = 0 "
            "AND variant IS NOT NULL AND dedupe_key LIKE ?",
            (athlete_id, notifications.Kind.RECOGNITION, f"recognition:{stem}%"),
        ).fetchall()
        return {int(r["variant"]) for r in rows}

    def _variants_used_recently(self, org_id: int, milestone_key: str) -> set[int]:
        """Wordings anybody in this program has had inside the window.

        The window is what makes two families comparing notes at a tournament
        find two different messages rather than one.
        """
        cutoff = (_now() - timedelta(days=recognition.WINDOW_DAYS)).isoformat(
            timespec="seconds")
        rows = self.conn.execute(
            "SELECT n.variant FROM notifications n "
            "JOIN users u ON u.id = n.about_athlete_id "
            "WHERE u.org_id = ? AND n.kind = ? AND n.is_copy = 0 "
            "AND n.variant IS NOT NULL AND n.created_at >= ? "
            "AND n.dedupe_key LIKE ?",
            (org_id, notifications.Kind.RECOGNITION, cutoff,
             f"recognition:{milestone_key}%"),
        ).fetchall()
        return {int(r["variant"]) for r in rows}

    # ------------------------------------------------------------------
    # Clips an athlete chooses to send a coach
    # ------------------------------------------------------------------

    #: Bounded hard. This is a child's video in a database, so it is a short
    #: clip or it is nothing.
    MAX_CLIP_BYTES = 12 * 1024 * 1024
    CLIP_RETENTION_DAYS = 30

    def _may_share_video(self, athlete_id: int) -> bool:
        return bool(guardians_mod.current_consents(self.conn, athlete_id).get(
            guardians_mod.Scope.COACH_VIDEO, False
        ))

    def share_clip(
        self,
        athlete_id: int,
        blob: bytes,
        *,
        session_id: int | None = None,
        drill_key: str = "",
        mime: str = "video/webm",
        note: str = "",
    ) -> dict[str, Any]:
        """Send one clip to the coaching staff.

        Two gates, both required and both checked here rather than in the
        client: a guardian has turned the consent on, and the athlete has
        picked this clip. There is deliberately no path that uploads a
        recording because a session happened.
        """
        if not self._may_share_video(athlete_id):
            raise StoreError(
                "A parent or guardian has to turn on coach video in their "
                "portal before a clip can be sent."
            )
        if not blob:
            raise StoreError("that clip is empty")
        if len(blob) > self.MAX_CLIP_BYTES:
            raise StoreError(
                f"that clip is too big, so keep it under "
                f"{self.MAX_CLIP_BYTES // (1024 * 1024)}MB"
            )
        if mime not in ("video/webm", "video/mp4"):
            raise StoreError(f"unsupported clip format: {mime!r}")

        now = _now()
        expires = now + timedelta(days=self.CLIP_RETENTION_DAYS)
        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO shared_clips(athlete_id, session_id, drill_key, mime, "
                "bytes, size_bytes, note, shared_at, expires_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (athlete_id, session_id, drill_key, mime, blob, len(blob),
                 note.strip()[:400], _iso(now), _iso(expires)),
            )
        return self.shared_clip(int(cur.lastrowid), with_bytes=False)

    def shared_clip(self, clip_id: int, with_bytes: bool = False) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM shared_clips WHERE id = ?", (clip_id,)
        ).fetchone()
        if row is None:
            raise StoreError("no clip with that id")
        out = {
            "id": int(row["id"]),
            "athlete_id": int(row["athlete_id"]),
            "session_id": row["session_id"],
            "drill_key": row["drill_key"],
            "mime": row["mime"],
            "size_bytes": int(row["size_bytes"]),
            "note": row["note"],
            "shared_at": row["shared_at"],
            "expires_at": row["expires_at"],
            "views": [
                dict(v) for v in self.conn.execute(
                    "SELECT viewer_name, viewed_at FROM shared_clip_views "
                    "WHERE clip_id = ? ORDER BY id",
                    (clip_id,),
                )
            ],
        }
        if with_bytes:
            out["bytes"] = row["bytes"]
        return out

    def shared_clips_for_athlete(self, athlete_id: int) -> list[dict[str, Any]]:
        """Video clips this athlete sent a coach.

        Named `shared_` because `clips_for_athlete` is film study's, and the
        first version of this shadowed it -- which broke the film shortlist
        silently rather than loudly, since both take an athlete and return
        clips.
        """
        return [
            self.shared_clip(int(r["id"]))
            for r in self.conn.execute(
                "SELECT id FROM shared_clips WHERE athlete_id = ? ORDER BY id DESC",
                (athlete_id,),
            )
        ]

    def shared_clips_for_org(
        self, org_id: int, athlete_ids: list[int]
    ) -> list[dict[str, Any]]:
        if not athlete_ids:
            return []
        marks = ",".join("?" for _ in athlete_ids)
        return [
            {**self.shared_clip(int(r["id"])), "display_name": r["display_name"]}
            for r in self.conn.execute(
                f"SELECT c.id, u.display_name FROM shared_clips c "
                f"JOIN users u ON u.id = c.athlete_id "
                f"WHERE c.athlete_id IN ({marks}) ORDER BY c.id DESC",
                athlete_ids,
            )
        ]

    def record_clip_view(self, clip_id: int, viewer_id: int, viewer_name: str) -> None:
        """Log that a coach watched it.

        Not optional and not sampled. A child's video being watched is exactly
        the kind of thing a parent may want to ask about later, and an audit
        trail that only sometimes records is not one.
        """
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO shared_clip_views(clip_id, viewer_id, viewer_name, viewed_at) "
                "VALUES (?,?,?,?)",
                (clip_id, viewer_id, viewer_name, _iso(_now())),
            )

    def delete_shared_clip(self, clip_id: int, athlete_id: int | None = None) -> bool:
        sql = "DELETE FROM shared_clips WHERE id = ?"
        params: list[Any] = [clip_id]
        if athlete_id is not None:
            sql += " AND athlete_id = ?"
            params.append(athlete_id)
        with transaction(self.conn) as conn:
            return bool(conn.execute(sql, params).rowcount)

    def revoke_shared_clips(self, athlete_id: int) -> int:
        """Delete everything shared for this athlete, now.

        Called the moment a guardian turns the consent off. Withdrawing
        permission has to mean the video is gone, not that it stops being
        shown -- anything less makes the consent a preference rather than a
        permission.
        """
        with transaction(self.conn) as conn:
            return conn.execute(
                "DELETE FROM shared_clips WHERE athlete_id = ?", (athlete_id,)
            ).rowcount

    def drill_log(self, athlete_id: int, days: int = 30) -> dict[str, Any]:
        """Every drill this athlete has done, for a parent or a coach.

        One shape used by both, so a parent is never shown a thinner version
        of their own child's training than the coach sees.
        """
        start = (clock.today() - timedelta(days=days - 1)).isoformat()
        rows = self.conn.execute(
            "SELECT id, drill_key, status, reps_total, reps_left, reps_right, "
            "  COALESCE(reps_seen, reps_total) AS reps_seen, "
            "  hold_ms, duration_ms, quality_score, xp_awarded, integrity_notes, self_reported, "
            "  local_day(COALESCE(completed_at, submitted_at)) AS day "
            "FROM sessions WHERE athlete_id = ? AND status != 'open' "
            "AND local_day(COALESCE(completed_at, submitted_at)) >= ? "
            "ORDER BY id DESC",
            (athlete_id, start),
        ).fetchall()

        sessions, by_drill = [], {}
        for row in rows:
            drill = DRILLS_BY_KEY.get(row["drill_key"])
            entry = {
                "session_id": int(row["id"]),
                "drill_key": row["drill_key"],
                "drill": drill.name if drill else row["drill_key"],
                "sport": drill.sport if drill else "",
                "category": drill.category.value if drill else "",
                "day": row["day"],
                "status": row["status"],
                "self_reported": bool(row["self_reported"]),
                "reps": int(row["reps_total"] or 0),
                # What the camera counted, when the day's rep cap held some
                # back. A coach or parent should see the work was done even
                # though it did not all count.
                "reps_seen": int(row["reps_seen"] or 0),
                "left": int(row["reps_left"] or 0),
                "right": int(row["reps_right"] or 0),
                # What kind of number this drill produces, so a screen can say it in the right words: a movement
                # drill is "moving 30s of 1m 19s", a plank is "held 30s", and neither has reps to show.
                "measure": ("moving" if drill and drill.signal.kind is SignalKind.FOOTWORK_MOTION
                            else "hold" if drill and drill.metric is Metric.HOLD_SECONDS else "reps"),
                "sides": bool(drill and drill.tracks_handedness),
                "one_hand": bool(drill and drill.key in SINGLE_HAND_DRILLS),
                "hold_s": round(int(row["hold_ms"] or 0) / 1000),
                "duration_s": round(int(row["duration_ms"] or 0) / 1000),
                "minutes": round(int(row["duration_ms"] or 0) / 60000, 1),
                "quality": row["quality_score"],
                "xp": int(row["xp_awarded"] or 0),
                "notes": json.loads(row["integrity_notes"] or "[]"),
            }
            sessions.append(entry)
            bucket = by_drill.setdefault(row["drill_key"], {
                "drill_key": row["drill_key"],
                "drill": entry["drill"], "sport": entry["sport"],
                "sessions": 0, "reps": 0, "minutes": 0.0, "held": 0,
            })
            bucket["sessions"] += 1
            if row["status"] == "counted":
                bucket["reps"] += entry["reps"]
                bucket["minutes"] += entry["minutes"]
            else:
                bucket["held"] += 1

        for bucket in by_drill.values():
            bucket["minutes"] = round(bucket["minutes"], 1)
        counted = [s for s in sessions if s["status"] == "counted"]
        return {
            "days": days,
            "sessions": sessions[:200],
            "by_drill": sorted(by_drill.values(), key=lambda d: -d["sessions"]),
            "totals": {
                "sessions": len(counted),
                "reps": sum(s["reps"] for s in counted),
                "minutes": round(sum(s["minutes"] for s in counted), 1),
                "days_trained": len({s["day"] for s in counted}),
                "held": sum(1 for s in sessions if s["status"] != "counted"),
            },
        }

    # ------------------------------------------------------------------
    # Families running it themselves
    # ------------------------------------------------------------------

    #: A family is a program with one household in it. Building it that way
    #: rather than as a parallel account type means every feature written for
    #: a club -- assignments, budgets, recognition, wellness, the lot --
    #: works for a family on the day it ships, with no second code path to
    #: keep in step.
    FAMILY_KIND = "family"

    def create_family(
        self, family_name: str, parent_name: str, email: str | None = None,
    ) -> dict[str, Any]:
        """Set up a household with no club behind it.

        The parent ends up wearing both hats: director of their own tiny
        program, and guardian of their own children. Those are genuinely
        different roles -- one sets training, the other consents to it -- and
        keeping them as two records rather than one blurred super-role is what
        keeps the consent checks meaningful even when the same person is on
        both sides of them.
        """
        name = (family_name or "").strip() or f"{parent_name.strip()} family"
        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO organizations(name, sport, kind, created_at) "
                "VALUES (?,?,?,?)",
                (name[:200], "general", self.FAMILY_KIND, _iso(_now())),
            )
            org_id = int(cur.lastrowid)

        parent = self.create_user(org_id, "director", parent_name, email=email)
        team = self.create_team(org_id, "Home")
        billing_mod.start_subscription(self.conn, org_id, "family", trial=False)
        self.conn.commit()
        return {"org_id": org_id, "parent": parent, "team": team, "kind": self.FAMILY_KIND}

    def add_family_athlete(
        self,
        org_id: int,
        parent_id: int,
        display_name: str,
        *,
        birth_year: int | None = None,
        dominant_hand: str | None = None,
        join_code: str | None = None,
    ) -> dict[str, Any]:
        """Add a child, and link the parent to them as guardian in one step.

        In a club the guardian link is an invitation a coach sends and a parent
        redeems, because the two are different people. Here they are the same
        person and a code posted to yourself is theatre -- so the link is made
        directly, with participation consent recorded as given by the parent
        who just created the account.
        """
        if not self.is_family(org_id):
            raise StoreError("that program is not a family account")

        athlete = self.create_user(
            org_id, "athlete", display_name,
            birth_year=birth_year, dominant_hand=dominant_hand,
        )
        if join_code:
            self.join_team(join_code, athlete["id"])

        # Linked directly rather than through an invite code. In a club that
        # code exists because the coach and the parent are different people
        # and the code is how one proves the other; posting a code to yourself
        # is theatre.
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO guardians(guardian_id, athlete_id, "
                "relationship, linked_at) VALUES (?,?,?,?)",
                (parent_id, athlete["id"], "parent", _iso(_now())),
            )
        guardians_mod.set_consent(
            self.conn, athlete["id"], parent_id,
            guardians_mod.Scope.PARTICIPATION, True, method="family_account",
        )
        return athlete

    def family_board(self, org_id: int) -> dict[str, Any]:
        """The household board: each child against their own recent self."""
        row = self.conn.execute(
            "SELECT sibling_compare FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return family.household(
            self.conn, org_id,
            compare_siblings=bool(row["sibling_compare"]) if row else False,
        ).to_dict()

    def set_sibling_compare(self, org_id: int, on: bool) -> dict[str, Any]:
        if not self.is_family(org_id):
            raise StoreError("side-by-side is a family setting")
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE organizations SET sibling_compare = ? WHERE id = ?",
                (1 if on else 0, org_id),
            )
        return {"compare_siblings": on}

    def is_family(self, org_id: int) -> bool:
        row = self.conn.execute(
            "SELECT kind FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return bool(row and row["kind"] == self.FAMILY_KIND)

    # ------------------------------------------------------------------
    # Athletes the camera was not built for
    # ------------------------------------------------------------------

    def adaptive_profile(self, athlete_id: int) -> "adaptive.Profile":
        return adaptive.get(self.conn, athlete_id)

    def set_adaptive_profile(
        self,
        athlete_id: int,
        accommodations: list[str],
        *,
        set_by: int | None = None,
        set_by_name: str = "",
        note: str = "",
    ) -> "adaptive.Profile":
        return adaptive.set_profile(
            self.conn, athlete_id, accommodations,
            set_by=set_by, set_by_name=set_by_name, note=note,
        )

    def log_training(
        self,
        athlete_id: int,
        *,
        minutes: int,
        activity: str = "run",
        day: date | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Record training the camera will never see.

        Unverifiable, and admissible anyway because of what it is wired to.
        **A logged session earns nothing.** No XP, no streak, no leaderboard,
        no badge, no session row. It reaches the load model and stops there,
        and the load model only ever produces cautions.

        That is the whole integrity argument, and it is worth stating in one
        line: there is no direction in which lying about this pays. Inflate it
        and the app tells you to rest; hide it and the app stays quiet when it
        should not. Everywhere else in this product an unverified number would
        be a way around the integrity layer, because everywhere else numbers
        buy something.

        `activity` is closed rather than free text. A run and a swim cost
        different things per minute -- one loads bone and the other loads a
        shoulder -- and an activity nobody has picked a rate for would be
        accepted and then contribute nothing, which is the worst of both.

        One row per day per activity, replaced rather than added to. Somebody
        correcting yesterday's entry is the common case; two rows for one
        session would count it twice.
        """
        if activity not in load_mod.LOGGED_ACTIVITIES:
            raise StoreError(
                f"unknown activity: {activity!r} "
                f"(expected one of {', '.join(load_mod.LOGGED_ACTIVITIES)})"
            )
        if minutes <= 0 or minutes > 600:
            raise StoreError("minutes must be between 1 and 600")
        day = day or clock.today()
        if day > clock.today():
            raise StoreError("cannot log training in the future")
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO training_log"
                "  (athlete_id, day, activity, minutes, note, created_at) "
                "VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(athlete_id, day, activity) DO UPDATE SET "
                "  minutes = excluded.minutes, note = excluded.note, "
                "  created_at = excluded.created_at",
                (athlete_id, day.isoformat(), activity, int(minutes),
                 note.strip()[:200], _iso(_now())),
            )
        return {
            "day": day.isoformat(),
            "activity": activity,
            "minutes": int(minutes),
            "xp_awarded": 0,
            "counts_toward": "training load only",
        }

    def log_run(
        self,
        athlete_id: int,
        *,
        minutes: int,
        day: date | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Log a run. Thin alias over `log_training`, kept because running was
        the first activity the log existed for and reads better at call sites
        that only ever mean one thing."""
        return self.log_training(
            athlete_id, minutes=minutes, activity="run", day=day, note=note,
        )

    def training_log(
        self, athlete_id: int, days: int = 28, activity: str | None = None
    ) -> list[dict[str, Any]]:
        """What the athlete has logged, most recent first."""
        since = (clock.today() - timedelta(days=days)).isoformat()
        sql = ("SELECT day, activity, minutes, note FROM training_log "
               "WHERE athlete_id = ? AND day >= ?")
        args: list[Any] = [athlete_id, since]
        if activity:
            sql += " AND activity = ?"
            args.append(activity)
        return [
            {"day": r["day"], "activity": r["activity"],
             "minutes": int(r["minutes"]), "note": r["note"]}
            for r in self.conn.execute(sql + " ORDER BY day DESC, activity", args)
        ]

    def run_log(self, athlete_id: int, days: int = 28) -> list[dict[str, Any]]:
        """Runs only, without the activity column. See `training_log`."""
        return [
            {"day": r["day"], "minutes": r["minutes"], "note": r["note"]}
            for r in self.training_log(athlete_id, days, activity="run")
        ]

    def log_self_reported(
        self,
        athlete_id: int,
        drill_key: str,
        *,
        minutes: int,
        reps: int = 0,
        note: str = "",
        day: date | None = None,
    ) -> dict[str, Any]:
        """Record work the camera could not count, in the athlete's own words.

        Open to every athlete: the camera misses real work (a bad angle, a
        drill it cannot see, a phone that died) and an athlete should be able
        to say so. What keeps it honest is what it is allowed to do, not who is
        allowed to use it:

        * Marked `self_reported` for ever, and shown to the coach and parent as
          "logged by athlete".
        * It counts for turning up -- streaks, participation, the squad goal --
          and is kept out of every rank, personal best and measured statistic,
          because nobody measured it.
        * Only the first one of a day earns the small flat XP, and at most
          MAX_LOGGED_PER_DAY are accepted, so typing more earns nothing more.
        """
        if drill_key not in DRILLS_BY_KEY:
            raise StoreError(f"unknown drill: {drill_key!r}")
        if minutes <= 0 or minutes > 240:
            raise StoreError("minutes must be between 1 and 240")

        day = day or clock.today()
        stamp = f"{day.isoformat()}T12:00:00+00:00"
        already = int(self.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE athlete_id = ? AND self_reported = 1 "
            "AND local_day(completed_at) = ?", (athlete_id, day.isoformat())).fetchone()[0])
        if already >= MAX_LOGGED_PER_DAY:
            raise StoreError(
                f"that is {MAX_LOGGED_PER_DAY} things logged today already; the rest can wait until tomorrow")
        with transaction(self.conn) as conn:
            cur = conn.execute(
                "INSERT INTO sessions(athlete_id, drill_key, nonce, started_at, "
                "  submitted_at, completed_at, duration_ms, reps_total, status, "
                "  integrity_score, integrity_notes, self_reported) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,1)",
                (athlete_id, drill_key, f"self-{new_nonce()}", stamp, stamp, stamp,
                 minutes * 60_000, max(0, reps), "counted", 1.0,
                 json.dumps([
                     "Logged by the athlete because the camera could not count "
                     "this work." + (f" Note: {note.strip()[:200]}" if note.strip() else "")
                 ])),
            )
            session_id = int(cur.lastrowid)

        # XP on the same footing as any other session of that length, because
        # the point of the streak is turning up and they turned up.
        awarded = self._award_self_reported(
            athlete_id, session_id, drill_key, day, first_of_day=already == 0)
        self._count_in_linked(session_id)
        return {
            "session_id": session_id,
            "day": day.isoformat(),
            "minutes": minutes,
            "xp_awarded": awarded,
            "self_reported": True,
        }

    def _award_self_reported(
        self, athlete_id: int, session_id: int, drill_key: str, day: date,
        first_of_day: bool = True,
    ) -> int:
        """A flat, modest award. Deliberately not scaled by the reps claimed.

        Scaling it would put a number nobody measured on the same footing as
        one the app counted, and would hand exactly the wrong incentive to the
        one path here that is not verified.
        """
        if not first_of_day:
            return 0                      # the day's turning up is already counted
        award = CONFIG.scoring.streak_min_xp
        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO xp_ledger(athlete_id, session_id, amount, reason, "
                "day, created_at) VALUES (?,?,?,?,?,?)",
                (athlete_id, session_id, award,
                 f"{DRILLS_BY_KEY[drill_key].name} (logged by athlete)",
                 day.isoformat(), _iso(_now())),
            )
            conn.execute(
                "UPDATE sessions SET xp_awarded = ? WHERE id = ?",
                (award, session_id),
            )
        return award

    # ------------------------------------------------------------------
    # Language
    # ------------------------------------------------------------------

    def locale_for(self, user_id: int) -> str:
        """One person's language. Per person, never per program.

        A Spanish-speaking household inside an English-speaking club is the
        common case rather than the edge one.
        """
        row = self.conn.execute(
            "SELECT locale FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        return i18n.normalize(row["locale"] if row else None)

    def set_locale(self, user_id: int, locale: str) -> str:
        chosen = i18n.normalize(locale)
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE users SET locale = ? WHERE id = ?", (chosen, user_id)
            )
        return chosen

    # ------------------------------------------------------------------
    # Keeping a roster in step with wherever it lives
    # ------------------------------------------------------------------

    def delete_team(self, org_id: int, team_id: int) -> dict[str, Any]:
        """Remove a team that has no athletes on it.

        For the director who typed the wrong name or made it twice. A team
        with athletes is refused: deleting it would cascade away their
        memberships and the record of which squad they trained on, and a
        mistake there is fixed by moving the kids, not removing the team.
        Coaches assigned to it are simply unassigned; the roster link and
        team-drill choices go with it.
        """
        row = self.conn.execute(
            "SELECT id, name, (SELECT COUNT(*) FROM team_members tm WHERE tm.team_id = t.id) AS n "
            "FROM teams t WHERE id = ? AND org_id = ?", (team_id, org_id)).fetchone()
        if row is None:
            raise StoreError("no such team")
        if int(row["n"]) > 0:
            raise StoreError(
                f"{row['name']} has {row['n']} athlete{'s' if row['n'] != 1 else ''} on it; "
                "move them to another team first")
        with transaction(self.conn) as c:
            c.execute("DELETE FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id))
        return {"deleted": True, "team_id": team_id, "name": row["name"]}

    # ----------------------------------------------------------- TeamSnap

    def set_teamsnap(self, org_id: int, token: str, user_label: str) -> None:
        """The program's TeamSnap connection: one token for the organisation,
        obtained by the director's consent. Blank token = disconnected."""
        with transaction(self.conn) as c:
            c.execute(
                "UPDATE organizations SET teamsnap_token = ?, teamsnap_user = ?, "
                "teamsnap_connected_at = ? WHERE id = ?",
                (token, user_label if token else "", _iso(_now()) if token else "", org_id),
            )

    def teamsnap_token(self, org_id: int) -> str:
        row = self.conn.execute(
            "SELECT COALESCE(teamsnap_token, '') AS t FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return row["t"] if row else ""

    def teamsnap_status(self, org_id: int) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT COALESCE(teamsnap_token, '') AS t, COALESCE(teamsnap_user, '') AS u, "
            "COALESCE(teamsnap_connected_at, '') AS at FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return {"connected": bool(row and row["t"]), "user": row["u"] if row else "",
                "connected_at": row["at"] if row else ""}

    def link_roster(
        self,
        org_id: int,
        team_id: int,
        provider: str,
        token: str,
        remote_ref: str,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        """Wire a team up to its roster source.

        Auto-sync starts off. A coach sees one dry run first and agrees with
        it before anything is allowed to write -- a sync that starts changing
        a roster the moment it is connected is a sync nobody trusts, and the
        first run is exactly when a wrong team id shows up.
        """
        if provider not in roster_sync.BY_KEY:
            raise StoreError(f"unknown roster provider: {provider!r}")
        if not remote_ref.strip():
            raise StoreError(
                f"{roster_sync.BY_KEY[provider].team_field} is required"
            )
        team = self.conn.execute(
            "SELECT id FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)
        ).fetchone()
        if team is None:
            raise StoreError("no such team in this program")

        with transaction(self.conn) as conn:
            conn.execute(
                "INSERT INTO roster_links(org_id, team_id, provider, token, "
                "remote_ref, created_by, created_at) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(team_id, provider) DO UPDATE SET "
                "token = excluded.token, remote_ref = excluded.remote_ref",
                (org_id, team_id, provider, token.strip(), remote_ref.strip(),
                 actor_id, _iso(_now())),
            )
        return self.roster_link(team_id, provider)

    def roster_link(self, team_id: int, provider: str) -> dict[str, Any]:
        """One link, without its token. The token never comes back out."""
        row = self.conn.execute(
            "SELECT id, org_id, team_id, provider, remote_ref, auto_sync, "
            "  last_run_at, last_result, token != '' AS has_token "
            "FROM roster_links WHERE team_id = ? AND provider = ?",
            (team_id, provider),
        ).fetchone()
        if row is None:
            raise StoreError("that team is not linked to that provider")
        spec = roster_sync.BY_KEY[row["provider"]]
        return {
            "id": int(row["id"]),
            "team_id": int(row["team_id"]),
            "provider": row["provider"],
            "label": spec.label,
            "remote_ref": row["remote_ref"],
            "auto_sync": bool(row["auto_sync"]),
            "has_token": bool(row["has_token"]),
            "last_run_at": row["last_run_at"],
            "last_result": json.loads(row["last_result"]) if row["last_result"] else None,
            "verified": spec.verified,
            "note": spec.note,
        }

    def roster_links(self, org_id: int) -> list[dict[str, Any]]:
        return [
            {**self.roster_link(int(r["team_id"]), r["provider"]), "team_name": r["name"]}
            for r in self.conn.execute(
                "SELECT rl.team_id, rl.provider, t.name FROM roster_links rl "
                "JOIN teams t ON t.id = rl.team_id WHERE rl.org_id = ? ORDER BY t.name",
                (org_id,),
            )
        ]

    def unlink_roster(self, org_id: int, team_id: int, provider: str) -> bool:
        with transaction(self.conn) as conn:
            return bool(conn.execute(
                "DELETE FROM roster_links WHERE org_id = ? AND team_id = ? "
                "AND provider = ?",
                (org_id, team_id, provider),
            ).rowcount)

    def set_roster_auto_sync(self, org_id: int, team_id: int, provider: str, on: bool):
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE roster_links SET auto_sync = ? WHERE org_id = ? "
                "AND team_id = ? AND provider = ?",
                (1 if on else 0, org_id, team_id, provider),
            )
        return self.roster_link(team_id, provider)

    def sync_roster(
        self,
        org_id: int,
        team_id: int,
        provider: str,
        dry_run: bool = True,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        """Fetch, compare, and -- unless this is a dry run -- apply.

        Departures are counted and reported but never applied. Somebody
        vanishing from a remote roster is the one event continuous sync adds
        that a one-off import never had, and the tempting thing to do with it
        is delete.
        """
        row = self.conn.execute(
            "SELECT token, remote_ref FROM roster_links WHERE org_id = ? "
            "AND team_id = ? AND provider = ?",
            (org_id, team_id, provider),
        ).fetchone()
        if row is None:
            raise StoreError("that team is not linked to that provider")

        spec = roster_sync.BY_KEY[provider]
        result = roster_sync.SyncResult(provider=provider, dry_run=dry_run)
        try:
            rows = spec.fetch(row["token"], row["remote_ref"])
        except roster_sync.SyncError as exc:
            result.error = str(exc)
            self._record_sync(team_id, provider, result)
            return result.to_dict()

        result.fetched = len(rows)
        if not rows:
            result.error = (
                "They returned an empty roster. Nothing has been changed, and "
                "that is almost always a wrong team id rather than an empty team."
            )
            self._record_sync(team_id, provider, result)
            return result.to_dict()

        plan = self.resolve_import(org_id, roster_mod.parse(roster_sync.rows_to_csv(rows)))
        result.created = len(plan.creates)
        result.updated = len(plan.updates)
        result.unchanged = max(0, len(plan.athletes) - result.created - result.updated)
        result.warnings = [
            w for a in plan.athletes for w in a.warnings
        ][:10]

        seen = {roster_mod.match_key(a.display_name) for a in plan.athletes if a.ok}
        result.departures = roster_sync.find_departures(self.conn, team_id, seen)

        on_roster = self.conn.execute(
            "SELECT COUNT(*) AS n FROM team_members tm JOIN users u ON u.id = tm.user_id "
            "WHERE tm.team_id = ? AND u.role = 'athlete' AND u.active = 1",
            (team_id,),
        ).fetchone()["n"]
        # A wrong team id and a mass exodus look identical from here, and only
        # one of them is plausible. Refusing is recoverable; applying is not.
        if on_roster and len(result.departures) / on_roster > roster_sync.DEPARTURE_ALARM:
            result.error = (
                f"{len(result.departures)} of {on_roster} athletes are missing "
                "from their roster. That is more likely a wrong team id than a "
                "real change, so nothing has been applied."
            )
            self._record_sync(team_id, provider, result)
            return result.to_dict()

        if not dry_run:
            self.apply_import(org_id, team_id, plan, actor_id or 0)

        self._record_sync(team_id, provider, result)
        return result.to_dict()

    def _record_sync(self, team_id: int, provider: str, result) -> None:
        with transaction(self.conn) as conn:
            conn.execute(
                "UPDATE roster_links SET last_run_at = ?, last_result = ? "
                "WHERE team_id = ? AND provider = ?",
                (_iso(_now()), json.dumps(result.to_dict()), team_id, provider),
            )

    def due_roster_syncs(self, older_than_hours: int = 12) -> list[tuple[int, int, str]]:
        """Links with auto-sync on that have not run recently."""
        cutoff = _iso(_now() - timedelta(hours=older_than_hours))
        return [
            (int(r["org_id"]), int(r["team_id"]), r["provider"])
            for r in self.conn.execute(
                "SELECT org_id, team_id, provider FROM roster_links "
                "WHERE auto_sync = 1 AND (last_run_at IS NULL OR last_run_at < ?)",
                (cutoff,),
            )
        ]

    # ------------------------------------------------------------------
    # Org / team / user setup
    # ------------------------------------------------------------------

    def create_org(self, name: str, sport: str = "lacrosse", *, terms_accepted: bool = False) -> int:
        with transaction(self.conn) as c:
            cur = c.execute(
                "INSERT INTO organizations(name, sport, created_at, terms_accepted_at, terms_version, "
                "showcase_ok) VALUES (?,?,?,?,?,?)",
                (name, sport, _iso(_now()),
                 _iso(_now()) if terms_accepted else None,
                 self.TERMS_VERSION if terms_accepted else None,
                 1 if terms_accepted else 0),
            )
        org_id = int(cur.lastrowid)
        # New programs go straight on the club plan: fifty cents per rostered
        # athlete per day of the season the director sets. No trial clock
        # and no seat tiers -- the invoice is zero until the dates are set
        # and then it is exactly athletes x days x $0.50.
        billing_mod.start_subscription(
            self.conn, org_id, billing_mod.SIGNUP_PLAN, trial=False, actor="signup"
        )
        return org_id

    def create_team(
        self, org_id: int, name: str, season: str = "", *, age_group: str = "",
        daily_wall_ball: int = 0, daily_shots: int = 0,
    ) -> dict[str, Any]:
        billing_mod.check_can_add_team(self.conn, org_id)
        # Retry on the astronomically unlikely join-code collision rather than
        # surfacing a UNIQUE constraint error to a coach mid-setup.
        for _ in range(10):
            code = new_join_code()
            try:
                with transaction(self.conn) as c:
                    cur = c.execute(
                        "INSERT INTO teams(org_id, name, season, age_group, join_code, "
                        "created_at, daily_wall_ball, daily_shots) VALUES (?,?,?,?,?,?,?,?)",
                        (org_id, name, season, age_group.strip(), code, _iso(_now()),
                         max(0, int(daily_wall_ball or 0)), max(0, int(daily_shots or 0))),
                    )
                return {
                    "id": int(cur.lastrowid),
                    "name": name,
                    "age_group": age_group.strip(),
                    "join_code": code,
                    "daily_wall_ball": max(0, int(daily_wall_ball or 0)),
                    "daily_shots": max(0, int(daily_shots or 0)),
                }
            except sqlite3.IntegrityError:
                continue
        raise StoreError("could not allocate a unique join code")

    def create_user(
        self,
        org_id: int,
        role: str,
        display_name: str,
        *,
        email: str | None = None,
        birth_year: int | None = None,
        dominant_hand: str | None = None,
        guardian_consent: bool = False,
    ) -> dict[str, Any]:
        """Create a user and return their one-time API token.

        The token is shown exactly once. Only its hash is stored, so a lost
        token is reissued, never recovered.
        """
        if role not in ("athlete", "coach", "director"):
            raise StoreError(f"invalid role: {role!r}")
        if dominant_hand not in (None, "left", "right"):
            raise StoreError(f"invalid dominant_hand: {dominant_hand!r}")

        # Growth is what billing gates. Guardians are free -- charging a club
        # per parent would price out exactly the involvement the product needs.
        if role == "athlete":
            billing_mod.check_can_add_athletes(self.conn, org_id, 1)
        elif role in ("coach", "director"):
            billing_mod.check_can_add_staff(self.conn, org_id)

        consent_at = _iso(_now()) if guardian_consent else None
        # A sign-in code is one letter and five digits, which is 2.4 million
        # codes -- deliberately short, because a twelve-year-old has to type it
        # off a slip of paper. Short enough that collisions are not theoretical:
        # across a 600-athlete club the birthday odds of two codes landing on
        # the same value are better than one in ten, and the club meets it as a
        # failed import halfway through onboarding. Retry the way create_team
        # already does rather than lengthening a code a child has to read.
        for _ in range(10):
            token = fresh_token(self.conn)
            try:
                with transaction(self.conn) as c:
                    cur = c.execute(
                        "INSERT INTO users(org_id, role, display_name, email, birth_year, "
                        "guardian_consent_at, dominant_hand, token_hash, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            org_id, role, display_name, email, birth_year,
                            consent_at, dominant_hand, hash_token(token), _iso(_now()),
                        ),
                    )
                    user_id = int(cur.lastrowid)
                    c.execute(
                        "INSERT OR REPLACE INTO memberships(user_id, org_id, role, created_at, active) "
                        "VALUES (?,?,?,?,1)",
                        (user_id, org_id, role, _iso(_now())),
                    )
                break
            except sqlite3.IntegrityError as exc:
                # Only a code clash is retryable. Anything else -- a bad org_id,
                # a duplicate email -- is a real error and must not be masked by
                # nine more attempts at the same broken insert.
                if "token_hash" not in str(exc):
                    raise
        else:
            raise StoreError("could not allocate a unique sign-in code")
        return {"id": user_id, "token": token, "display_name": display_name}

    def join_team(self, join_code: str, user_id: int, jersey: str = "", position: str = "") -> int:
        row = self.conn.execute(
            "SELECT id, org_id FROM teams WHERE join_code = ?", (join_code.upper().strip(),)
        ).fetchone()
        if row is None:
            raise StoreError("no team matches that join code")
        user = self.conn.execute(
            "SELECT org_id FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if user is None:
            raise StoreError("unknown user")
        if user["org_id"] != row["org_id"]:
            raise StoreError("that team belongs to a different program")
        with transaction(self.conn) as c:
            c.execute(
                "INSERT OR REPLACE INTO team_members(team_id, user_id, jersey, position, joined_at) "
                "VALUES (?,?,?,?,?)",
                (row["id"], user_id, jersey, position, _iso(_now())),
            )
        return int(row["id"])

    def authenticate(self, token: str, org_id: int | None = None) -> Principal:
        """Resolve a token to a caller acting in one program.

        A person may hold roles in several programs -- a school coach who also
        runs a club side is one human with two jobs -- so the active program is
        chosen per request, defaulting to their home org.
        """
        row = self.conn.execute(
            "SELECT id, org_id, role, display_name, dominant_hand FROM users "
            "WHERE token_hash = ? AND active = 1",
            (hash_token(token),),
        ).fetchone()
        if row is not None:
            # A real code that has stopped being a way in: unused for ninety days, or the code of a coach or
            # director who has since made a password (offdays/signin_life.py).
            reason = signin_life.refusal(self.conn, int(row["id"]))
            if reason:
                raise StoreError(reason)
        if row is None:
            # Not a six-character code: it may be a session minted by an email and
            # password sign-in (any role, once they have made a login).
            uid = passwords_mod.session_user(self.conn, token) if len(token) > 12 else None
            if uid is not None:
                row = self.conn.execute(
                    "SELECT id, org_id, role, display_name, dominant_hand FROM users "
                    "WHERE id = ? AND active = 1 AND role IN ('athlete', 'coach', 'director', 'guardian')",
                    (uid,),
                ).fetchone()
        if row is None:
            raise StoreError("invalid or inactive token")

        # A season that has ended closes the door on athletes, and only on
        # athletes. Staff get in to set next season's date, and parents get
        # in because their rights -- export, erase, withdraw -- do not expire
        # with a fixture list. The link the parent sent in spring works again
        # the day a director opens the next season; nobody re-registers.
        if row["role"] == "athlete" and self.season_over(row["org_id"]):
            raise StoreError(
                "The season has ended, so sign-in is paused until your program "
                "opens the next one. Nothing is lost."
            )

        if row["role"] in ("athlete", "coach", "director", "guardian"):
            # The funnel reads this for athletes, and the director's home reads it for coaches; for everyone it is
            # what keeps a sign-in that is being used from expiring (offdays/signin_life.py). Once a day is
            # enough and keeps the sign-in path from writing on every request.
            today = clock.today().isoformat()
            self.conn.execute(
                "UPDATE users SET last_seen_at = ? WHERE id = ? "
                "AND (last_seen_at IS NULL OR local_day(last_seen_at) < ?)",
                (_iso(_now()), row["id"], today),
            )
            self.conn.commit()

        memberships = [
            Membership(org_id=m["org_id"], org_name=m["org_name"], role=m["role"])
            for m in self.conn.execute(
                "SELECT m.org_id, m.role, o.name AS org_name FROM memberships m "
                "JOIN organizations o ON o.id = m.org_id "
                "WHERE m.user_id = ? AND m.active = 1 ORDER BY o.name",
                (row["id"],),
            )
        ]
        if not memberships:
            # Predates memberships and the backfill has not run for this row.
            memberships = [Membership(row["org_id"], "", row["role"])]

        active = next((m for m in memberships if m.org_id == org_id), None) if org_id else None
        if org_id and active is None:
            raise StoreError("you do not have access to that program")
        if active is None:
            active = next(
                (m for m in memberships if m.org_id == row["org_id"]), memberships[0]
            )

        return Principal(
            id=row["id"],
            org_id=active.org_id,
            role=active.role,
            display_name=row["display_name"],
            dominant_hand=row["dominant_hand"],
            memberships=memberships,
            team_ids=self._team_scope(row["id"], active.org_id, active.role),
        )

    def season_ends_on(self, org_id: int) -> str:
        row = self.conn.execute(
            "SELECT COALESCE(season_ends_on, '') AS d FROM organizations WHERE id = ?",
            (org_id,),
        ).fetchone()
        return (row["d"] if row else "") or ""

    def season_starts_on(self, org_id: int) -> str:
        row = self.conn.execute(
            "SELECT COALESCE(season_starts_on, '') AS d FROM organizations WHERE id = ?",
            (org_id,),
        ).fetchone()
        return (row["d"] if row else "") or ""

    def season_day_count(self, org_id: int) -> int:
        """Inclusive days between the season's dates; zero if either is unset."""
        from . import billing as billing_mod
        return billing_mod.season_days(*billing_mod.season_window(self.conn, org_id))

    def season_over(self, org_id: int, today: date | None = None) -> bool:
        """Past the program's season end date. Blank means never."""
        ends = self.season_ends_on(org_id)
        if not ends:
            return False
        try:
            end = date.fromisoformat(ends)
        except ValueError:
            return False
        return (today or clock.today()) > end

    def _team_scope(self, user_id: int, org_id: int, role: str) -> list[int] | None:
        """Which teams this caller may see, or None for all of them.

        Directors see their whole program. A coach sees the teams they are
        assigned to -- because access should follow responsibility, and at a
        club with four hundred children blanket access is a safeguarding
        problem rather than a convenience.

        A coach with no assignments falls back to the whole program. That is a
        deliberate accommodation for accounts created before team assignment
        existed, not the intended end state: set OFFDAYS_STRICT_TEAM_SCOPE=1
        to make an unassigned coach see nothing instead.
        """
        if role != "coach":
            return None

        assigned = [
            r["team_id"]
            for r in self.conn.execute(
                "SELECT ts.team_id FROM team_staff ts JOIN teams t ON t.id = ts.team_id "
                "WHERE ts.user_id = ? AND t.org_id = ?",
                (user_id, org_id),
            )
        ]
        if assigned:
            return assigned
        return [] if CONFIG.strict_team_scope else None

    def assign_staff_to_team(self, user_id: int, team_id: int) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO team_staff(team_id, user_id, created_at) VALUES (?,?,?)",
            (team_id, user_id, _iso(_now())),
        )
        self.conn.commit()

    def unassign_staff_from_team(self, user_id: int, team_id: int) -> None:
        self.conn.execute(
            "DELETE FROM team_staff WHERE team_id = ? AND user_id = ?", (team_id, user_id)
        )
        self.conn.commit()

    def add_membership(self, user_id: int, org_id: int, role: str) -> None:
        """Give an existing person a role in another program."""
        if role not in ("athlete", "coach", "director", "guardian"):
            raise StoreError(f"invalid role: {role!r}")
        if role in ("coach", "director"):
            billing_mod.check_can_add_staff(self.conn, org_id)
        elif role == "athlete":
            billing_mod.check_can_add_athletes(self.conn, org_id, 1)
        self.conn.execute(
            "INSERT OR REPLACE INTO memberships(user_id, org_id, role, created_at, active) "
            "VALUES (?,?,?,?,1)",
            (user_id, org_id, role, _iso(_now())),
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Sessions
    # ------------------------------------------------------------------

    def _require_participation_consent(self, athlete_id: int) -> None:
        """Block recording when a guardian has withdrawn consent.

        Only enforced once a guardian is actually linked. Athletes onboarded
        before parent accounts existed have no consent rows, and defaulting
        those to "denied" would lock out every existing user on deploy -- so
        enforcement begins when a parent joins, which is also the point at
        which their decision is the one that counts.
        """
        row = self.conn.execute(
            "SELECT 1 FROM guardians WHERE athlete_id = ? LIMIT 1", (athlete_id,)
        ).fetchone()
        if row is None:
            return
        if not guardians_mod.has_consent(
            self.conn, athlete_id, guardians_mod.Scope.PARTICIPATION
        ):
            raise StoreError(
                "Training is paused for this account until a parent or guardian "
                "gives consent in their 0FFDAYS portal."
            )

    def start_session(self, athlete_id: int, drill_key: str) -> dict[str, Any]:
        """Open a session and hand back the nonce required to submit it."""
        if drill_key not in DRILLS_BY_KEY:
            raise StoreError(f"unknown drill: {drill_key!r}")
        self._require_participation_consent(athlete_id)
        nonce = new_nonce()
        with transaction(self.conn) as c:
            cur = c.execute(
                "INSERT INTO sessions(athlete_id, drill_key, nonce, started_at, status) "
                "VALUES (?,?,?,?,'open')",
                (athlete_id, drill_key, nonce, _iso(_now())),
            )
        return {"session_id": int(cur.lastrowid), "nonce": nonce, "drill_key": drill_key}

    def reserve_sessions(
        self, athlete_id: int, drill_key: str, count: int = 3
    ) -> list[dict[str, Any]]:
        """Pre-issue session slots so capture can start with no network.

        Athletes train in driveways and on fields with no signal. Requiring a
        round-trip before counting begins means a dead zone costs a whole
        session, which costs a streak, which costs the athlete. The client
        stocks up on slots while it has signal and spends them offline.
        """
        if drill_key not in DRILLS_BY_KEY:
            raise StoreError(f"unknown drill: {drill_key!r}")
        self._require_participation_consent(athlete_id)
        count = max(1, min(int(count), 10))

        issued = []
        with transaction(self.conn) as c:
            for _ in range(count):
                nonce = new_nonce()
                cur = c.execute(
                    "INSERT INTO sessions(athlete_id, drill_key, nonce, started_at, "
                    "status, reserved) VALUES (?,?,?,?,'open',1)",
                    (athlete_id, drill_key, nonce, _iso(_now())),
                )
                issued.append(
                    {
                        "session_id": int(cur.lastrowid),
                        "nonce": nonce,
                        "drill_key": drill_key,
                    }
                )
        return issued

    def _count_in_linked(self, session_id: int) -> None:
        """Count a counted session in every program this athlete is linked to (offdays/linked.py).

        Never lets a problem in a linked program break the athlete's own submit.
        """
        try:
            for sibling in linked_mod.mirror_session(self.conn, session_id):
                self._sync_badges(sibling)
        except Exception:  # noqa: BLE001 - the athlete's own session is already safe
            logging.getLogger(__name__).exception("counting session %s in linked programs failed", session_id)

    def _effective_day(self, completed_at: str | None) -> tuple[str, str]:
        """Resolve the day a session should be credited to.

        Prefers the device's own completion time: a session trained Sunday in a
        dead zone and synced Monday has to earn Sunday's credit, or every lost
        signal silently breaks a streak. The value is clamped -- a device clock
        set far forward would otherwise let an athlete bank XP against future
        days and dodge the daily cap.
        """
        now = _now()
        if not completed_at:
            return clock.day_of(now).isoformat(), _iso(now)

        parsed = _parse(completed_at)
        if parsed is None:
            return clock.day_of(now).isoformat(), _iso(now)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)

        # Small forward skew is ordinary clock drift; anything more is wrong.
        if parsed > now + timedelta(minutes=5):
            parsed = now
        # Beyond this the claim is unverifiable, so credit it to today.
        earliest = now - timedelta(days=OFFLINE_BACKDATE_LIMIT_DAYS)
        if parsed < earliest:
            parsed = now
        # The day is the program's calendar day, not the UTC one: 9pm on Tuesday is Tuesday.
        return clock.day_of(parsed).isoformat(), _iso(parsed)

    def submit_session(
        self,
        athlete_id: int,
        session_id: int,
        nonce: str,
        *,
        duration_ms: int,
        reps: list[dict[str, Any]],
        hold_ms: int = 0,
        mean_confidence: float = 0.0,
        client_version: str = "",
        device_label: str = "",
        completed_at: str | None = None,
        track_quality: float | None = None,
        ball_contacts: int | None = None,
        ball_travel: float | None = None,
        shot_distance_yd: float | None = None,
        shot_scene: dict[str, Any] | None = None,
        movement_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate, score, and record a completed session.

        Idempotent: resubmitting with the correct nonce returns the original
        result rather than erroring or scoring twice. An offline client that
        never saw its acknowledgement will retry, and a retry must not be
        punished.
        """
        row = self.conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise StoreError("unknown session")
        if row["athlete_id"] != athlete_id:
            raise StoreError("session belongs to a different athlete")
        # The nonce is what makes a submission single-use. Checked before the
        # status branch below so a wrong nonce can never read back a result.
        if row["nonce"] != nonce:
            raise StoreError("session nonce does not match")
        if row["status"] != "open":
            # Already scored. Hand back exactly what the first submit returned,
            # so a duplicate delivery is a no-op rather than an error the
            # athlete sees. Scoring still happened only once.
            if row["result_json"]:
                stored = json.loads(row["result_json"])
                stored["duplicate"] = True
                return stored
            raise StoreError("session has already been submitted")

        drill = get_drill(row["drill_key"])
        claim = SessionClaim(
            drill_key=drill.key,
            duration_ms=int(duration_ms),
            reps=[
                RepEvent(
                    t_ms=int(r.get("t_ms", 0)),
                    hand=str(r.get("hand", "none")),
                    confidence=float(r.get("confidence", 0.0)),
                    peak=_opt_float(r.get("peak")),
                    rom=_opt_float(r.get("rom")),
                    cycle_ms=_opt_int(r.get("cycle_ms")),
                    zone=(str(r["zone"]) if r.get("zone") else None),
                    crossed=(None if r.get("crossed") is None
                             else bool(r["crossed"])),
                    flare=_opt_float(r.get("flare")),
                    source=(str(r["source"]) if r.get("source") else None),
                    release_ms=_opt_int(r.get("release_ms")),
                )
                for r in reps
            ],
            hold_ms=int(hold_ms),
            mean_confidence=float(mean_confidence),
            client_version=client_version,
        )
        # A strong-hand set is one hand. Settled here as well as on the phone, so an older copy of the app on a phone
        # cannot store a set as part left and part right.
        claim.reps = settle_hands(claim.reps, drill)
        # Counted before this session is written, so "your first one" is
        # recognised on the session that makes it true rather than the one
        # after it.
        sessions_before = int(self.conn.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE athlete_id = ? AND status = 'counted'",
            (athlete_id,),
        ).fetchone()["n"])

        adaptive_profile = adaptive.get(self.conn, athlete_id)
        verdict = evaluate(claim, drill)
        # An unusual movement pattern scores badly on checks written around a
        # typical one. Held for a person is a conversation; rejected is a
        # child told by software that they cheated.
        verdict = adaptive.soften_verdict(verdict, adaptive_profile)

        # Ball drills carry a second verdict. The browser did the tracking, so
        # the browser is where these numbers came from, so the browser cannot
        # be trusted with them -- the same reasoning that produced the pose
        # integrity layer, applied to a payload that is much easier to fake
        # because a contact is a timestamp rather than a whole skeleton.
        ball_review = None
        if drill.ball is not None:
            ball_review = ball_mod.review(
                drill,
                [
                    {"t_ms": r.t_ms, "hand": r.hand, "speed": getattr(r, "speed", None),
                     "part": getattr(r, "part", "")}
                    for r in claim.reps
                ],
                track_quality,
                claim.duration_ms,
                ball_contacts=ball_contacts,
                ball_travel=ball_travel,
            )
            if not ball_review.ok:
                verdict.status = "review"
            # Notes are shown either way. In confirm mode "we could not see a
            # ball" is information, not an accusation, and hiding it would
            # leave an athlete wondering why nothing happened.
            verdict.notes = list(verdict.notes) + ball_review.reasons + ball_review.notes

        hand = self._dominant_hand(athlete_id)

        # Cued drills carry a third verdict. Reps and form say how much work
        # was done and how well shaped it was; neither can reach the question
        # a goalie session actually asks, which is whether the hands got to
        # the spot somebody else picked and how long they took.
        #
        # The targets are re-derived here from the nonce rather than read off
        # the payload, so the only thing the client has any say in is where it
        # claims the hands went.
        save_report = None
        if drill.is_cued:
            save_report = goalie.analyze(
                drill,
                [{"t_ms": r.t_ms, "zone": r.zone} for r in claim.reps],
                nonce=nonce,
                duration_ms=claim.duration_ms,
                top_hand=hand,
            )

        # A stance-width drill carries the one technique fault this product can
        # establish rather than infer, so it is counted and handed straight
        # back to the athlete rather than left in the rep stream.
        footwork_report = None
        if drill.signal.kind is SignalKind.STANCE_WIDTH:
            footwork_report = footwork.analyze(
                [{"crossed": r.crossed} for r in claim.reps],
            )

        # A shooting drill carries the one coaching point pose can genuinely
        # see. It knows nothing about whether anything went in, which is said
        # on the result itself rather than left to be assumed.
        shot_report = None
        if drill.signal.kind is SignalKind.SHOOTING_ARM:
            shot_report = shooting.analyze(
                [{"flare": r.flare} for r in claim.reps
                 if r.flare is not None or drill.signal.kind is SignalKind.SHOOTING_ARM],
            )

        # A hand-sweep drill carries the one thing a stick sport's off-hand
        # accounting cannot: a hockey player never switches hands, so their
        # weak side shows up as a short sweep rather than as fewer reps. It
        # comes out of `peak` and `rom`, which every rep already carries.
        sweep_report = None
        if drill.signal.kind is SignalKind.HAND_SWEEP:
            sweep_report = sweep.analyze(
                [{"peak": r.peak, "rom": r.rom} for r in claim.reps],
            )

        # A drill counted by ear has a clock good to ~10ms, which is good
        # enough to read rhythm, hand split, fade and stops off the gaps.
        # Pose-timed reps carry a frame of jitter per gap, so rhythm.analyze
        # declines them and nothing is attached. Counted, never scored.
        rhythm_report = None
        if getattr(drill, "sound", None) is not None:
            # Release is passed on only where the softer sound before a throw
            # really is a catch (SoundSpec.measures_release); elsewhere the
            # phone's figure would be a racket hit or a glove pop.
            keep_release = drill.sound.measures_release
            rhythm_report = rhythm.analyze(
                [{"t_ms": r.t_ms, "hand": r.hand, "source": r.source,
                  "release_ms": r.release_ms if keep_release else None}
                 for r in claim.reps],
                dominant_hand=hand,
            )
            if not rhythm_report.applicable:
                rhythm_report = None

        # A footwork drill reports what the camera saw of the movement: how
        # long they were moving, how often they changed direction, and how
        # much ground they covered. Counted, never scored.
        moving_report = None
        if drill.signal.kind is SignalKind.FOOTWORK_MOTION:
            moving_report = movement.summarise(movement_summary, hold_ms=hold_ms,
                                               duration_ms=duration_ms)

        # A clocked shooting drill carries an approximate speed per shot,
        # worked out here from the raw release and impact times rather than
        # taken from the phone. Counted, never scored, and never ranked.
        speed_report = None
        distance_report = None
        if drill.shot is not None:
            # The distance is worked out here from what the camera saw and
            # what the athlete set, each weighed by what it is good for; the
            # phone's own estimate is never read. The lens this athlete's
            # phone turned out to have is remembered when the camera and the
            # pace agreed, so the next session's camera reading is tighter.
            age, _ = self._age_of(athlete_id, self._effective_day(completed_at)[0])
            focal = self.conn.execute(
                "SELECT camera_focal FROM users WHERE id = ?", (athlete_id,)
            ).fetchone()["camera_focal"]
            scene = dict(shot_scene or {})
            scene["typed_yd"] = shot_distance_yd
            scene["focal"] = focal
            distance_report = distance_mod.estimate(scene, age)
            if distance_report.focal_hint is not None:
                self.conn.execute(
                    "UPDATE users SET camera_focal = ? WHERE id = ?",
                    (distance_mod.learn_focal(focal, distance_report.focal_hint), athlete_id),
                )
            speed_report = shotspeed.analyze(
                [{"release_t_ms": r.get("release_t_ms"), "impact_t_ms": r.get("impact_t_ms"),
                  "hand": r.get("hand")} for r in reps],
                distance_report.distance_yd if distance_report.distance_yd is not None
                else shot_distance_yd,
                min_distance_yd=drill.shot.min_distance_yd,
                max_distance_yd=drill.shot.max_distance_yd,
                distance=distance_report,
            )

        # Form quality reads the same rep stream the counting did, so it costs
        # nothing extra to collect and is the half of the signal a rep count
        # throws away.
        if adaptive_profile.scores_form:
            report = analyze_quality(
                drill,
                [
                    RepFeature(
                        t_ms=r.t_ms, hand=r.hand, confidence=r.confidence,
                        peak=r.peak, rom=r.rom, cycle_ms=r.cycle_ms,
                    )
                    for r in claim.reps
                ],
                # Suppressing the side comparison rather than filtering hands
                # out: passing no dominant hand is what "do not compare sides"
                # means to the scorer, and it keeps the per-rep data intact.
                dominant_hand=hand if adaptive_profile.compares_sides else None,
                hold_ms=claim.hold_ms,
                duration_ms=claim.duration_ms,
            )
        else:
            # Silent, not zero. A score of 34 against a range this athlete's
            # body does not have is worse than no score at all.
            report = QualityReport(
                coaching_note=(
                    "Technique scoring is off for you. Your counts, streak and "
                    "consistency all work exactly the same."
                )
            )

        today, effective_at = self._effective_day(completed_at)
        already = self._xp_on_day(athlete_id, today)

        # The day's rep budget, spent before XP is worked out so the XP is for
        # the reps that counted. A held or rejected session spends nothing:
        # it has not been established as work yet, and a coach approving it
        # later goes through the same gate (review_session).
        credit = None
        scored = verdict
        if verdict.status == "counted" and drill.metric is Metric.REPS:
            credit = self._credit_reps(athlete_id, drill, verdict, today)
            scored = replace(
                verdict, reps_total=credit.total,
                reps_left=credit.left, reps_right=credit.right,
            )
            if credit.capped:
                scored.notes = list(verdict.notes) + [
                    _cap_note(credit, drill, self._chosen_daily(athlete_id, drill))]

        breakdown = score_session(
            drill,
            scored,
            hold_ms=claim.hold_ms,
            dominant_hand=hand,
            xp_already_today=already,
            quality_score=report.score,
        )
        awarded = breakdown.total

        with transaction(self.conn) as c:
            c.execute(
                "UPDATE sessions SET submitted_at=?, completed_at=?, duration_ms=?, "
                "reps_total=?, reps_left=?, reps_right=?, reps_seen=?, hold_ms=?, "
                "mean_confidence=?, "
                "cadence_cv=?, integrity_score=?, integrity_notes=?, xp_awarded=?, "
                "status=?, client_version=?, device_label=?, quality_score=?, "
                "quality_json=? WHERE id=?",
                (
                    _iso(_now()), effective_at, claim.duration_ms, scored.reps_total,
                    scored.reps_left, scored.reps_right, verdict.reps_total,
                    claim.hold_ms,
                    claim.mean_confidence, verdict.cadence_cv, verdict.score,
                    json.dumps(scored.notes), awarded, verdict.status,
                    client_version, device_label, report.score,
                    json.dumps(report.to_dict()), session_id,
                ),
            )
            # Per-rep timings are kept only for integrity review and pruned by
            # `prune_rep_events`. They are timings, never imagery.
            c.executemany(
                "INSERT INTO rep_events(session_id, t_ms, hand, confidence, peak, rom, "
                "cycle_ms, zone, crossed, flare) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        session_id, r.t_ms,
                        r.hand if r.hand in ("left", "right") else "none",
                        r.confidence, r.peak, r.rom, r.cycle_ms, r.zone,
                        None if r.crossed is None else int(r.crossed),
                        r.flare,
                    )
                    for r in claim.reps
                ],
            )
            if awarded > 0:
                c.execute(
                    "INSERT INTO xp_ledger(athlete_id, session_id, amount, reason, day, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (athlete_id, session_id, awarded, f"{drill.name} session", today, _iso(_now())),
                )

        new_badges = self._sync_badges(athlete_id)
        notify.notify_badges(self.conn, athlete_id, new_badges)
        if verdict.status == "counted":
            self._count_in_linked(session_id)

        # A counted clocked session's typical speed is kept for standings. A
        # held one is not, until a coach approves it (review_session).
        if speed_report is not None and verdict.status == "counted":
            shotspeed.record(self.conn, session_id, athlete_id, today, speed_report)

        # Recognition fires here rather than in a nightly job: "well done" an
        # hour after a driveway session lands, and the same words the next
        # morning are a report. Only a counted session earns it -- a held one
        # has not been established as work yet.
        recognised: list[str] = []
        if verdict.status == "counted":
            recognised = self.award_recognition(
                athlete_id, sessions_before, date.fromisoformat(today),
            )
            # Rookie Week, the weekly challenge and the team goal, the moment they are earned (offdays/challenges.py).
            # The hourly job picks up anything this misses, so a fault here must never cost the athlete the session.
            try:
                challenges_mod.settle(self.conn, athlete_id, date.fromisoformat(today))
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).exception("challenge settle failed for athlete %s", athlete_id)

        beaten = None
        if verdict.status == "counted":
            try:
                beaten = beat_last.after(self.conn, athlete_id, drill, today, scored.reps_total)
            except Exception:  # noqa: BLE001 - praise must never cost the athlete the session
                logging.getLogger(__name__).exception("beat-last failed for athlete %s", athlete_id)

        result = {
            "session_id": session_id,
            "status": verdict.status,
            "recognition": recognised,
            "integrity_score": round(verdict.score, 3),
            "notes": scored.notes,
            **({"ball": ball_review.to_dict()} if ball_review else {}),
            **({"saves": save_report.to_dict()} if save_report else {}),
            **({"footwork": footwork_report.to_dict()} if footwork_report else {}),
            **({"shooting": shot_report.to_dict()} if shot_report else {}),
            **({"sweep": sweep_report.to_dict()} if sweep_report else {}),
            **({"rhythm": rhythm_report.to_dict()} if rhythm_report else {}),
            **({"shot_speed": speed_report.to_dict()} if speed_report else {}),
            **({"movement": moving_report} if moving_report else {}),
            "reps_total": scored.reps_total,
            "reps_left": scored.reps_left,
            "reps_right": scored.reps_right,
            # What the camera counted, next to what counted toward the day.
            # The same unless the day's rep budget bound.
            "reps_seen": verdict.reps_total,
            **({"rep_cap": credit.to_dict()} if credit and credit.capped else {}),
            "xp_awarded": awarded,
            "xp_breakdown": [{"label": l, "amount": a} for l, a in breakdown.lines],
            "new_badges": [
                {"key": k, "name": BADGES_BY_KEY[k].name, "tier": BADGES_BY_KEY[k].tier}
                for k in new_badges
            ],
            "counted_for_day": today,
            # More reps than the last day on this drill: said once, in the session that passed it (beat_last.py).
            **({"beat_last": beaten} if beaten else {}),
            "quality": report.to_dict(),
            # What "right" looks like for the thing that scored lowest. A
            # score without a fix is a mark out of ten, which is exactly what
            # this product is otherwise careful not to hand a twelve-year-old.
            "technique": technique.fix_for(drill.key, report.weakest)
                         if report.weakest else None,
            "load": self.load_state(athlete_id).to_dict(),
        }
        # Stored so a duplicate delivery replays this exact response.
        with transaction(self.conn) as c:
            c.execute(
                "UPDATE sessions SET result_json = ? WHERE id = ?",
                (json.dumps(result), session_id),
            )
        return result

    def review_session(self, session_id: int, approve: bool, reviewer_id: int) -> dict[str, Any]:
        """Coach decision on a session held for review.

        Approving credits the XP that was withheld at submit time.
        """
        row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise StoreError("unknown session")
        if row["status"] != "review":
            raise StoreError(f"session is {row['status']}, not awaiting review")

        if not approve:
            with transaction(self.conn) as c:
                c.execute("UPDATE sessions SET status='rejected' WHERE id=?", (session_id,))
            return {"session_id": session_id, "status": "rejected", "xp_awarded": 0}

        drill = get_drill(row["drill_key"])
        athlete_id = row["athlete_id"]
        day = clock.day_of(_parse(row["submitted_at"]) or _now()).isoformat()

        from .integrity import IntegrityResult

        verdict = IntegrityResult(
            score=row["integrity_score"],
            status="counted",
            reps_total=row["reps_total"],
            reps_left=row["reps_left"],
            reps_right=row["reps_right"],
        )
        # Approval spends the day's rep budget the same way a counted session
        # does at submit time, against whatever else was counted that day.
        # The reps the camera saw stay in reps_seen for the coach.
        if drill.metric is Metric.REPS:
            credit = self._credit_reps(athlete_id, drill, verdict, day,
                                       exclude_session=session_id)
            verdict = replace(verdict, reps_total=credit.total,
                              reps_left=credit.left, reps_right=credit.right)
        breakdown = score_session(
            drill,
            verdict,
            hold_ms=row["hold_ms"],
            dominant_hand=self._dominant_hand(athlete_id),
            xp_already_today=self._xp_on_day(athlete_id, day),
        )
        awarded = breakdown.total
        with transaction(self.conn) as c:
            c.execute(
                "UPDATE sessions SET status='counted', xp_awarded=?, "
                "reps_total=?, reps_left=?, reps_right=?, "
                "reps_seen=COALESCE(reps_seen, reps_total) WHERE id=?",
                (awarded, verdict.reps_total, verdict.reps_left, verdict.reps_right,
                 session_id),
            )
            if awarded > 0:
                c.execute(
                    "INSERT INTO xp_ledger(athlete_id, session_id, amount, reason, day, created_at) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        athlete_id, session_id, awarded,
                        f"{drill.name} session (coach approved)", day, _iso(_now()),
                    ),
                )
        self._sync_badges(athlete_id)
        # A clocked session held then approved now counts toward standings,
        # from the speed the server worked out at submit time.
        if drill.shot is not None and row["result_json"]:
            stored = json.loads(row["result_json"]).get("shot_speed") or {}
            if stored.get("median_mph") is not None:
                shotspeed.record(self.conn, session_id, athlete_id, day, shotspeed.ShotReport(
                    shots=stored.get("shots", 0), timed=stored.get("timed", 0),
                    distance_yd=stored.get("distance_yd"),
                    median_mph=stored.get("median_mph")))
        self._count_in_linked(session_id)
        return {"session_id": session_id, "status": "counted", "xp_awarded": awarded}

    # ------------------------------------------------------------------
    # Athlete views
    # ------------------------------------------------------------------

    def staff_can_see_athlete(self, principal: "Principal", athlete_id: int) -> bool:
        """Whether a coach's team assignments cover this athlete.

        Checked wherever staff reach an individual athlete's data, not just on
        the roster listing: a scoped coach who can guess an id must not be able
        to read a child on another team by asking for them directly.
        """
        if principal.team_ids is None:
            owner = self.conn.execute(
                "SELECT org_id FROM users WHERE id = ?", (athlete_id,)
            ).fetchone()
            return owner is not None and owner["org_id"] == principal.org_id
        if not principal.team_ids:
            return False
        placeholders = ",".join("?" for _ in principal.team_ids)
        return self.conn.execute(
            f"SELECT 1 FROM team_members WHERE user_id = ? AND team_id IN ({placeholders})",
            (athlete_id, *principal.team_ids),
        ).fetchone() is not None

    def _dominant_hand(self, athlete_id: int) -> str | None:
        row = self.conn.execute(
            "SELECT dominant_hand FROM users WHERE id=?", (athlete_id,)
        ).fetchone()
        return row["dominant_hand"] if row else None

    def _xp_on_day(self, athlete_id: int, day: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount),0) AS t FROM xp_ledger WHERE athlete_id=? AND day=?",
            (athlete_id, day),
        ).fetchone()
        return int(row["t"])

    def _reps_credited_on_day(
        self, athlete_id: int, day: str, drill_keys: tuple[str, ...],
        exclude_session: int | None = None,
    ) -> int:
        """Reps already counted toward `day` on these drills.

        Counted sessions only: a held one has not spent any budget yet. The
        day is the one the session was credited to (completed_at), the same
        day the XP cap uses, so a session synced after midnight spends the
        budget of the day it was trained.
        """
        marks = ",".join("?" * len(drill_keys))
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(reps_total),0) AS r FROM sessions "
            f"WHERE athlete_id=? AND status='counted' AND drill_key IN ({marks}) "
            f"AND local_day(COALESCE(completed_at, submitted_at)) = ? "
            f"AND id IS NOT ?",
            (athlete_id, *drill_keys, day, exclude_session),
        ).fetchone()
        return int(row["r"])

    def _credit_reps(
        self, athlete_id: int, drill, verdict, day: str,
        exclude_session: int | None = None,
    ) -> RepCredit:
        """Spend the day's rep budget on a counted session."""
        members = pool_members(drill, ALL_DRILLS)
        age, estimated = self._age_of(athlete_id, day)
        return credit_reps(
            verdict, drill,
            drill_reps_today=self._reps_credited_on_day(
                athlete_id, day, (drill.key,), exclude_session),
            pool_reps_today=self._reps_credited_on_day(
                athlete_id, day, tuple(d.key for d in members), exclude_session),
            pool_budget=pool_cap(drill, ALL_DRILLS),
            drill_cap=daily_cap_for(drill, age, estimated,
                                    chosen=self._chosen_daily(athlete_id, drill)),
        )

    def _chosen_daily(self, athlete_id: int, drill) -> int | None:
        """The program's own daily number for an age-table drill, or None
        when it is left to each age's ceiling or the drill has no table.

        The team's number wins (set when the director created the team,
        from its age; his to change). For shooting, the organisation-wide
        `daily_shots` is the fallback. Wall ball means the two handed
        wall-ball drills, which share one table.
        """
        is_shot = getattr(drill, "shot", None) is not None and drill.scoring.daily_cap_by_age is not None
        is_wall = drill.key in ("lax_wall_ball_strong", "lax_wall_ball_offhand")
        if not (is_shot or is_wall):
            return None
        col = "daily_shots" if is_shot else "daily_wall_ball"
        row = self.conn.execute(
            f"SELECT MAX(COALESCE(t.{col}, 0)) AS n FROM team_members tm "
            "JOIN teams t ON t.id = tm.team_id WHERE tm.user_id = ?",
            (athlete_id,),
        ).fetchone()
        n = int(row["n"] or 0) if row else 0
        if n > 0:
            return n
        if not is_shot:
            return None
        row = self.conn.execute(
            "SELECT COALESCE(o.daily_shots, 0) AS n FROM users u "
            "JOIN organizations o ON o.id = u.org_id WHERE u.id = ?",
            (athlete_id,),
        ).fetchone()
        n = int(row["n"]) if row else 0
        return n if n > 0 else None

    def daily_shots(self, org_id: int) -> int:
        """The director's shots-a-day for the program; 0 = each age's ceiling."""
        row = self.conn.execute(
            "SELECT COALESCE(daily_shots, 0) AS n FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        return int(row["n"]) if row else 0

    def _age_of(self, athlete_id: int, day: str) -> tuple[int | None, bool]:
        """The athlete's age on `day`, and whether it was only estimated."""
        row = self.conn.execute(
            "SELECT birth_year, birth_year_estimated FROM users WHERE id = ?",
            (athlete_id,),
        ).fetchone()
        if row is None or not row["birth_year"]:
            return None, False
        return int(day[:4]) - int(row["birth_year"]), bool(row["birth_year_estimated"])

    def athlete_stats(self, athlete_id: int) -> AthleteStats:
        c = self.conn
        total_xp = int(
            c.execute(
                "SELECT COALESCE(SUM(amount),0) AS t FROM xp_ledger WHERE athlete_id=?",
                (athlete_id,),
            ).fetchone()["t"]
        )
        agg = c.execute(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT drill_key) AS drills "
            "FROM sessions WHERE athlete_id=? AND status='counted'",
            (athlete_id,),
        ).fetchone()

        # The skill drills of whichever sport this program plays. Hardcoding
        # lacrosse here is what made three badges unreachable for every other
        # sport; "general" is excluded on purpose, because push-ups are not
        # anybody's sport and a badge that any athlete earns by doing squats
        # says nothing.
        sport = self._sport_of_athlete(athlete_id)
        skill_keys = [d.key for d in ALL_DRILLS if d.sport == sport]
        if skill_keys:
            marks = ",".join("?" * len(skill_keys))
            wall = c.execute(
                f"SELECT COALESCE(SUM(reps_total),0) AS r FROM sessions "
                f"WHERE athlete_id=? AND status='counted' AND drill_key IN ({marks})",
                (athlete_id, *skill_keys),
            ).fetchone()["r"]
        else:
            wall = 0

        hand = self._dominant_hand(athlete_id) or "right"
        offhand_col = "reps_left" if hand == "right" else "reps_right"
        offhand = c.execute(
            f"SELECT COALESCE(SUM({offhand_col}),0) AS r FROM sessions "
            "WHERE athlete_id=? AND status='counted'",
            (athlete_id,),
        ).fetchone()["r"]

        balanced = c.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE athlete_id=? AND status='counted' "
            "AND (reps_left + reps_right) >= 20 "
            "AND (MIN(reps_left, reps_right) * 1.0 / (reps_left + reps_right)) >= ?",
            (athlete_id, CONFIG.scoring.balance_threshold),
        ).fetchone()["n"]

        # "Before 8am" on the program's clock (offdays/clock.py), not the UTC one.
        early = c.execute(
            "SELECT COUNT(*) AS n FROM sessions WHERE athlete_id=? AND status='counted' "
            "AND local_hour(submitted_at) < 8",
            (athlete_id,),
        ).fetchone()["n"]

        streak = compute_streak(
            self._streak_days(athlete_id), clock.today(),
            paused=absence.paused_days(self.conn, athlete_id),
        )

        return AthleteStats(
            total_xp=total_xp,
            session_count=int(agg["n"]),
            skill_reps=int(wall),
            offhand_reps=int(offhand),
            balanced_sessions=int(balanced),
            early_sessions=int(early),
            distinct_drills=int(agg["drills"]),
            current_streak=streak.current,
            longest_streak=streak.longest,
            rookie_days=challenges_mod.best_week_days(self.conn, athlete_id),
        )

    def _sport_of_athlete(self, athlete_id: int) -> str:
        """The sport of the program this athlete belongs to."""
        row = self.conn.execute(
            "SELECT o.sport FROM organizations o JOIN users u ON u.org_id = o.id "
            "WHERE u.id = ?", (athlete_id,)
        ).fetchone()
        return (row[0] if row and row[0] else "lacrosse")

    def _sync_badges(self, athlete_id: int) -> list[str]:
        """Award any newly-earned badges. Idempotent."""
        stats = self.athlete_stats(athlete_id)
        deserved = set(earned_badges(stats))
        held = {
            r["badge_key"]
            for r in self.conn.execute(
                "SELECT badge_key FROM badges WHERE athlete_id=?", (athlete_id,)
            )
        }
        fresh = sorted(deserved - held)
        if fresh:
            with transaction(self.conn) as c:
                c.executemany(
                    "INSERT OR IGNORE INTO badges(athlete_id, badge_key, awarded_at) VALUES (?,?,?)",
                    [(athlete_id, k, _iso(_now())) for k in fresh],
                )
        return fresh

    def athlete_profile(self, athlete_id: int) -> dict[str, Any]:
        user = self.conn.execute(
            "SELECT u.id, u.display_name, u.dominant_hand, u.birth_year, o.sport "
            "FROM users u JOIN organizations o ON o.id = u.org_id WHERE u.id = ?",
            (athlete_id,),
        ).fetchone()
        if user is None:
            raise StoreError("unknown athlete")

        stats = self.athlete_stats(athlete_id)
        prog = level_progress(stats.total_xp)
        streak = compute_streak(
            self._streak_days(athlete_id), clock.today(),
            paused=absence.paused_days(self.conn, athlete_id),
        )

        words = sports.side_words(self._sport_of_athlete(athlete_id))
        def _badge_text(text: str) -> str:
            return text.format(weaker=words.weaker, label=words.label.lower(),
                               both=words.both)

        badges = [
            {
                "key": r["badge_key"],
                "name": (words.both if r["badge_key"] == "ambidextrous"
                         else BADGES_BY_KEY[r["badge_key"]].name),
                "description": _badge_text(BADGES_BY_KEY[r["badge_key"]].description),
                "tier": BADGES_BY_KEY[r["badge_key"]].tier,
                "awarded_at": r["awarded_at"],
            }
            for r in self.conn.execute(
                "SELECT badge_key, awarded_at FROM badges WHERE athlete_id=? ORDER BY awarded_at",
                (athlete_id,),
            )
            if r["badge_key"] in BADGES_BY_KEY
        ]

        # What is still to earn, nearest first, so there is always a next one in sight. Progress comes from the same
        # rules that award the badge, and a badge already held is never listed as locked.
        held = {b["key"] for b in badges}
        locked = []
        for key, (have, need) in scoring_badge_progress(stats).items():
            if key in held or key not in BADGES_BY_KEY:
                continue
            spec = BADGES_BY_KEY[key]
            locked.append({
                "key": key,
                "name": words.both if key == "ambidextrous" else spec.name,
                "description": _badge_text(spec.description),
                "tier": spec.tier,
                "have": min(int(have), int(need) - 1) if have < need else int(need),
                "need": int(need),
            })
        # Nearest to done first; among equals the smallest ask, so a brand-new athlete is shown "First Rep" (one session)
        # ahead of "Elite" (level 25).
        locked.sort(key=lambda b: (-(b["have"] / b["need"]), b["need"] - b["have"], b["need"]))

        recent = [
            dict(r)
            for r in self.conn.execute(
                "SELECT id, drill_key, submitted_at, duration_ms, reps_total, reps_left, "
                "reps_right, xp_awarded, status, quality_score FROM sessions "
                "WHERE athlete_id=? AND status != 'open' "
                "ORDER BY submitted_at DESC LIMIT 20",
                (athlete_id,),
            )
        ]
        for r in recent:
            r["drill_name"] = DRILLS_BY_KEY[r["drill_key"]].name if r["drill_key"] in DRILLS_BY_KEY else r["drill_key"]

        return {
            "athlete_id": user["id"],
            "display_name": user["display_name"],
            "dominant_hand": user["dominant_hand"],
            # The client needs this to leave the athlete's own sport out of
            # the cross-sport transfer notes on every drill.
            "sport": user["sport"],
            "level": prog.level,
            "total_xp": prog.total_xp,
            "xp_into_level": prog.xp_into_level,
            "xp_for_next": prog.xp_for_next,
            "level_fraction": round(prog.fraction, 3),
            "streak": streak.current,
            "longest_streak": streak.longest,
            "streak_at_risk": streak.at_risk,
            # So the home screen can say the streak is safe rather than
            # leaving a child to wonder why it stopped counting.
            "away_note": absence.note(absence.current(self.conn, athlete_id)),
            "xp_today": self._xp_on_day(athlete_id, clock.today().isoformat()),
            "daily_cap": CONFIG.scoring.daily_xp_cap,
            "quality": self.quality_trend(athlete_id),
            "load": self.load_state(athlete_id).to_dict(),
            "stats": {
                "sessions": stats.session_count,
                "skill_reps": stats.skill_reps,
                "offhand_reps": stats.offhand_reps,
                "balanced_sessions": stats.balanced_sessions,
                "distinct_drills": stats.distinct_drills,
            },
            "badges": badges,
            "locked_badges": locked,
            "recent_sessions": recent,
        }

    def week_plan(self, athlete_id: int) -> week_plan.WeekPlan:
        """Compose the athlete's week plan from assignments, budget, and film."""
        return week_plan.for_athlete(self, athlete_id)

    def org_for_user(self, user_id: int) -> int:
        """Return the org_id a user belongs to."""
        row = self.conn.execute(
            "SELECT org_id FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None:
            raise StoreError("unknown user")
        return int(row["org_id"])

    def load_history(self, athlete_id: int, days: int = 28) -> list[load_mod.DayLoad]:
        """Daily training load, derived from counted sessions."""
        cutoff = (clock.today() - timedelta(days=days - 1)).isoformat()
        rows = self.conn.execute(
            "SELECT local_day(COALESCE(completed_at, submitted_at)) AS day, drill_key, "
            "       reps_total, hold_ms "
            "FROM sessions WHERE athlete_id = ? AND status = 'counted' "
            "AND local_day(COALESCE(completed_at, submitted_at)) >= ?",
            (athlete_id, cutoff),
        ).fetchall()

        by_day: dict[str, load_mod.DayLoad] = {}
        for row in rows:
            day = row["day"]
            if day is None:
                continue
            entry = by_day.setdefault(day, load_mod.DayLoad(day=date.fromisoformat(day)))
            units, throws = load_mod.session_load(
                row["drill_key"], int(row["reps_total"]), int(row["hold_ms"])
            )
            entry.load += units
            entry.throws += throws
            entry.sessions += 1

        # Logged training, which no session row will ever carry. Added to the
        # same load figure the ratio is computed from -- the whole point is
        # that an endurance athlete's acute:chronic stops being a ratio of
        # their warm-up.
        since = (clock.today() - timedelta(days=days)).isoformat()
        for row in self.conn.execute(
            "SELECT day, activity, minutes FROM training_log "
            "WHERE athlete_id = ? AND day >= ? ORDER BY day",
            (athlete_id, since),
        ):
            entry = by_day.setdefault(
                row["day"], load_mod.DayLoad(day=date.fromisoformat(row["day"]))
            )
            activity, minutes = row["activity"], int(row["minutes"])
            if activity == "swim":
                entry.swim_minutes += minutes
            else:
                entry.run_minutes += minutes
            entry.load += minutes * load_mod.LOAD_PER_MINUTE.get(activity, 0.0)
        return sorted(by_day.values(), key=lambda d: d.day)

    def load_state(self, athlete_id: int) -> load_mod.LoadState:
        """Current workload assessment for one athlete."""
        row = self.conn.execute(
            "SELECT birth_year FROM users WHERE id = ?", (athlete_id,)
        ).fetchone()
        age = None
        if row and row["birth_year"]:
            age = _now().year - int(row["birth_year"])
        # Prior injury makes a caution arrive earlier on the tissues involved.
        # It reaches here and the return-to-play flow; it deliberately does not
        # reach any coach-facing evaluation surface.
        history = injury_history.for_athlete(self.conn, athlete_id)
        return load_mod.analyze(
            self.load_history(athlete_id, CONFIG.load.chronic_days),
            today=clock.today(),
            age=age,
            tightened=history.tightening(),
            history_note=history.note(),
        )

    def log_recovery_day(self, athlete_id: int, day: date | None = None) -> dict[str, Any]:
        """Record a deliberate rest day, which counts toward the streak.

        Only granted when the athlete has actually earned it -- otherwise this
        is just a button that keeps a streak alive without training, which
        would make the streak meaningless.
        """
        day = day or clock.today()
        state = self.load_state(athlete_id)
        cfg = CONFIG.load

        # Live run only: a recovery day is credit for stopping, not something
        # to claim a week after they last trained.
        recent = state.days_since_training is not None and state.days_since_training <= 1
        earned = recent and (
            state.rest_recommended or state.consecutive_days >= cfg.recovery_min_streak
        )
        if not earned:
            raise StoreError(
                "A recovery day counts once you have trained "
                f"{cfg.recovery_min_streak} days in a row. Keep going today."
            )

        reason = (
            "load spike" if state.zone == load_mod.Zone.HIGH
            else f"{state.consecutive_days} consecutive training days"
        )
        with transaction(self.conn) as c:
            c.execute(
                "INSERT OR IGNORE INTO recovery_days(athlete_id, day, reason, created_at) "
                "VALUES (?,?,?,?)",
                (athlete_id, day.isoformat(), reason, _iso(_now())),
            )
        return {"day": day.isoformat(), "reason": reason, "counts_toward_streak": True}

    def _recovery_days(self, athlete_id: int) -> list[date]:
        return [
            date.fromisoformat(r["day"])
            for r in self.conn.execute(
                "SELECT day FROM recovery_days WHERE athlete_id = ? ORDER BY day",
                (athlete_id,),
            )
        ]

    def _streak_days(self, athlete_id: int) -> list[date]:
        """Days that count toward a streak: trained, or deliberately rested."""
        trained = [
            date.fromisoformat(r["day"])
            for r in self.conn.execute(
                "SELECT DISTINCT day FROM xp_ledger WHERE athlete_id = ? "
                "GROUP BY day HAVING SUM(amount) >= ? ORDER BY day",
                (athlete_id, CONFIG.scoring.streak_min_xp),
            )
        ]
        if not CONFIG.load.recovery_day_protects_streak:
            return trained
        # Wellness check-ins count too. This is the promise the whole soreness
        # feature rests on: saying "my knee hurts" must never cost a streak,
        # or athletes learn to say "fine" and the data stops meaning anything.
        return sorted(
            set(trained)
            | set(self._recovery_days(athlete_id))
            | set(self._checkin_days(athlete_id))
        )

    def quality_trend(self, athlete_id: int, window: int = 10) -> dict[str, Any]:
        """Recent form scores, and whether they are moving.

        Trend is the point: a single session's quality is noisy, and what an
        athlete or a coach can act on is whether it is climbing or slipping.
        """
        rows = self.conn.execute(
            "SELECT quality_score, drill_key, COALESCE(completed_at, submitted_at) AS at "
            "FROM sessions WHERE athlete_id = ? AND status = 'counted' "
            "AND quality_score IS NOT NULL ORDER BY at DESC LIMIT ?",
            (athlete_id, window * 2),
        ).fetchall()
        if not rows:
            return {"current": None, "trend": None, "samples": 0, "recent": []}

        scores = [int(r["quality_score"]) for r in rows]
        recent = scores[:window]
        current = round(sum(recent) / len(recent))

        trend = None
        if len(scores) >= 6:
            older = scores[window:]
            if older:
                trend = current - round(sum(older) / len(older))

        return {
            "current": current,
            "trend": trend,
            "samples": len(scores),
            "recent": [
                {"score": int(r["quality_score"]), "drill_key": r["drill_key"], "at": r["at"]}
                for r in rows[:window]
            ],
        }

    # ------------------------------------------------------------------
    # Roster import
    # ------------------------------------------------------------------

    def resolve_import(self, org_id: int, plan: "roster_mod.ImportPlan") -> "roster_mod.ImportPlan":
        """Decide, per row, whether this is a new athlete or an existing one.

        Matched on the external id when the file carried one, otherwise on a
        normalized name within the program. Getting this right is what makes
        re-uploading a corrected file safe -- and coaches always re-upload.
        """
        existing = self.conn.execute(
            "SELECT id, display_name, external_id FROM users "
            "WHERE org_id = ? AND role = 'athlete' AND active = 1",
            (org_id,),
        ).fetchall()

        by_external = {
            r["external_id"]: r["id"] for r in existing if r["external_id"]
        }
        by_name: dict[str, list[int]] = {}
        for row in existing:
            by_name.setdefault(roster_mod.match_key(row["display_name"]), []).append(row["id"])

        for athlete in plan.athletes:
            if athlete.problems:
                continue

            if athlete.external_id and athlete.external_id in by_external:
                athlete.action = "update"
                athlete.existing_id = by_external[athlete.external_id]
                continue

            candidates = by_name.get(roster_mod.match_key(athlete.display_name), [])
            if len(candidates) == 1:
                athlete.action = "update"
                athlete.existing_id = candidates[0]
            elif len(candidates) > 1:
                # Two athletes already share this name. Guessing which one the
                # row means could overwrite the wrong child's record.
                athlete.action = "skip"
                athlete.problems.append(
                    "More than one athlete in this program has that name. "
                    "Add an ID column, or rename them, and import again."
                )
        return plan

    def apply_import(
        self,
        org_id: int,
        team_id: int,
        plan: "roster_mod.ImportPlan",
        created_by: int,
        *,
        issue_guardian_invites: bool = True,
        filename: str = "",
        kid_claim_codes: bool = False,
        queued_sink: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create and update athletes from a resolved plan.

        Each new athlete gets a short claim code rather than a token: a bulk
        import mints hundreds of logins at once, and a token shown once on
        screen cannot be handed to two hundred kids. The coach prints the codes.
        """
        team = self.conn.execute(
            "SELECT id, org_id FROM teams WHERE id = ?", (team_id,)
        ).fetchone()
        if team is None:
            raise StoreError("unknown team")
        if team["org_id"] != org_id:
            raise StoreError("that team belongs to a different program")

        created: list[dict[str, Any]] = []
        updated: list[dict[str, Any]] = []
        invites: list[dict[str, Any]] = []
        invite_jobs: list[tuple[int, str, str]] = []
        emailed = 0
        now = _iso(_now())
        sender = self._invite_sender(org_id, created_by)

        for athlete in plan.athletes:
            if not athlete.ok:
                continue

            if athlete.action == "create":
                # A kid is not handed a code by the program. Their parent
                # signs up, says yes, and sends them a link. A printed claim
                # code exists only if the director explicitly asked for
                # slips (a family with no email on file).
                claim = roster_mod.new_claim_code() if kid_claim_codes else None
                with transaction(self.conn) as c:
                    cur = c.execute(
                        "INSERT INTO users(org_id, role, display_name, email, birth_year, "
                        "dominant_hand, token_hash, created_at, external_id, "
                        "claim_code_hash, claim_expires_at, birth_year_estimated) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            org_id, "athlete", athlete.display_name, athlete.email,
                            athlete.birth_year, athlete.dominant_hand,
                            # A placeholder token nobody holds. The account is
                            # unusable until the claim code is redeemed, which
                            # is what replaces it.
                            hash_token(new_token()), now, athlete.external_id,
                            roster_mod.hash_claim(claim) if claim else None,
                            roster_mod.claim_expiry() if claim else None,
                            1 if athlete.birth_year_estimated else 0,
                        ),
                    )
                    athlete_id = int(cur.lastrowid)
                    # Memberships are the authority for who is rostered in a
                    # program -- and what the program is billed for. Without
                    # this row an imported athlete trained fine but was
                    # invisible to the invoice until the next restart's
                    # backfill, which is exactly the wrong direction to be
                    # wrong in.
                    c.execute(
                        "INSERT OR REPLACE INTO memberships(user_id, org_id, role, "
                        "created_at, active) VALUES (?,?,'athlete',?,1)",
                        (athlete_id, org_id, now),
                    )
                    c.execute(
                        "INSERT OR REPLACE INTO team_members(team_id, user_id, jersey, "
                        "position, joined_at) VALUES (?,?,?,?,?)",
                        (team_id, athlete_id, athlete.jersey, athlete.position, now),
                    )
                    _write_imported_sports(c, athlete_id, athlete.sports, now)
                entry = {
                    "athlete_id": athlete_id,
                    "display_name": athlete.display_name,
                    "jersey": athlete.jersey,
                }
                if claim:
                    entry["claim_code"] = claim
                created.append(entry)

            else:
                athlete_id = athlete.existing_id
                with transaction(self.conn) as c:
                    # Only overwrite fields the file actually supplied, so a
                    # partial roster does not blank out good data.
                    c.execute(
                        "UPDATE users SET "
                        "  dominant_hand = COALESCE(?, dominant_hand), "
                        "  birth_year = COALESCE(?, birth_year), "
                        "  external_id = COALESCE(?, external_id), "
                        "  email = COALESCE(?, email) "
                        "WHERE id = ?",
                        (
                            athlete.dominant_hand, athlete.birth_year,
                            athlete.external_id, athlete.email, athlete_id,
                        ),
                    )
                    c.execute(
                        "INSERT OR REPLACE INTO team_members(team_id, user_id, jersey, "
                        "position, joined_at) VALUES (?,?,?,?,?)",
                        (team_id, athlete_id, athlete.jersey, athlete.position, now),
                    )
                    _write_imported_sports(c, athlete_id, athlete.sports, now)
                updated.append({
                    "athlete_id": athlete_id,
                    "display_name": athlete.display_name,
                    "jersey": athlete.jersey,
                })

            for parent in athlete.guardians:
                contacts_mod.upsert(
                    self.conn, org_id=org_id, athlete_id=athlete_id,
                    name=parent["name"], email=parent["email"], phone=parent["phone"],
                    source="roster",
                )

            # A child added after their parent signed up joins that parent's account: no second invite.
            already = guardians_mod.attach_known_parents(self.conn, org_id, athlete_id)
            if issue_guardian_invites and athlete.guardian_email and not already:
                invite_jobs.append((athlete_id, athlete.display_name, athlete.guardian_email))

        # One invite per parent address, issued once the whole file is in: a parent with three kids on the
        # roster gets ONE email and ONE account that covers all three (the invite finds the siblings itself).
        covered: set[int] = set()
        for athlete_id, display_name, guardian_email in invite_jobs:
            if athlete_id in covered:
                continue
            try:
                invite = guardians_mod.create_invite(self.conn, athlete_id, created_by, guardian_email)
            except guardians_mod.GuardianError:
                # A bad invite must not lose the athlete who was just imported successfully.
                continue
            org_of = self.conn.execute("SELECT org_id FROM users WHERE id = ?", (athlete_id,)).fetchone()["org_id"]
            family = [int(r["id"]) for r in guardians_mod.family_athletes(self.conn, int(org_of), guardian_email)]
            covered.update(family)
            sent = invites_mod.deliver(self.conn, invite, queued_ids=queued_sink, **sender)
            emailed += 1 if sent else 0
            # The whole message, not just the code: when the program has no outbound email, the director sends
            # this from their own account, and a code alone is not a message.
            subject, html, text = invites_mod.compose(
                athlete_name=display_name, code=invite["code"], also=invite.get("also_names") or (),
                reply_to=invites_mod.staff_reply_to(self.conn, created_by), **sender,
            )
            invites.append({
                "invite_id": invite["invite_id"],
                "athlete_id": athlete_id,
                "athlete_name": display_name,
                "also_names": invite.get("also_names") or [],
                "email": guardian_email,
                "code": invite["code"],
                "link": invites_mod.invite_link(invite["code"]),
                "subject": subject,
                "text": text,
                "html": html,
                "emailed": sent,
            })

        import json as _json
        with transaction(self.conn) as c:
            cur = c.execute(
                "INSERT INTO roster_imports(org_id, team_id, filename, created_by, created_at, "
                "created_ids, updated_n) VALUES (?,?,?,?,?,?,?)",
                (org_id, team_id, (filename or "").strip()[:200], created_by or None, now,
                 _json.dumps([a["athlete_id"] for a in created]), len(updated)),
            )
        return {
            "import_id": int(cur.lastrowid),
            "created": created,
            "updated": updated,
            "guardian_invites": invites,
            "emailed": emailed,
            "skipped": [a.to_dict() for a in plan.athletes if not a.ok],
        }

    def roster_imports(self, org_id: int) -> list[dict[str, Any]]:
        """Files applied to this program, newest first, with how many of the
        athletes each created are still here and how many can be taken back."""
        import json as _json
        rows = self.conn.execute(
            "SELECT ri.id, ri.filename, ri.created_at, ri.created_ids, ri.updated_n, ri.team_id, "
            "       t.name AS team_name "
            "FROM roster_imports ri LEFT JOIN teams t ON t.id = ri.team_id "
            "WHERE ri.org_id = ? AND ri.deleted_at IS NULL ORDER BY ri.id DESC",
            (org_id,),
        ).fetchall()
        out = []
        for r in rows:
            ids = _json.loads(r["created_ids"] or "[]")
            here, blocked = self._import_status(org_id, ids)
            out.append({
                "id": r["id"], "filename": r["filename"] or "(pasted roster)",
                "created_at": r["created_at"], "team": r["team_name"] or "",
                "created": len(ids), "still_here": len(here), "keeps": len(blocked),
                "updated": r["updated_n"],
            })
        return out

    def _import_status(self, org_id: int, ids: list[int]) -> tuple[list[int], list[dict[str, Any]]]:
        """(athletes from this file still in the program, those that must be kept and why)."""
        if not ids:
            return [], []
        marks = ",".join("?" for _ in ids)
        here = [int(r["id"]) for r in self.conn.execute(
            f"SELECT id FROM users WHERE org_id = ? AND role = 'athlete' AND id IN ({marks})",
            (org_id, *ids)).fetchall()]
        blocked = []
        for aid in here:
            name = self.conn.execute("SELECT display_name FROM users WHERE id = ?", (aid,)).fetchone()["display_name"]
            trained = self.conn.execute(
                "SELECT COUNT(*) AS n FROM sessions WHERE athlete_id = ?", (aid,)).fetchone()["n"]
            parent = self.conn.execute(
                "SELECT COUNT(*) AS n FROM guardians WHERE athlete_id = ?", (aid,)).fetchone()["n"]
            if trained:
                blocked.append({"athlete_id": aid, "name": name, "why": "has already trained"})
            elif parent:
                blocked.append({"athlete_id": aid, "name": name, "why": "a parent has already signed up"})
        return here, blocked

    def delete_roster_import(self, org_id: int, import_id: int) -> dict[str, Any]:
        """Take back an upload: remove the athletes that file created.

        Anyone who has trained, or whose parent has signed up, is kept and
        named -- removing them would delete a child's record or a parent's
        account over a mistake that is about a file. Their parents' roster
        contacts and any unredeemed invites for removed athletes go with
        them (they cascade). Athletes the file only *updated* are not
        reverted.
        """
        import json as _json
        row = self.conn.execute(
            "SELECT id, filename, created_ids FROM roster_imports "
            "WHERE id = ? AND org_id = ? AND deleted_at IS NULL", (import_id, org_id)).fetchone()
        if row is None:
            raise StoreError("no such upload")
        ids = _json.loads(row["created_ids"] or "[]")
        here, blocked = self._import_status(org_id, ids)
        keep = {b["athlete_id"] for b in blocked}
        remove = [a for a in here if a not in keep]
        with transaction(self.conn) as c:
            for aid in remove:
                c.execute("DELETE FROM users WHERE id = ? AND org_id = ? AND role = 'athlete'", (aid, org_id))
            c.execute("UPDATE roster_imports SET deleted_at = ? WHERE id = ?", (_iso(_now()), import_id))
        return {"deleted": True, "import_id": import_id, "filename": row["filename"],
                "removed": len(remove), "kept": blocked}

    def _invite_sender(self, org_id: int, staff_id: int) -> dict[str, str]:
        """Who the invite email says it is from: the program and the coach."""
        org = self.conn.execute(
            "SELECT name FROM organizations WHERE id = ?", (org_id,)
        ).fetchone()
        who = self.conn.execute(
            "SELECT display_name FROM users WHERE id = ?", (staff_id,)
        ).fetchone()
        return {
            "org_name": (org["name"] if org else "") or "your program",
            "coach_name": (who["display_name"] if who else "") or "Your coach",
        }

    def claim_account(self, code: str) -> dict[str, Any]:
        """Exchange a printed claim code for a login token.

        Single use: the code is cleared on redemption, so a slip picked up off
        a locker room floor after the fact is worthless.
        """
        row = self.conn.execute(
            "SELECT id, display_name, claim_expires_at FROM users "
            "WHERE claim_code_hash = ? AND active = 1",
            (roster_mod.hash_claim(code),),
        ).fetchone()

        expired = (
            row is not None
            and row["claim_expires_at"]
            and _parse(row["claim_expires_at"]) is not None
            and _parse(row["claim_expires_at"]) < _now()
        )
        if row is None or expired:
            raise StoreError(
                "That code is not valid. Ask your coach for a new one."
            )

        token = fresh_token(self.conn)
        with transaction(self.conn) as c:
            c.execute(
                "UPDATE users SET token_hash = ?, token_at = ?, claim_code_hash = NULL, "
                "claim_expires_at = NULL WHERE id = ?",
                (hash_token(token), _iso(_now()), row["id"]),
            )
        return {
            "athlete_id": row["id"],
            "display_name": row["display_name"],
            "token": token,
        }

    # ------------------------------------------------------------------
    # Guardian view
    # ------------------------------------------------------------------

    def guardian_summary(self, guardian_id: int) -> dict[str, Any]:
        locale = self.locale_for(guardian_id)
        """What a parent sees: their own children, and nothing else.

        Deliberately excludes two things the athlete and coach views carry.
        There is no program leaderboard here, because a ranked list of other
        people's children for adults to scroll is the mechanism behind the
        worst behaviour in youth sports. The cohort board is the single
        exception and it is not in this payload -- only the age_group needed
        to fetch it, so a guardian opens it deliberately rather than meeting
        it on the way to their own child's week. And there is no integrity or
        review status, because "your child's session was held for review"
        reads as an accusation and is a coach's conversation to have.
        """
        athletes = []
        for row in guardians_mod.athletes_for(self.conn, guardian_id):
            athlete_id = row["id"]
            profile = self.athlete_profile(athlete_id)
            state = self.load_state(athlete_id)

            week_start = (clock.today() - timedelta(days=6)).isoformat()
            week = self.conn.execute(
                "SELECT COUNT(*) AS sessions, COALESCE(SUM(reps_total),0) AS reps "
                "FROM sessions WHERE athlete_id = ? AND status = 'counted' "
                "AND local_day(COALESCE(completed_at, submitted_at)) >= ?",
                (athlete_id, week_start),
            ).fetchone()
            week_xp = self.conn.execute(
                "SELECT COALESCE(SUM(amount),0) AS t FROM xp_ledger "
                "WHERE athlete_id = ? AND day >= ?",
                (athlete_id, week_start),
            ).fetchone()["t"]

            athletes.append({
                "athlete_id": athlete_id,
                "display_name": row["display_name"],
                "relationship": row["relationship"],
                # The cohort their squad sits in. The one board a guardian may
                # open is this one, so the page needs to know it exists before
                # it can offer it.
                "age_group": leaderboard_mod.age_group_of(self.conn, athlete_id),
                "level": profile["level"],
                "streak": profile["streak"],
                "week_sessions": int(week["sessions"]),
                "week_reps": int(week["reps"]),
                "week_xp": int(week_xp),
                "quality": profile["quality"],
                # Only the advisories that are actually about wellbeing. A
                # parent does not need a monotony note; they do need to know if
                # their child has not rested in two weeks.
                "load_advisories": [
                    a.to_dict() for a in state.advisories if a.level != "info"
                ],
                "rest_recommended": state.rest_recommended,
                "consecutive_days": state.consecutive_days,
                "badges": profile["badges"][-4:],
                "assignments": [
                    {
                        "title": a["title"],
                        "drill_name": a["drill_name"],
                        "due_on": a["due_on"],
                        "days_remaining": a["days_remaining"],
                        "complete": a["progress"]["complete"],
                    }
                    for a in assignments_mod.for_athlete(self.conn, athlete_id)
                ],
                # In the guardian's own language, not the program's.
                "consents": guardians_mod.consent_detail(
                    self.conn, athlete_id, locale),
                # For the first-visit walkthrough: has the participation
                # question been answered at all (a no is an answer), and has
                # a sign-in link been issued for this child yet.
                "participation_answered": guardians_mod.Scope.PARTICIPATION
                    in guardians_mod.answered_scopes(self.conn, athlete_id),
                "link_sent_at": self.conn.execute(
                    "SELECT COALESCE(link_sent_at, '') AS t FROM users WHERE id = ?",
                    (athlete_id,)).fetchone()["t"],
            })

        return {"athletes": athletes}

    def purge_rep_detail(self, athlete_id: int) -> int:
        """Drop granular rep timings for one athlete.

        Called when a guardian withdraws retention consent. Applied immediately
        rather than at the next scheduled prune, because a consent decision that
        takes effect tomorrow is not really a decision.
        """
        with transaction(self.conn) as c:
            cur = c.execute(
                "DELETE FROM rep_events WHERE session_id IN "
                "(SELECT id FROM sessions WHERE athlete_id = ?)",
                (athlete_id,),
            )
        return cur.rowcount

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def prune_rep_events(self, retention_days: int | None = None) -> int:
        """Drop per-rep timings past the retention window.

        Aggregate session records survive; only the granular stream goes. Keeps
        the stored footprint on a minor proportional to what review actually
        requires.
        """
        days = retention_days if retention_days is not None else CONFIG.rep_event_retention_days
        cutoff = _iso(_now() - timedelta(days=days))
        with transaction(self.conn) as c:
            cur = c.execute(
                "DELETE FROM rep_events WHERE session_id IN "
                "(SELECT id FROM sessions WHERE submitted_at IS NOT NULL AND submitted_at < ?)",
                (cutoff,),
            )
        return cur.rowcount
