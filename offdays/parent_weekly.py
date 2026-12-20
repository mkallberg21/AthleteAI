"""The weekly email a parent gets about their own child.

One email per child: a parent with two children gets two, so each can be read, forwarded to the child or kept by
itself. It goes out with the coaches' weekly report (Monday morning by the program's clock) and covers the same week.

The rules, and why:

**Every line is a count of something recorded.** Days, sessions, drills. Nothing here grades the child, and the
"where there is room" lines are things a family can act on next week. Doing more reps than the time before is said
as a count of days, under what went well; doing fewer is never said.

**The team comparison is on days trained, and only that.** Days trained is the part a family controls and the one
number a camera cannot miscount, so it is the one a parent will not argue with a coach about. It is a quarter of the
team, never a rank or an exact percentile, and it is shown only on a team large enough that a quarter does not point
at a child (`MIN_TEAM`). No other player is named and no other player's number appears.

**It never says how many of the team are training.** A parent of a child who has not trained is told that teammates
trained this week, when that is true, and how to start. That is the urgency. A count would tell every family how
far along the whole program is, which is the director's business and not theirs.

**It says what the numbers are not.** Practice, games and anything done away from the app are not in it, and a
camera can miss reps. Said in every email, so a number that looks low is read as "what the app saw" first.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from . import beat_last
from . import clock
from . import guardians
from .digest import ACCENT, CARD, FONT, INK, LINE, MUTED, PAPER, _esc, last_complete_week
from .drills import DRILLS_BY_KEY

#: A team with fewer active players than this gets no comparison: a quarter of six children is one or two of them.
MIN_TEAM = 8

#: Read from the top down. Index 0 is the best.
BANDS = ("Top quarter", "Upper half", "Lower half", "Bottom quarter")

_DAY = "COALESCE(completed_at, submitted_at)"


@dataclass
class WeekStats:
    days: list[str] = field(default_factory=list)
    sessions: int = 0
    minutes: int = 0
    reps: int = 0
    #: drill key -> {"sessions", "reps", "hold_s"}
    drills: dict[str, dict[str, int]] = field(default_factory=dict)
    #: Sessions of a drill from the program's own sport ("lax_..."), as against general strength and fitness.
    sport_sessions: int = 0


@dataclass
class Week:
    athlete_id: int
    display_name: str
    first_name: str
    start: date
    end: date
    team_name: str = ""
    sport: str = ""
    current: WeekStats = field(default_factory=WeekStats)
    previous: WeekStats = field(default_factory=WeekStats)
    #: Has this athlete ever had a counted session?
    ever_trained: bool = False
    #: Has this athlete ever signed in on a phone?
    signed_in: bool = False
    #: Has a parent said yes to training? Without it there is no sign-in link to give.
    said_yes: bool = False
    #: A NEW sign-in link for the athlete, put in by `send` only. Making one retires the last, so a preview never does.
    signin_link: str = ""
    #: Index into BANDS, or None when there is nothing fair to say.
    band: int | None = None
    #: Did any OTHER player on the team train this week? A yes or no, never a count.
    teammates_trained: bool = False
    badges: list[str] = field(default_factory=list)
    said: list[dict[str, str]] = field(default_factory=list)
    film_clips: int = 0
    #: Days this week with more reps of a drill than the last day on that drill (beat_last.py). Good news only.
    beat_days: int = 0
    headline: str = ""
    went_well: list[str] = field(default_factory=list)
    room: list[str] = field(default_factory=list)

    @property
    def week_label(self) -> str:
        return f"{self.start.strftime('%b')} {self.start.day} to {self.end.strftime('%b')} {self.end.day}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "athlete_id": self.athlete_id, "display_name": self.display_name, "team_name": self.team_name,
            "week_start": self.start.isoformat(), "week_end": self.end.isoformat(), "week_label": self.week_label,
            "days": self.current.days, "sessions": self.current.sessions, "minutes": self.current.minutes,
            "reps": self.current.reps, "headline": self.headline, "went_well": self.went_well, "room": self.room,
            "band": BANDS[self.band] if self.band is not None else None, "subject": subject_line(self),
        }


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _drill_name(key: str) -> str:
    spec = DRILLS_BY_KEY.get(key)
    return spec.name if spec else key.replace("_", " ").title()


def _measure(conn: sqlite3.Connection, athlete_id: int, start: date, end: date) -> WeekStats:
    rows = conn.execute(
        f"SELECT local_day({_DAY}) AS d, drill_key, COUNT(*) AS n, COALESCE(SUM(reps_total), 0) AS reps, "
        f"COALESCE(SUM(duration_ms), 0) AS ms, COALESCE(SUM(hold_ms), 0) AS hold FROM sessions "
        f"WHERE athlete_id = ? AND status = 'counted' AND local_day({_DAY}) BETWEEN ? AND ? GROUP BY 1, 2 ORDER BY 1",
        (athlete_id, start.isoformat(), end.isoformat()),
    ).fetchall()
    stats = WeekStats()
    for r in rows:
        d = stats.drills.setdefault(r["drill_key"], {"sessions": 0, "reps": 0, "hold_s": 0})
        d["sessions"] += int(r["n"])
        d["reps"] += int(r["reps"])
        d["hold_s"] += round(int(r["hold"]) / 1000)
        if not r["drill_key"].startswith("gen_"):
            stats.sport_sessions += int(r["n"])
    stats.days = sorted({r["d"] for r in rows})
    stats.sessions = sum(int(r["n"]) for r in rows)
    stats.minutes = round(sum(int(r["ms"]) for r in rows) / 60_000)
    stats.reps = sum(int(r["reps"]) for r in rows)
    return stats


def _team(conn: sqlite3.Connection, week: Week) -> None:
    """Fill in the team's name, whether teammates trained, and the band for days trained."""
    team = conn.execute(
        "SELECT t.id, t.name FROM team_members m JOIN teams t ON t.id = m.team_id WHERE m.user_id = ? ORDER BY t.id LIMIT 1",
        (week.athlete_id,),
    ).fetchone()
    if team is None:
        return
    week.team_name = team["name"]
    days = {int(r["id"]): 0 for r in conn.execute(
        "SELECT u.id FROM team_members m JOIN users u ON u.id = m.user_id "
        "WHERE m.team_id = ? AND u.role = 'athlete' AND u.active = 1", (team["id"],))}
    for r in conn.execute(
        f"SELECT s.athlete_id AS a, COUNT(DISTINCT local_day({_DAY})) AS n FROM sessions s "
        f"JOIN team_members m ON m.user_id = s.athlete_id AND m.team_id = ? "
        f"WHERE s.status = 'counted' AND local_day({_DAY}) BETWEEN ? AND ? GROUP BY 1",
        (team["id"], week.start.isoformat(), week.end.isoformat()),
    ):
        if int(r["a"]) in days:
            days[int(r["a"])] = int(r["n"])
    mine = days.get(week.athlete_id, 0)
    others = [n for a, n in days.items() if a != week.athlete_id]
    week.teammates_trained = any(others)
    # No band for a week with no training: "bottom quarter" for a child tied with everyone else on nothing is
    # both unkind and untrue. That week gets the plain fact and how to start.
    if mine and len(days) >= MIN_TEAM:
        ahead = sum(1 for n in others if n > mine) / len(others)
        week.band = 0 if ahead < 0.25 else 1 if ahead < 0.5 else 2 if ahead < 0.75 else 3


