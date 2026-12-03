"""Challenges that run themselves: Rookie Week, the weekly challenge and the weekly team goal.

Nobody on staff has to set anything up or remember to set the next one. Every week is worked out from the calendar
and from what was recorded, so a program that never opens this still has a challenge on every athlete's home screen.

**Rookie Week** is for the athlete who has not started. Three steps: a first session, a second day, a third day,
all inside one week. It earns the Rookie Week badge (`scoring.BADGES`) and a note signed by the coach, which the
parents are emailed word for word like any other recognition. The week is any seven days, so an athlete who stalls
after day one can start again without being told they failed.

**The weekly challenge** is the same for everyone in the program and changes every Monday on a fixed rotation
(`TEMPLATES`). Everyone who clears it earns it. Nobody is ranked, and nobody's result is shown to anybody else.

**The weekly team goal** is a `team_goals` row made for each team each Monday: how many players train on
`TEAM_BAR_DAYS` days. The target is last week's count plus a step, so it is always one stretch away, never the whole
roster at once. A coach may type a reward once (`set_reward`); it rides on every week's goal until changed. No reward
is ever invented here: a promise made to a team in a coach's name has to be one the coach made.

What every challenge counts is days, sessions and drills recorded. None counts reps, so a camera that missed a few
cannot cost anyone a challenge, and the athlete with the most free time has no edge.
"""
from __future__ import annotations

import logging
import math
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import clock
from . import team_goals

log = logging.getLogger(__name__)

#: Days it takes to finish Rookie Week, and the span they must fall inside.
ROOKIE_DAYS = 3
ROOKIE_SPAN = 7
ROOKIE_BADGE = "rookie_week"
#: The finished card stays on the home screen this long, then makes room.
ROOKIE_SHOW_DAYS = 7

#: The personal bar of the automatic team goal. Two, not three: this goal exists to get a new player to turn up.
TEAM_BAR_DAYS = 2
#: A "team" of one or two is a family or a test, and a shared goal for it is just a personal one with a crowd's name.
MIN_TEAM = 3
TEAM_GOAL_TITLE = "This week's team goal"
REWARD_MAX = 120

KIND = "challenge"
_DAY = "local_day(COALESCE(completed_at, submitted_at))"


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    #: What the athlete is asked to do, as a sentence that ends "by Sunday".
    ask: str
    #: 'days' | 'sessions' | 'drills' | 'sport'
    measure: str
    need: int
    unit: str


TEMPLATES: tuple[Template, ...] = (
    Template("days_3", "Three Day Week", "Train on 3 different days", "days", 3, "day"),
    Template("drills_3", "Mix It Up", "Do 3 different drills", "drills", 3, "drill"),
    Template("sport_4", "Stick Work Week", "Do 4 stick work sessions", "sport", 4, "stick work session"),
    Template("sessions_5", "Five Alive", "Finish 5 sessions", "sessions", 5, "session"),
    Template("days_4", "Four Day Week", "Train on 4 different days", "days", 4, "day"),
)