def _words(week: Week) -> None:
    first, cur, prev = week.first_name, week.current, week.previous
    nd, pd = len(cur.days), len(prev.days)
    well, room = week.went_well, week.room

    if not nd:
        week.headline = f"No training was recorded for {first} this week."
        if not week.ever_trained:
            room.append(f"{first} has not done a first session in 0FFDAYS yet.")
        elif pd:
            room.append(f"The week before had {_plural(pd, 'day')} of training, so this was a step back.")
        if week.teammates_trained:
            room.append(f"Players on {week.team_name} trained in 0FFDAYS this week. Every week {first} waits is work "
                        "those teammates have already put in.")
        if week.signed_in:
            room.append(f"Ten minutes is enough to get going: {first} opens 0FFDAYS on a phone, picks a drill and props the phone up.")
        elif not week.said_yes:
            room.append(f"{first} cannot sign in until you say yes to training. Open 0FFDAYS, say yes, and the page gives "
                        f"you {first}'s sign-in link.")
        elif week.signin_link:
            room.append(f"{first} has not signed in yet. The new sign-in link below is all {first} needs: send it to "
                        f"{first}'s phone.")
        else:
            room.append(f"{first} has not signed in yet. Each Monday's email brings a new sign-in link to send to "
                        f"{first}'s phone, and your 0FFDAYS parent page has one at any time.")
        return

    week.headline = f"{first} trained on {_plural(nd, 'day')} this week."
    if nd > pd:
        well.append(f"{first} trained on {_plural(nd, 'day')}, up from {pd} the week before.")
    elif nd == pd:
        well.append(f"{first} trained on {_plural(nd, 'day')}, the same as the week before.")
    if prev.sessions and cur.sessions > prev.sessions:
        well.append(f"{_plural(cur.sessions, 'session')} this week against {prev.sessions} the week before.")
    if len(cur.drills) >= 3:
        well.append(f"{first} worked on {len(cur.drills)} different drills, not the same one over and over.")
    if week.beat_days:
        well.append(f"On {_plural(week.beat_days, 'day')} {first} did more reps of a drill than the time before.")
    well.extend(f"Earned the {b} badge." for b in week.badges)
    if week.film_clips:
        well.append(f"Watched {_plural(week.film_clips, 'film clip')}.")

    if nd < pd:
        room.append(f"{_plural(nd, 'day')} of training this week, down from {pd} the week before.")
    if nd <= 2:
        names = " and ".join(date.fromisoformat(d).strftime("%A") for d in cur.days)
        room.append(f"All of it came on {names}. Shorter sessions on more days build the habit better than a lot on one or two.")
    if not cur.sport_sessions:
        skill = "stick work" if week.sport == "lacrosse" else f"{week.sport} drills" if week.sport else "sport drills"
        room.append(f"No {skill} was recorded this week. Everything was strength and fitness."
                    + (" The week before included some." if prev.sport_sessions else ""))


def build(conn: sqlite3.Connection, athlete_id: int, today: date | None = None, signin_link: str = "") -> Week | None:
    """Last complete week for one child, or None if we do not know them."""
    today = today or clock.today()
    start, end = last_complete_week(today)
    row = conn.execute(
        "SELECT u.display_name, u.last_seen_at, o.sport FROM users u JOIN organizations o ON o.id = u.org_id "
        "WHERE u.id = ? AND u.role = 'athlete' AND u.active = 1", (athlete_id,)).fetchone()
    if row is None:
        return None
    name = row["display_name"] or ""
    week = Week(athlete_id=athlete_id, display_name=name, first_name=name.split()[0] if name else "Your athlete",
                start=start, end=end, sport=(row["sport"] or "").lower())
    span = (athlete_id, start.isoformat(), end.isoformat())
    week.current = _measure(conn, athlete_id, start, end)
    week.previous = _measure(conn, athlete_id, start - timedelta(days=7), start - timedelta(days=1))
    week.ever_trained = conn.execute(
        "SELECT 1 FROM sessions WHERE athlete_id = ? AND status = 'counted' LIMIT 1", (athlete_id,)).fetchone() is not None
    week.signed_in = week.ever_trained or bool(row["last_seen_at"])
    week.said_yes = guardians.has_consent(conn, athlete_id, guardians.Scope.PARTICIPATION)
    week.signin_link = signin_link
    week.badges = [r["title"].replace("Badge unlocked: ", "") for r in conn.execute(
        "SELECT title FROM notifications WHERE user_id = ? AND kind = 'badge' AND is_copy = 0 "
        "AND local_day(created_at) BETWEEN ? AND ? ORDER BY id", span)]
    week.said = [{"title": r["title"], "body": r["body"]} for r in conn.execute(
        "SELECT title, body FROM notifications WHERE user_id = ? AND kind IN ('recognition', 'coach_message') AND is_copy = 0 "
        "AND local_day(created_at) BETWEEN ? AND ? ORDER BY id", span)]
    week.film_clips = int(conn.execute(
        "SELECT COUNT(DISTINCT clip_id) FROM clip_watches WHERE athlete_id = ? AND day BETWEEN ? AND ? AND unplayable = 0",
        span).fetchone()[0])
    week.beat_days = beat_last.days_beaten(conn, athlete_id, start, end)
    _team(conn, week)
    _words(week)
    return week