_ROOKIE_NOTES = (
    "{first_name}, three days inside a week. That is Rookie Week done, and it is the hardest week there is.",
    "Rookie Week finished, {first_name}. You started and then you came back twice. That second part is the one that counts.",
    "{first_name}, that is three days in your first week. Most people never get past one.",
    "Three days, {first_name}. Rookie Week is yours. Now it is a habit and not a try.",
    "{first_name}, you finished Rookie Week. I saw every one of those three days.",
    "That is Rookie Week, {first_name}. Three days of work nobody made you do.",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def week_start(today: date) -> date:
    return today - timedelta(days=today.weekday())


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def template_for(sport: str, monday: date) -> Template:
    """This week's challenge. The same for a whole program, and a different one next Monday."""
    pool = [t for t in TEMPLATES if t.measure != "sport" or sport == "lacrosse"]
    return pool[(monday.toordinal() // 7) % len(pool)]


def _sport(conn: sqlite3.Connection, athlete_id: int) -> str:
    row = conn.execute(
        "SELECT o.sport FROM organizations o JOIN users u ON u.org_id = o.id WHERE u.id = ?", (athlete_id,)).fetchone()
    return (row["sport"] if row and row["sport"] else "lacrosse")


def _measured(conn: sqlite3.Connection, athlete_id: int, start: date, end: date) -> dict[str, int]:
    row = conn.execute(
        f"SELECT COUNT(DISTINCT {_DAY}) AS days, COUNT(*) AS sessions, COUNT(DISTINCT drill_key) AS drills, "
        "COALESCE(SUM(CASE WHEN substr(drill_key, 1, 4) <> 'gen_' THEN 1 ELSE 0 END), 0) AS sport "
        f"FROM sessions WHERE athlete_id = ? AND status = 'counted' AND {_DAY} BETWEEN ? AND ?",
        (athlete_id, start.isoformat(), end.isoformat())).fetchone()
    return {k: int(row[k]) for k in ("days", "sessions", "drills", "sport")}


# ---------------------------------------------------------------------------
# Rookie Week
# ---------------------------------------------------------------------------

def best_week_days(conn: sqlite3.Connection, athlete_id: int) -> int:
    """The most different days this athlete has trained inside any one week, up to `ROOKIE_DAYS`."""
    days = [date.fromisoformat(r["d"]) for r in conn.execute(
        f"SELECT DISTINCT {_DAY} AS d FROM sessions WHERE athlete_id = ? AND status = 'counted' ORDER BY d", (athlete_id,))
        if r["d"]]
    best = 0
    for i, first in enumerate(days):
        inside = sum(1 for d in days[i:i + ROOKIE_DAYS] if (d - first).days < ROOKIE_SPAN)
        best = max(best, inside)
    return min(best, ROOKIE_DAYS)


def rookie(conn: sqlite3.Connection, athlete_id: int, today: date | None = None) -> dict[str, Any] | None:
    """An athlete's Rookie Week card, or None once it has been done for a while."""
    today = today or clock.today()
    badge = conn.execute(
        "SELECT awarded_at FROM badges WHERE athlete_id = ? AND badge_key = ?", (athlete_id, ROOKIE_BADGE)).fetchone()
    if badge is not None:
        earned_on = clock.sql_local_day(badge["awarded_at"]) or today.isoformat()
        if (today - date.fromisoformat(earned_on)).days >= ROOKIE_SHOW_DAYS:
            return None
        have = ROOKIE_DAYS
    else:
        have = min(ROOKIE_DAYS, _measured(conn, athlete_id, today - timedelta(days=ROOKIE_SPAN - 1), today)["days"])
    done = have >= ROOKIE_DAYS
    if done:
        note = "Rookie Week done. The badge is yours."
    elif have == 0:
        note = "Do one session today and Rookie Week starts."
    else:
        left = ROOKIE_DAYS - have
        note = f"{_plural(left, 'more day')} this week and the Rookie Week badge is yours."
    labels = ("First session", "A second day", "A third day")
    return {
        "title": "Rookie Week", "ask": "Train on 3 different days inside one week.", "have": have, "need": ROOKIE_DAYS,
        "done": done, "note": note, "steps": [{"label": label, "done": i < have} for i, label in enumerate(labels)],
    }


# ---------------------------------------------------------------------------
# The weekly challenge
# ---------------------------------------------------------------------------

def weekly(conn: sqlite3.Connection, athlete_id: int, today: date | None = None) -> dict[str, Any]:
    """This week's challenge and how far this athlete is into it. Theirs only."""
    today = today or clock.today()
    monday = week_start(today)
    sunday = monday + timedelta(days=6)
    t = template_for(_sport(conn, athlete_id), monday)
    have = min(t.need, _measured(conn, athlete_id, monday, sunday)[t.measure])
    done = have >= t.need
    days_left = (sunday - today).days
    when = "today" if days_left == 0 else "by Sunday"
    if done:
        note = "Done. You earned this week's challenge."
    else:
        note = f"{_plural(t.need - have, 'more ' + t.unit)} {when} and it is yours."
    return {
        "key": t.key, "title": t.title, "ask": f"{t.ask} by Sunday.", "have": have, "need": t.need, "done": done,
        "week": monday.isoformat(), "ends_on": sunday.isoformat(), "days_left": days_left, "note": note,
        "earned_so_far": wins(conn, athlete_id),
    }


def wins(conn: sqlite3.Connection, athlete_id: int) -> int:
    """How many weekly challenges this athlete has earned."""
    return int(conn.execute(
        "SELECT COUNT(*) AS n FROM challenge_wins WHERE athlete_id = ? AND kind = 'weekly'", (athlete_id,)).fetchone()["n"])


def _record(conn: sqlite3.Connection, athlete_id: int, kind: str, period: str, key: str) -> bool:
    """Write the win down. False if it was already there, which is what makes every award safe to repeat."""
    try:
        conn.execute(
            "INSERT INTO challenge_wins(athlete_id, kind, period, challenge_key, earned_at) VALUES (?,?,?,?,?)",
            (athlete_id, kind, period, key, _now_iso()))
    except sqlite3.IntegrityError:
        return False
    conn.commit()
    return True


def _coach_name(conn: sqlite3.Connection, athlete_id: int) -> str:
    row = conn.execute(
        "SELECT u.display_name FROM team_staff ts JOIN users u ON u.id = ts.user_id "
        "JOIN team_members tm ON tm.team_id = ts.team_id WHERE tm.user_id = ? AND u.active = 1 "
        "ORDER BY ts.created_at LIMIT 1", (athlete_id,)).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT d.display_name FROM users d JOIN users a ON a.org_id = d.org_id "
            "WHERE a.id = ? AND d.role = 'director' AND d.active = 1 ORDER BY d.id LIMIT 1", (athlete_id,)).fetchone()
    return (row["display_name"] if row and row["display_name"] else "Your coach")


def settle(conn: sqlite3.Connection, athlete_id: int, today: date | None = None) -> list[str]:
    """Hand this athlete whatever they have just earned. Safe to call after every session and from the hourly job."""
    from . import notifications as notify

    today = today or clock.today()
    earned: list[str] = []
    has_badge = conn.execute(
        "SELECT 1 FROM badges WHERE athlete_id = ? AND badge_key = ?", (athlete_id, ROOKIE_BADGE)).fetchone() is not None
    if has_badge and _record(conn, athlete_id, "rookie", "", ROOKIE_BADGE):
        name = conn.execute("SELECT display_name FROM users WHERE id = ?", (athlete_id,)).fetchone()["display_name"] or ""
        first = name.split()[0] if name.split() else "there"
        coach = _coach_name(conn, athlete_id)
        body = _ROOKIE_NOTES[athlete_id % len(_ROOKIE_NOTES)].replace("{first_name}", first)
        notify.enqueue(conn, athlete_id, notify.Kind.RECOGNITION, f"{coach} noticed", body, link="/app/capture.html",
                       dedupe_key="recognition:rookie_week", from_name=coach)
        earned.append(ROOKIE_BADGE)

    mine = weekly(conn, athlete_id, today)
    if mine["done"] and _record(conn, athlete_id, "weekly", mine["week"], mine["key"]):
        total = wins(conn, athlete_id)
        notify.enqueue(
            conn, athlete_id, KIND, f"Challenge complete: {mine['title']}",
            f"{mine['ask'][:-1]}: done. That is {_plural(total, 'weekly challenge')} earned.",
            link="/app/capture.html", dedupe_key=f"challenge_won:{mine['week']}")
        earned.append(mine["key"])

    for row in conn.execute("SELECT team_id FROM team_members WHERE user_id = ?", (athlete_id,)).fetchall():
        settle_team(conn, int(row["team_id"]), today)
    return earned


# ---------------------------------------------------------------------------
# The weekly team goal
# ---------------------------------------------------------------------------

def _roster(conn: sqlite3.Connection, team_id: int) -> list[int]:
    return [int(r["id"]) for r in conn.execute(
        "SELECT u.id FROM team_members tm JOIN users u ON u.id = tm.user_id "
        "WHERE tm.team_id = ? AND u.role = 'athlete' AND u.active = 1 ORDER BY u.id", (team_id,))]


def auto_target(conn: sqlite3.Connection, team_id: int, monday: date) -> int:
    """How many players this week's goal asks for: last week's count plus a step, never more than the roster.

    A target of the whole roster on a team where two players train is a goal nobody believes. One stretch past what
    the team just did is a goal a team can see itself reaching, and it climbs by itself as they do.
    """
    roster = _roster(conn, team_id)
    if len(roster) < MIN_TEAM:
        return 0
    last_monday = monday - timedelta(days=7)
    cleared = sum(
        1 for a in roster
        if _measured(conn, a, last_monday, last_monday + timedelta(days=6))["days"] >= TEAM_BAR_DAYS)
    step = max(2, math.ceil(len(roster) * 0.1))
    return min(len(roster), max(3, cleared + step))


def ensure_team_goal(conn: sqlite3.Connection, team_id: int, today: date | None = None) -> int | None:
    """Make this week's team goal if the team does not have one yet. Returns its id, or None for a team under `MIN_TEAM` players.

    A goal a coach closed stays closed: the check is for any automatic goal that week, live or not, so closing one is
    how a coach skips a week.
    """
    today = today or clock.today()
    monday = week_start(today)
    row = conn.execute(
        "SELECT id FROM team_goals WHERE team_id = ? AND auto = 1 AND starts_on = ?", (team_id, monday.isoformat())).fetchone()
    if row is not None:
        return int(row["id"])
    team = conn.execute("SELECT org_id, COALESCE(goal_reward, '') AS reward FROM teams WHERE id = ?", (team_id,)).fetchone()
    target = auto_target(conn, team_id, monday) if team is not None else 0
    if target < 1:
        return None
    cur = conn.execute(
        "INSERT INTO team_goals(org_id, team_id, created_by, title, target_athletes, per_athlete_days, "
        "per_athlete_sessions, starts_on, ends_on, created_at, auto, reward) VALUES (?,?,NULL,?,?,?,0,?,?,?,1,?)",
        (team["org_id"], team_id, TEAM_GOAL_TITLE, target, TEAM_BAR_DAYS, monday.isoformat(),
         (monday + timedelta(days=6)).isoformat(), _now_iso(), team["reward"]))
    conn.commit()
    return int(cur.lastrowid)


def set_reward(conn: sqlite3.Connection, team_id: int, reward: str) -> str:
    """What the coach has promised the team for reaching the weekly goal. Kept for every week until changed."""
    text = " ".join((reward or "").split())[:REWARD_MAX]
    conn.execute("UPDATE teams SET goal_reward = ? WHERE id = ?", (text, team_id))
    conn.execute(
        "UPDATE team_goals SET reward = ? WHERE team_id = ? AND auto = 1 AND active = 1 AND met_at IS NULL AND ends_on >= ?",
        (text, team_id, clock.today().isoformat()))
    conn.commit()
    return text


def settle_team(conn: sqlite3.Connection, team_id: int, today: date | None = None) -> bool:
    """Tell the team, once, that this week's goal has been reached."""
    from . import notifications as notify

    today = today or clock.today()
    row = conn.execute(
        "SELECT g.id, t.name AS team FROM team_goals g JOIN teams t ON t.id = g.team_id "
        "WHERE g.team_id = ? AND g.auto = 1 AND g.active = 1 AND g.met_at IS NULL AND g.starts_on = ?",
        (team_id, week_start(today).isoformat())).fetchone()
    if row is None:
        return False
    goal = team_goals.get(conn, int(row["id"]), today)
    if goal is None or not goal.met:
        return False
    conn.execute("UPDATE team_goals SET met_at = ? WHERE id = ? AND met_at IS NULL", (_now_iso(), goal.id))
    conn.commit()
    did = f"{_plural(goal.counted, 'player')} trained on {_plural(goal.per_athlete_days, 'day')} this week."
    reward = f" The reward from your coach: {goal.reward}." if goal.reward else ""
    for athlete_id in _roster(conn, team_id):
        notify.enqueue(conn, athlete_id, KIND, "Team goal reached", f"{row['team']} got there. {did}{reward}",
                       link="/app/capture.html", dedupe_key=f"team_goal_met:{goal.id}")
    owed = f" You promised: {goal.reward}." if goal.reward else ""
    staff = conn.execute(
        "SELECT u.id FROM users u WHERE u.active = 1 AND u.org_id = ? AND (u.role = 'director' OR u.id IN "
        "(SELECT user_id FROM team_staff WHERE team_id = ?))", (goal.org_id, team_id)).fetchall()
    for person in staff:
        notify.enqueue(conn, int(person["id"]), KIND, f"{row['team']} reached this week's team goal", f"{did}{owed}",
                       link="/app/coach.html", dedupe_key=f"team_goal_met:{goal.id}")
    return True


def announce(conn: sqlite3.Connection, team_id: int, today: date | None = None) -> int:
    """Put this week's challenge and team goal in front of every athlete on the team, once a week."""
    from . import notifications as notify

    today = today or clock.today()
    monday = week_start(today)
    goal_id = ensure_team_goal(conn, team_id, today)
    goal = team_goals.get(conn, goal_id, today) if goal_id else None
    made = 0
    for athlete_id in _roster(conn, team_id):
        t = template_for(_sport(conn, athlete_id), monday)
        body = f"{t.ask} by Sunday."
        if goal is not None and goal.active:
            body += f" Team goal: {_plural(goal.target_athletes, 'player')} train on {_plural(goal.per_athlete_days, 'day')}."
            if goal.reward:
                body += f" Reward from your coach: {goal.reward}."
        if notify.enqueue(conn, athlete_id, KIND, f"This week's challenge: {t.title}", body, link="/app/capture.html",
                          dedupe_key=f"challenge_new:{monday.isoformat()}"):
            made += 1
    return made


def sweep(conn: sqlite3.Connection, today: date | None = None) -> dict[str, int]:
    """The hourly pass: every team has this week's goal and has heard about the week, and nothing earned is waiting.

    This is what makes the whole thing run without anybody on staff touching it. Every step is deduped, so an hourly
    run costs a few reads once the week is set up.
    """
    today = today or clock.today()
    monday = week_start(today)
    stats = {"announced": 0, "earned": 0, "team_goals_met": 0}
    for team in conn.execute("SELECT id FROM teams ORDER BY id").fetchall():
        try:
            stats["announced"] += announce(conn, int(team["id"]), today)
        except Exception:  # noqa: BLE001 - one team's fault must not cost the others their week
            log.exception("weekly challenge announce failed for team %s", team["id"])
    active = conn.execute(
        f"SELECT DISTINCT athlete_id FROM sessions WHERE status = 'counted' AND {_DAY} >= ?",
        ((monday - timedelta(days=ROOKIE_SPAN)).isoformat(),)).fetchall()
    for row in active:
        try:
            stats["earned"] += len(settle(conn, int(row["athlete_id"]), today))
        except Exception:  # noqa: BLE001
            log.exception("challenge settle failed for athlete %s", row["athlete_id"])
    stats["team_goals_met"] = int(conn.execute(
        "SELECT COUNT(*) AS n FROM team_goals WHERE auto = 1 AND starts_on = ? AND met_at IS NOT NULL",
        (monday.isoformat(),)).fetchone()["n"])
    return stats


def coach_view(conn: sqlite3.Connection, team_id: int, today: date | None = None) -> dict[str, Any]:
    """What a coach sees: this week's challenge, how many have earned it, and the reward on file. Counts, no names."""
    today = today or clock.today()
    monday = week_start(today)
    roster = _roster(conn, team_id)
    team = conn.execute(
        "SELECT t.name, COALESCE(t.goal_reward, '') AS reward, o.sport FROM teams t JOIN organizations o ON o.id = t.org_id "
        "WHERE t.id = ?", (team_id,)).fetchone()
    t = template_for((team["sport"] if team and team["sport"] else "lacrosse"), monday)
    marks = ",".join("?" * len(roster)) or "NULL"
    earned = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM challenge_wins WHERE kind = 'weekly' AND period = ? AND athlete_id IN ({marks})",
        (monday.isoformat(), *roster)).fetchone()["n"])
    rookies = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM badges WHERE badge_key = ? AND athlete_id IN ({marks})",
        (ROOKIE_BADGE, *roster)).fetchone()["n"])
    return {
        "team_id": team_id, "team": team["name"] if team else "", "players": len(roster),
        "weekly": {"title": t.title, "ask": f"{t.ask} by Sunday.", "earned": earned,
                   "ends_on": (monday + timedelta(days=6)).isoformat()},
        "rookie": {"earned": rookies},
        "reward": team["reward"] if team else "",
    }