def subject_line(week: Week) -> str:
    """Names the child and the week. No number: a quiet week should not be a verdict in a notification preview."""
    return f"{week.first_name}'s week in 0FFDAYS: {week.week_label}"


# ---------------------------------------------------------------------------
# Rendering. The coaches' digest's palette and table shell, so it survives every mail client the digest does.
# ---------------------------------------------------------------------------

def _head(title: str) -> str:
    return (f'<div style="font-size:13px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;'
            f'color:{MUTED};margin-bottom:6px">{_esc(title)}</div>')


def _bullets(title: str, items: list[str], color: str) -> str:
    if not items:
        return ""
    rows = "".join(
        f'<tr><td style="padding:7px 0;border-bottom:1px solid {LINE};font-size:14px;color:{INK};line-height:1.5">'
        f'<span style="color:{color};font-weight:700">&#8226;</span> &nbsp;{_esc(i)}</td></tr>' for i in items)
    return (f'<tr><td style="padding:18px 22px 4px">{_head(title)}'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{rows}</table></td></tr>')


def _how_to_read(first: str) -> str:
    return (f"This is only the training {first} did in the 0FFDAYS app. Team practice, games, other sports and anything done "
            "without the app are not in it. Reps are counted by the phone's camera, which can miss some, so treat them as a "
            f"close guide and not an exact score. A session that was started but not finished is not counted. If a day looks "
            f"wrong, {first} can open the app and see what was saved.")


def _band_line(week: Week) -> str:
    return (f"For days trained, {week.first_name} was in the {BANDS[week.band].lower()} of {week.team_name} this week."
            if week.band is not None else "")


_LINK_NOTE = ("Send this to {first}'s phone. Opening it there signs {first} in, with nothing to type. It is a new "
              "link, so any sign-in link you were given before no longer works.")

BAND_NOTE = ("Measured on days trained only, because that is the part a family controls. No other player is named "
             "and no other player's numbers are shown, here or to any other family.")


def render_html(week: Week, open_url: str = "", unsubscribe: str = "") -> str:
    first, cur = week.first_name, week.current

    def cell(value: Any, label: str) -> str:
        return (f'<td width="25%" align="center" style="padding:10px 2px"><div style="font-size:24px;font-weight:800;'
                f'color:{INK};line-height:1.1">{_esc(str(value))}</div><div style="font-size:11px;color:{MUTED};'
                f'text-transform:uppercase;letter-spacing:.06em;margin-top:3px">{_esc(label)}</div></td>')

    strip = ""
    for i in range(7):
        d = week.start + timedelta(days=i)
        on = d.isoformat() in cur.days
        strip += (f'<td width="14%" align="center" style="padding:4px 2px"><div style="font-size:11px;color:{MUTED}">'
                  f'{d.strftime("%a")}</div><div style="margin:5px auto 0;width:30px;height:30px;line-height:30px;'
                  f'border-radius:15px;font-size:13px;font-weight:700;background:{ACCENT if on else PAPER};'
                  f'color:{"#ffffff" if on else MUTED};border:1px solid {ACCENT if on else LINE}">{d.day}</div></td>')

    drills = ""
    for key, d in sorted(cur.drills.items(), key=lambda kv: (-kv[1]["sessions"], kv[0])):
        did = _plural(d["reps"], "rep") if d["reps"] else (f"held {d['hold_s']} seconds" if d["hold_s"] else "timed")
        drills += (f'<tr><td style="padding:7px 0;border-bottom:1px solid {LINE};font-size:14px;color:{INK}">'
                   f'{_esc(_drill_name(key))}</td><td align="right" style="padding:7px 0;border-bottom:1px solid {LINE};'
                   f'font-size:14px;color:{MUTED}">{_plural(d["sessions"], "session")}, {did}</td></tr>')
    drills_block = (f'<tr><td style="padding:18px 22px 4px">{_head("What " + first + " worked on")}'
                    f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{drills}</table></td></tr>'
                    ) if drills else ""

    band_block = ""
    if week.band is not None:
        cells = "".join(
            f'<td width="25%" align="center" style="padding:9px 2px;font-size:12px;font-weight:700;'
            f'border:1px solid {ACCENT if i == week.band else LINE};background:{ACCENT if i == week.band else PAPER};'
            f'color:{"#ffffff" if i == week.band else MUTED}">{b}</td>'
            for i, b in reversed(list(enumerate(BANDS))))
        band_block = (
            f'<tr><td style="padding:18px 22px 4px">{_head("Next to the rest of " + week.team_name)}'
            f'<div style="font-size:14px;color:{INK};line-height:1.5">{_esc(_band_line(week))}</div>'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin-top:10px"><tr>{cells}</tr></table>'
            f'<div style="font-size:12px;color:{MUTED};margin-top:8px;line-height:1.5">{_esc(BAND_NOTE)}</div></td></tr>')

    link_block = ""
    if week.signin_link:
        from . import mailer

        link_title = first + "'s sign-in link"
        link_block = (
            f'<tr><td style="padding:18px 22px 4px">{_head(link_title)}'
            f'<div style="font-size:14px;color:{INK};line-height:1.5">{_esc(_LINK_NOTE.format(first=first))}</div>'
            f'<div style="margin-top:12px"><a href="{_esc(week.signin_link)}" style="display:inline-block;background:{ACCENT};'
            f'color:#ffffff;font-weight:700;font-size:14px;text-decoration:none;padding:11px 18px;border-radius:8px">'
            f'Sign {_esc(first)} in</a></div>{mailer.link_fallback_html(week.signin_link)}</td></tr>')
    button = (f'<tr><td style="padding:16px 22px 0"><a href="{_esc(open_url)}" style="display:inline-block;background:{ACCENT};'
              f'color:#ffffff;font-weight:700;font-size:14px;text-decoration:none;padding:11px 18px;border-radius:8px">'
              f'Open 0FFDAYS</a></td></tr>') if open_url else ""
    stop = f' <a href="{_esc(unsubscribe)}" style="color:{MUTED}">Stop these emails</a>.' if unsubscribe else ""
    eyebrow = f"Week of {week.week_label}" + (f" &middot; {_esc(week.team_name)}" if week.team_name else "")

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{_esc(subject_line(week))}</title></head>
<body style="margin:0;padding:0;background:{PAPER};font-family:{FONT}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{PAPER};padding:20px 10px">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0"
       style="max-width:600px;width:100%;background:{CARD};border:1px solid {LINE};border-radius:12px;overflow:hidden">
  <tr><td style="padding:22px 22px 16px;border-bottom:2px solid {INK}">
    <div style="font-size:11px;font-weight:700;letter-spacing:.14em;text-transform:uppercase;color:{ACCENT}">{eyebrow}</div>
    <div style="font-size:24px;font-weight:800;color:{INK};margin-top:6px;line-height:1.15">{_esc(week.display_name)}</div>
    <div style="font-size:13px;color:{MUTED};margin-top:6px">Off-field training recorded in 0FFDAYS. For {_esc(first)}'s family only.</div>
  </td></tr>
  <tr><td style="padding:16px 22px 0"><div style="font-size:15px;color:{INK};line-height:1.55">{_esc(week.headline)}</div></td></tr>
  <tr><td style="padding:6px 12px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
    {cell(f"{len(cur.days)} of 7", "days trained")}{cell(cur.sessions, "sessions")}{cell(cur.minutes, "minutes")}{cell(cur.reps, "reps")}
  </tr></table></td></tr>
  <tr><td style="padding:6px 16px 4px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{strip}</tr></table></td></tr>
  {_bullets("What went well", week.went_well, ACCENT)}
  {_bullets("Where there is room" if cur.days else "Getting started", week.room, MUTED)}
  {link_block}
  {button if not cur.days and not week.signin_link else ""}
  {drills_block}
  {_bullets("What the coaches said", [f"{s['title']}: {s['body']}" for s in week.said], ACCENT)}
  {band_block}
  <tr><td style="padding:18px 22px 6px">
    <div style="background:{PAPER};border:1px solid {LINE};border-radius:8px;padding:12px 14px;font-size:13px;color:{INK};line-height:1.55">
      <b>How to read these numbers.</b> {_esc(_how_to_read(first))}</div>
  </td></tr>
  <tr><td style="padding:12px 22px 22px"><div style="font-size:12px;color:{MUTED};line-height:1.6">
    You get this because you are signed up as {_esc(first)}'s parent. The coaches see the same numbers on their dashboard.{stop}</div></td></tr>
</table>
</td></tr></table>
</body></html>"""


def render_text(week: Week, open_url: str = "", unsubscribe: str = "") -> str:
    first, cur = week.first_name, week.current
    lines = [f"{week.display_name.upper()}: WEEK OF {week.week_label.upper()}" + (f" ({week.team_name})" if week.team_name else ""),
             f"Off-field training recorded in 0FFDAYS. For {first}'s family only.", "", week.headline,
             f"{len(cur.days)} of 7 days trained, {_plural(cur.sessions, 'session')}, {_plural(cur.minutes, 'minute')}, {_plural(cur.reps, 'rep')}.", ""]
    for title, items in (("WHAT WENT WELL", week.went_well),
                         ("WHERE THERE IS ROOM" if cur.days else "GETTING STARTED", week.room)):
        if items:
            lines += [title, *[f"  * {i}" for i in items], ""]
    if week.signin_link:
        lines += [f"{first.upper()}'S SIGN-IN LINK", _LINK_NOTE.format(first=first), week.signin_link, ""]
    elif not cur.days and open_url:
        lines += [f"Open 0FFDAYS: {open_url}", ""]
    if cur.drills:
        lines.append(f"WHAT {first.upper()} WORKED ON")
        for key, d in sorted(cur.drills.items(), key=lambda kv: (-kv[1]["sessions"], kv[0])):
            did = _plural(d["reps"], "rep") if d["reps"] else (f"held {d['hold_s']} seconds" if d["hold_s"] else "timed")
            lines.append(f"  * {_drill_name(key)}: {_plural(d['sessions'], 'session')}, {did}")
        lines.append("")
    if week.said:
        lines += ["WHAT THE COACHES SAID", *[f"  * {s['title']}: {s['body']}" for s in week.said], ""]
    if week.band is not None:
        lines += [f"NEXT TO THE REST OF {week.team_name.upper()}", _band_line(week), BAND_NOTE, ""]
    lines += ["HOW TO READ THESE NUMBERS", _how_to_read(first), "",
              f"You get this because you are signed up as {first}'s parent. The coaches see the same numbers on their dashboard."]
    if unsubscribe:
        lines.append(f"Stop these emails: {unsubscribe}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------

def _will_go(conn: sqlite3.Connection, pair: sqlite3.Row, key: str) -> bool:
    """Would the mailer take this one? Asked BEFORE a new sign-in link is made, because making one retires the last:
    a link made for an email that is then not sent would leave the family with no working link at all."""
    from . import mailer

    email = pair["email"] or ""
    return (mailer.looks_like_email(email) and not mailer.is_suppressed(conn, email)
            and mailer.wants(conn, int(pair["guardian_id"]), mailer.Kind.GUARDIAN_DIGEST)
            and conn.execute("SELECT 1 FROM email_outbox WHERE dedupe_key = ?", (key,)).fetchone() is None)


def _new_signin_link(conn: sqlite3.Connection, pair: sqlite3.Row, week: Week, start: date) -> str:
    """A new sign-in link for an athlete who has never signed in, for the parent to pass on. Empty when there is none
    to give: the athlete is already in (a new link would sign their phone out), no parent has said yes, or another
    parent's email for this athlete already carried this week's link (a second one would kill the first)."""
    if week.signed_in or not week.said_yes:
        return ""
    athlete_id = int(pair["athlete_id"])
    if conn.execute("SELECT 1 FROM email_outbox WHERE dedupe_key LIKE ? LIMIT 1",
                    (f"parent_week:%:{athlete_id}:{start.isoformat()}",)).fetchone():
        return ""
    before = conn.execute("SELECT link_sent_at FROM users WHERE id = ?", (athlete_id,)).fetchone()["link_sent_at"]
    try:
        link = guardians.athlete_signin_link(conn, int(pair["guardian_id"]), athlete_id)["link"]
    except guardians.GuardianError:
        return ""
    # "Link sent" on the director's Families tab means the PARENT asked for the link. An email that carried one does
    # not show the parent passed it on, so the athlete's place on that board is left where it was.
    conn.execute("UPDATE users SET link_sent_at = ? WHERE id = ?", (before, athlete_id))
    conn.commit()
    return link


def send(conn: sqlite3.Connection, today: date | None = None, dry_run: bool = False) -> dict[str, int]:
    """Queue last week's email for every parent, one per child. Safe to run repeatedly: deduped on parent, child, week.

    Nothing is queued for a program whose email is on hold, and releasing the hold later sends no backlog. A parent
    who switched weekly email off, or whose address bounced, is skipped by the mailer.
    """
    from . import mailer
    from .config import CONFIG

    today = today or clock.today()
    start, _ = last_complete_week(today)
    open_url = f"{CONFIG.app_base_url.rstrip('/')}/app/parent.html" if CONFIG.app_base_url else ""
    stats = {"composed": 0, "queued": 0, "not_queued": 0}
    pairs = conn.execute(
        "SELECT DISTINCT g.guardian_id, g.athlete_id, p.email, a.org_id FROM guardians g "
        "JOIN users a ON a.id = g.athlete_id JOIN users p ON p.id = g.guardian_id "
        "WHERE a.role = 'athlete' AND a.active = 1 AND p.active = 1 ORDER BY g.guardian_id, g.athlete_id"
    ).fetchall()
    for pair in pairs:
        week = build(conn, int(pair["athlete_id"]), today)
        if week is None:
            continue
        stats["composed"] += 1
        if dry_run or mailer.mail_held(conn, pair["org_id"]):
            stats["not_queued"] += 1
            continue
        key = f"parent_week:{pair['guardian_id']}:{pair['athlete_id']}:{start.isoformat()}"
        if not _will_go(conn, pair, key):
            stats["not_queued"] += 1
            continue
        link = _new_signin_link(conn, pair, week, start)
        if link:
            week = build(conn, int(pair["athlete_id"]), today, signin_link=link)
        unsubscribe = mailer.unsubscribe_url(int(pair["guardian_id"]), mailer.Kind.GUARDIAN_DIGEST)
        queued = mailer.enqueue(
            conn, to_email=pair["email"] or "", subject=subject_line(week),
            html=render_html(week, open_url, unsubscribe), text=render_text(week, open_url, unsubscribe),
            kind=mailer.Kind.GUARDIAN_DIGEST,
            dedupe_key=key,
            user_id=int(pair["guardian_id"]),
        )
        stats["queued" if queued else "not_queued"] += 1
    return stats
