"""Game of the week: one lacrosse game on TV, sent to a team from the program the day before it is played.

Off until someone turns it on. A director turns it on for the program, a coach for a team. Whoever turns it on says
which games the team is sent: men's or women's.

How a week goes, with nobody on staff touching it:

1. **The schedule is read** twice a day from ESPN's public scoreboard (men's college, women's college, PLL, NLL;
   international games sit in the PLL feed), and repeats of games from ESPN's own TV guide. Nothing about any
   person is sent to ESPN: both are plain reads of a public page. Both are unofficial and can change or vanish.
2. **Two days before a game, the week's game is chosen.** Each day the best game left in the week is worked out;
   when the best one is two days off, it becomes the pick. One pick a week for men's games and one for women's.
3. **That day the directors are emailed the pick**, with a link to the dashboard where one button skips it.
4. **The day before the game, from 3pm,** every player on a team that has this on gets the message in the app, and
   each parent gets the same words by email (held with the program's email hold, like all mail to families).

Rules.

* **Sent from the program, never in a coach's name.** A coach did not write it or see it.
* **A failure means no message, never a wrong one.** A game goes out only if the schedule was read in the last day
  and still lists it, on a channel, at a time. A postponed game, a feed that is down or a feed that has changed
  shape all end the same way: nothing is sent that week.
* **It says honestly where the game is on.** A channel on most TV plans, a broadcast channel, or a paid streaming
  service, in those words.
* **Hours a family can watch.** After school on weekdays, not late on a school night.
* **Live first.** A repeat of a game is only the pick in a week with no live game to send, only when it is on a
  TV channel (never a paid service), and the message says it is a repeat.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Any, Callable

from . import clock
from . import mailer

log = logging.getLogger(__name__)

#: On unless the server sets OFFDAYS_GAME_WATCH=0. No test reads the real feed (tests/conftest.py switches it off).
LIVE = os.environ.get("OFFDAYS_GAME_WATCH", "1") != "0"
#: One day at a time: this address refuses a range of days. (site.api.espn.com carries the same scoreboard but
#: answers 403 to the production server.)
FEED = "https://site.web.api.espn.com/apis/site/v2/sports/lacrosse/{league}/scoreboard?dates={day}"
#: Repeats come from ESPN's TV guide, the one its own Watch pages read, with the key those pages carry.
#: OFFDAYS_GAME_WATCH_REPEATS=0 stops the guide being read and leaves live games alone.
REPEATS = os.environ.get("OFFDAYS_GAME_WATCH_REPEATS", "1") != "0"
GUIDE = "https://watch.graph.api.espn.com/api?apiKey=0dbf88e8-cc6d-41da-aa83-18b5c630bc5c&query={query}"
GUIDE_QUERY = ('{{airings(countryCode:"US",deviceType:DESKTOP,tz:"{tz}",day:"{day}",limit:2000)'
               '{{id name type isReAir startDateTime network{{name type}} sport{{name}} league{{name}}}}}}')
#: The guide's name for a channel -> the name used here. A repeat on anything else is not offered.
GUIDE_CHANNELS = {"ESPN": "ESPN", "ESPN2": "ESPN2", "ESPNU": "ESPNU", "ESPNews": "ESPNEWS", "ACCN": "ACCN",
                  "SEC Network": "SECN", "ABC": "ABC"}
#: league -> the side its games are for. The PLL feed also carries international games, marked "(W)" for women's.
LEAGUES = {"mens-college-lacrosse": "m", "womens-college-lacrosse": "w", "pll": "m", "nll": "m"}
SIDES = {"m": "men's", "w": "women's"}
#: Days of schedule read ahead, and how often.
DAYS_AHEAD = 8
REFRESH_HOURS = 12
#: A game is only sent if the schedule that lists it was read this recently.
FRESH_HOURS = 24
#: The pick is made this many days before the game, and sent the day before from this hour, by the program's clock.
PICK_DAYS_BEFORE = 2
SEND_HOUR = 15
#: Nothing goes to a family outside these hours, whatever is owed.
SEND_FROM_HOUR, SEND_UNTIL_HOUR = 8, 21
#: Never sent with less than this long to go.
LAST_CALL = timedelta(hours=2)
KIND = "game_watch"

#: Broadcast channels, and channels that come with most cable and live TV streaming plans. Anything else is
#: treated as a paid service, which is the safe thing to tell a family about a name this list does not know.
BROADCAST = {"ABC", "NBC", "CBS", "FOX"}
TV_PLAN = {"ESPN", "ESPN2", "ESPNU", "ESPNEWS", "ACCN", "SECN", "BTN", "CBSSN", "FS1", "FS2", "TNT", "TBS", "truTV",
           "USA Net", "NHL Network", "TSN"}
_ZONES = {"CST": "Central", "CDT": "Central", "EST": "Eastern", "EDT": "Eastern", "MST": "Mountain", "MDT": "Mountain",
          "PST": "Pacific", "PDT": "Pacific"}
_BIG = ("championship", "final", "semifinal", "quarterfinal", "all-star", "world", "olympic", "games")


@dataclass
class Game:
    game_id: str
    league: str
    side: str
    title: str
    starts_at: datetime
    channels: list[str]
    note: str = ""
    link: str = ""
    international: bool = False
    best_rank: int = 99
    off: bool = False
    repeat: bool = False


def _iso(when: datetime) -> str:
    return when.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _clean(name: str) -> str:
    return " ".join(name.replace("(M)", "").replace("(W)", "").split())


def parse(league: str, payload: dict[str, Any]) -> list[Game]:
    """The games in one day's scoreboard. Anything not shaped as expected is left out, never guessed at."""
    games: list[Game] = []
    for event in payload.get("events") or []:
        try:
            comp = event["competitions"][0]
            sides = {c["homeAway"]: c for c in comp["competitors"]}
            home, away = sides["home"]["team"], sides["away"]["team"]
            starts = _when(event["date"])
            if starts.tzinfo is None:
                continue
            college = league.endswith("college-lacrosse")
            abroad = all(len(t.get("location") or "") == 3 and (t.get("location") or "").isupper() for t in (home, away))

            def name(team: dict[str, Any]) -> str:
                if college:
                    return _clean(team.get("shortDisplayName") or team["displayName"])
                return _clean(team.get("name") or team["displayName"]) if abroad else _clean(team["displayName"])

            raw = f"{event.get('name', '')} {home.get('displayName', '')}"
            side = "w" if "(W)" in raw else LEAGUES[league]
            channels = [str(n) for b in comp.get("broadcasts") or [] for n in b.get("names") or [] if n]
            status = ((event.get("status") or {}).get("type") or {}).get("name", "")
            ranks = [int((c.get("curatedRank") or {}).get("current") or 99) for c in comp["competitors"]]
            links = [link.get("href", "") for link in event.get("links") or []]
            link = next((h for h in links if h.startswith("https://www.espn.com/")), "")
            notes = comp.get("notes") or []
            games.append(Game(
                game_id=f"espn:{event['id']}", league=league, side=side, title=f"{name(away)} at {name(home)}",
                starts_at=starts, channels=channels, note=str(notes[0].get("headline", ""))[:120] if notes else "",
                link=link, international=abroad, best_rank=min(ranks), off=status != "STATUS_SCHEDULED"))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return games


def fetch_day(league: str, day: date, opener: Callable[..., Any] | None = None) -> list[Game] | None:
    """One league's games on one day, or None when the feed could not be read."""
    url = FEED.format(league=league, day=day.strftime("%Y%m%d"))
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "0FFDAYS schedule reader"})
        with (opener or urllib.request.urlopen)(req, timeout=20) as resp:  # noqa: S310 - fixed https address above
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if not isinstance(payload, dict) or "events" not in payload:
        return None
    return parse(league, payload)


_ROUNDS = ("championship", "final", "semifinal", "quarterfinal", "round")


def _is_a_game(name: str) -> bool:
    """A game, not a studio show: two sides ("A vs. B"), or a named round in brackets ("... (Semifinal)")."""
    low = name.lower()
    if " vs. " in low or " vs " in low:
        return True
    return low.rstrip().endswith(")") and any(word in low.rsplit("(", 1)[-1] for word in _ROUNDS)


def parse_guide(payload: dict[str, Any]) -> list[Game]:
    """Repeats of lacrosse games on a TV channel in one day of ESPN's guide. Anything unclear is left out."""
    games: list[Game] = []
    for airing in ((payload.get("data") or {}).get("airings") or []):
        try:
            if not airing.get("isReAir") or ((airing.get("sport") or {}).get("name") or "") != "Lacrosse":
                continue
            network = airing.get("network") or {}
            channel = GUIDE_CHANNELS.get(network.get("name") or "")
            name = " ".join(str(airing["name"]).split())
            if channel is None or network.get("type") != "linear" or not _is_a_game(name):
                continue
            starts = _when(airing["startDateTime"])
            if starts.tzinfo is None:
                continue
            league = ((airing.get("league") or {}).get("name") or "")
            women = "(W)" in name or "women" in name.lower() or "women" in league.lower()
            games.append(Game(game_id=f"espnair:{airing['id']}", league="repeat", side="w" if women else "m",
                              title=_clean(name)[:120], starts_at=starts, channels=[channel],
                              off=airing.get("type") != "UPCOMING", repeat=True))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
    return games


def fetch_guide_day(day: date, opener: Callable[..., Any] | None = None) -> list[Game] | None:
    """The repeats on one day, or None when the guide could not be read."""
    query = GUIDE_QUERY.format(tz=clock.zone_name(), day=day.isoformat())
    try:
        req = urllib.request.Request(GUIDE.format(query=urllib.parse.quote(query)),
                                     headers={"Accept": "application/json", "User-Agent": "0FFDAYS schedule reader"})
        with (opener or urllib.request.urlopen)(req, timeout=20) as resp:  # noqa: S310 - fixed https address above
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if not isinstance(payload, dict) or not isinstance((payload.get("data") or {}).get("airings"), list):
        return None
    return parse_guide(payload)


def readable(opener: Callable[..., Any] | None = None) -> bool:
    """Whether this server can read the schedule right now. Asked before anyone turns this on: a switch that says
    "on" over a schedule nobody can read would be a promise the product cannot keep."""
    if not LIVE and opener is None:
        return True                                               # tests, and a server with the reader switched off
    return fetch_day("pll", clock.today(), opener) is not None


UNREADABLE = ("The TV schedule cannot be read from the 0FFDAYS server right now, so this cannot be turned on yet. "
              "Nothing was changed.")


def store_games(conn: sqlite3.Connection, games: list[Game], now: datetime) -> None:
    for g in games:
        conn.execute(
            "INSERT INTO tv_games(game_id, league, side, title, starts_at, channels, note, link, international, best_rank, "
            "off, repeat, seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(game_id) DO UPDATE SET title = excluded.title, "
            "starts_at = excluded.starts_at, channels = excluded.channels, note = excluded.note, link = excluded.link, "
            "international = excluded.international, best_rank = excluded.best_rank, off = excluded.off, "
            "repeat = excluded.repeat, seen_at = excluded.seen_at",
            (g.game_id, g.league, g.side, g.title, _iso(g.starts_at), json.dumps(g.channels), g.note, g.link,
             int(g.international), g.best_rank, int(g.off), int(g.repeat), _iso(now)))
    conn.commit()


def anyone_on(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM teams t JOIN organizations o ON o.id = t.org_id "
        "WHERE CASE WHEN t.game_watch != '' THEN t.game_watch ELSE o.game_watch END IN ('m', 'w') LIMIT 1").fetchone() is not None


def refresh(conn: sqlite3.Connection, now: datetime | None = None, opener: Callable[..., Any] | None = None,
            force: bool = False) -> int:
    """Read the days ahead from the feed. Returns how many league-days were read. Does nothing while nobody has it on."""
    now = now or clock.now_utc()
    if not force:
        if not anyone_on(conn):
            return 0
        last = conn.execute("SELECT value FROM meta WHERE key = 'game_watch_read_at'").fetchone()
        if last is not None and now - _when(last["value"]) < timedelta(hours=REFRESH_HOURS):
            return 0
    read = 0
    today = clock.day_of(now)
    for league in LEAGUES:
        for n in range(DAYS_AHEAD + 1):
            games = fetch_day(league, today + timedelta(days=n), opener)
            if games is None:
                break                                             # this league cannot be read now: do not wait on its other days
            store_games(conn, games, now)
            read += 1
    if not read:
        return 0                                                  # nothing was read, so the next pass tries again
    if REPEATS:
        for n in range(DAYS_AHEAD + 1):
            repeats = fetch_guide_day(today + timedelta(days=n), opener)
            if repeats is None:
                break                                             # no guide today means no repeats, and live games go on
            store_games(conn, repeats, now)
    conn.execute("INSERT INTO meta(key, value) VALUES ('game_watch_read_at', ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (_iso(now),))
    conn.commit()
    return read


# ---------------------------------------------------------------------------
# Choosing
# ---------------------------------------------------------------------------

def tier(channels: list[str]) -> int:
    """3 a broadcast channel, 2 a channel on most TV plans, 1 a paid service. The best of what the game is on."""
    return max((3 if c in BROADCAST else 2 if c in TV_PLAN else 1 for c in channels), default=0)


def watchable(local: datetime) -> bool:
    """After school on weekdays, not late on a school night."""
    minutes = local.hour * 60 + local.minute
    weekday = local.weekday()                                     # Monday is 0
    earliest = 10 * 60 if weekday >= 5 else 15 * 60 + 30
    latest = 20 * 60 + 30 if weekday in (4, 5) else 19 * 60 + 30
    return earliest <= minutes <= latest


#: Taken off a repeat, so that any live game a family could watch is chosen before any repeat.
REPEAT_PENALTY = 1000


def score(g: Game, local: datetime) -> int:
    points = tier(g.channels) * 100
    if g.repeat:
        return points - REPEAT_PENALTY + (10 if local.weekday() >= 5 else 0)
    if g.international:
        points += 250
        if "United States" in g.title:
            points += 20
    if any(word in g.note.lower() for word in _BIG):
        points += 150
    points += {"pll": 30, "mens-college-lacrosse": 25, "womens-college-lacrosse": 25, "nll": 15}.get(g.league, 0)
    points += max(0, 26 - g.best_rank) if g.best_rank <= 25 else 0
    points += 10 if local.weekday() >= 5 else 0
    return points


def _row_game(row: sqlite3.Row) -> Game:
    return Game(game_id=row["game_id"], league=row["league"], side=row["side"], title=row["title"],
                starts_at=_when(row["starts_at"]), channels=json.loads(row["channels"] or "[]"), note=row["note"],
                link=row["link"], international=bool(row["international"]), best_rank=int(row["best_rank"]),
                off=bool(row["off"]), repeat=bool(row["repeat"]))


def week_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def candidates(conn: sqlite3.Connection, side: str, first: date, last: date, now: datetime) -> list[tuple[int, Game]]:
    """Games a family could watch from `first` to `last`, best first: on a channel, at a fair hour, freshly read."""
    fresh = _iso(now - timedelta(hours=FRESH_HOURS))
    out: list[tuple[int, Game]] = []
    for row in conn.execute(
            "SELECT * FROM tv_games WHERE side = ? AND off = 0 AND channels != '[]' AND seen_at >= ? ORDER BY starts_at, game_id",
            (side, fresh)).fetchall():
        g = _row_game(row)
        local = g.starts_at.astimezone(clock.zone())
        if g.repeat and tier(g.channels) < 2:
            continue                                              # a repeat is only worth a family's time on a TV channel
        if first <= local.date() <= last and watchable(local) and tier(g.channels) > 0:
            out.append((score(g, local), g))
    out.sort(key=lambda pair: (-pair[0], pair[1].starts_at, pair[1].game_id))
    return out


def choose(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """Make this week's pick for each side when the best game left in the week is two days off. Returns new pick ids."""
    now = now or clock.now_utc()
    target = clock.day_of(now) + timedelta(days=PICK_DAYS_BEFORE)
    monday = week_of(target)
    made: list[int] = []
    for side in SIDES:
        if conn.execute("SELECT 1 FROM game_picks WHERE week = ? AND side = ?", (monday.isoformat(), side)).fetchone():
            continue
        ranked = candidates(conn, side, target, monday + timedelta(days=6), now)
        if not ranked:
            continue
        best = ranked[0][1]
        if best.starts_at.astimezone(clock.zone()).date() != target:
            continue                                              # a better game comes later this week: wait for it
        cur = conn.execute("INSERT INTO game_picks(week, side, game_id, picked_at) VALUES (?,?,?,?)",
                           (monday.isoformat(), side, best.game_id, _iso(now)))
        made.append(int(cur.lastrowid))
    conn.commit()
    return made


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def when_words(starts_at: datetime) -> str:
    local = starts_at.astimezone(clock.zone())
    hour = local.hour % 12 or 12
    zone = _ZONES.get(local.tzname() or "", local.tzname() or "")
    return f"{local:%A}, {local:%B} {local.day} at {hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'} {zone}".strip()


def where_words(channels: list[str]) -> str:
    best = max(channels, key=lambda c: (3 if c in BROADCAST else 2 if c in TV_PLAN else 1))
    if best in BROADCAST:
        return f"It is on {best}, a regular broadcast channel."
    if best in TV_PLAN:
        return f"It is on {best}, which comes with most cable and live TV streaming plans."
    return f"It is on {best}, a paid service, so this one is for families who already have it."


def message(g: Game, program: str) -> tuple[str, str]:
    """(title, body) exactly as a player reads it."""
    title = f"Game of the week: {g.title}"
    body = f"{when_words(g.starts_at)}. {where_words(g.channels)}"
    if g.repeat:
        body = f"This is a repeat of a game already played. {body}"
    if g.note:
        body = f"{g.note}. {body}"
    return title, f"{body} Watch it if you can. From {program}."


def _first(name: str | None) -> str:
    parts = (name or "").split()
    return parts[0] if parts else ""


def parent_email(g: Game, program: str, parent_first: str, kids: list[str], unsubscribe: str) -> tuple[str, str, str]:
    title, body = message(g, program)
    names = " and ".join(kids) if kids else "your athlete"
    hello = f"Hi {parent_first}," if parent_first else "Hi,"
    subject = f"{program} game of the week: {g.title}"
    why = (f"{program} sends one game on TV a week for players to watch if they can. {names} got this same message in "
           f"0FFDAYS. It is picked automatically from the TV schedule, so check your listings before you plan around it.")
    foot = "This message was sent automatically and the mailbox is not monitored, so please do not reply."
    text = (f"{hello}\n\n{title}\n{body}\n\n" + (f"Where to watch: {g.link}\n\n" if g.link else "") + f"{why}\n\n{foot}"
            + (f"\nStop these emails: {unsubscribe}" if unsubscribe else ""))
    button = ""
    if g.link:
        button = (f'<p><a href="{escape(g.link)}" style="display:inline-block;padding:12px 20px;background:#111;color:#fff;'
                  f'text-decoration:none;border-radius:6px">Where to watch</a></p>' + mailer.link_fallback_html(g.link))
    html = (f"<p>{escape(hello)}</p>"
            f'<blockquote style="margin:12px 0;padding:10px 14px;border-left:4px solid #008BFD;background:#f3f7fb">'
            f"<b>{escape(title)}</b><br>{escape(body)}</blockquote>{button}<p>{escape(why)}</p>"
            f'<p style="color:#666;font-size:90%">{foot}'
            + (f' <a href="{escape(unsubscribe)}" style="color:#666">Stop these emails</a>.' if unsubscribe else "") + "</p>")
    return subject, text, html


# ---------------------------------------------------------------------------
# Who has it on
# ---------------------------------------------------------------------------

def _teams_on(conn: sqlite3.Connection, side: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT t.id, t.name, t.org_id, o.name AS program FROM teams t JOIN organizations o ON o.id = t.org_id "
        "WHERE CASE WHEN t.game_watch != '' THEN t.game_watch ELSE o.game_watch END = ? ORDER BY t.id", (side,)).fetchall()


def _roster(conn: sqlite3.Connection, team_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT u.id, u.display_name FROM team_members tm JOIN users u ON u.id = tm.user_id "
        "WHERE tm.team_id = ? AND u.role = 'athlete' AND u.active = 1 ORDER BY u.id", (team_id,)).fetchall()


def _pick_game(conn: sqlite3.Connection, pick: sqlite3.Row) -> Game | None:
    row = conn.execute("SELECT * FROM tv_games WHERE game_id = ?", (pick["game_id"],)).fetchone()
    return _row_game(row) if row is not None else None


def _base() -> str:
    return mailer.CONFIG.app_base_url.rstrip("/") if mailer.CONFIG.app_base_url else ""


def tell_directors(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """Email each program's directors the pick, once, with the way to skip it. Staff mail: not held with family mail."""
    now = now or clock.now_utc()
    if not mailer.CONFIG.smtp_configured:
        return 0
    queued = 0
    for pick in conn.execute("SELECT * FROM game_picks WHERE week >= ?",
                             ((week_of(clock.day_of(now)) - timedelta(days=7)).isoformat(),)).fetchall():
        g = _pick_game(conn, pick)
        if g is None or g.off or g.starts_at <= now:
            continue
        by_org: dict[int, tuple[str, list[str]]] = {}
        for team in _teams_on(conn, pick["side"]):
            by_org.setdefault(int(team["org_id"]), (team["program"], []))[1].append(team["name"])
        for org_id, (program, teams) in by_org.items():
            title, body = message(g, program)
            link = f"{_base()}/app/coach.html#game-watch-card"
            for d in conn.execute(
                    "SELECT id, display_name, email FROM users WHERE org_id = ? AND role = 'director' AND active = 1 "
                    "AND COALESCE(email, '') != '' ORDER BY id", (org_id,)).fetchall():
                hello = f"Hi {_first(d['display_name'])}," if _first(d["display_name"]) else "Hi,"
                lead = (f"This is the game of the week that goes to {', '.join(teams)} the day before the game, from 3pm. "
                        f"Players get it in the app and parents get the same words by email, from {program}.")
                skip = "To skip this one, open the dashboard and press Skip next to it. Doing nothing sends it."
                stop = mailer.unsubscribe_url(int(d["id"]), KIND)
                text = f"{hello}\n\n{lead}\n\n{title}\n{body}\n\n{skip}\n{link}\n\nStop these emails: {stop}"
                html = (f"<p>{escape(hello)}</p><p>{escape(lead)}</p>"
                        f'<blockquote style="margin:12px 0;padding:10px 14px;border-left:4px solid #008BFD;background:#f3f7fb">'
                        f"<b>{escape(title)}</b><br>{escape(body)}</blockquote><p>{escape(skip)}</p>"
                        f'<p><a href="{escape(link)}" style="display:inline-block;padding:12px 20px;background:#111;color:#fff;'
                        f'text-decoration:none;border-radius:6px">Open the dashboard</a></p>' + mailer.link_fallback_html(link)
                        + f'<p style="color:#666;font-size:90%"><a href="{escape(stop)}" style="color:#666">Stop these emails</a>.</p>')
                if mailer.enqueue(conn, to_email=d["email"], subject=f"Going out soon: {title}", html=html, text=text,
                                  kind=KIND, dedupe_key=f"gamewatch_pick:{pick['id']}:{d['id']}", user_id=int(d["id"]),
                                  from_name="0FFDAYS"):
                    queued += 1
    return queued


def send(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, int]:
    """The day before the game, from 3pm: every player on a team that has it on, and their parents."""
    from . import notifications as notify

    now = now or clock.now_utc()
    local_now = now.astimezone(clock.zone())
    stats = {"teams": 0, "players": 0, "parent_emails": 0}
    fresh = now - timedelta(hours=FRESH_HOURS)
    for pick in conn.execute("SELECT * FROM game_picks WHERE week >= ?",
                             ((week_of(local_now.date()) - timedelta(days=7)).isoformat(),)).fetchall():
        row = conn.execute("SELECT * FROM tv_games WHERE game_id = ?", (pick["game_id"],)).fetchone()
        if row is None or row["off"] or _when(row["seen_at"]) < fresh:
            continue                                              # postponed, gone, or not confirmed lately: say nothing
        g = _row_game(row)
        if not g.channels or g.starts_at - now < LAST_CALL:
            continue
        game_day = g.starts_at.astimezone(clock.zone()).date()
        opens = datetime.combine(game_day - timedelta(days=1), datetime.min.time(), tzinfo=clock.zone()) \
            + timedelta(hours=SEND_HOUR)
        if local_now < opens or not watchable(g.starts_at.astimezone(clock.zone())):
            continue
        if not SEND_FROM_HOUR <= local_now.hour < SEND_UNTIL_HOUR:
            continue                                              # a late catch-up waits for the morning
        for team in _teams_on(conn, pick["side"]):
            if conn.execute("SELECT 1 FROM game_pick_teams WHERE pick_id = ? AND team_id = ?",
                            (pick["id"], team["id"])).fetchone():
                continue                                          # sent already, or skipped
            conn.execute("INSERT INTO game_pick_teams(pick_id, team_id, status, at) VALUES (?,?,'sent',?)",
                         (pick["id"], team["id"], _iso(now)))
            conn.commit()                                         # marked first: a crash must not send it twice
            title, body = message(g, team["program"])
            parents: dict[int, tuple[str, str, list[str]]] = {}
            for athlete in _roster(conn, int(team["id"])):
                try:
                    if notify.enqueue(conn, int(athlete["id"]), KIND, title, body, dedupe_key=f"game_watch:{pick['id']}",
                                      from_name=team["program"]):
                        stats["players"] += 1
                except Exception:  # noqa: BLE001 - one player's fault must not cost the team its message
                    log.exception("game of the week failed for athlete %s", athlete["id"])
                    continue
                for p in conn.execute(
                        "SELECT u.id, u.display_name, u.email FROM guardians gd JOIN users u ON u.id = gd.guardian_id "
                        "WHERE gd.athlete_id = ? AND u.active = 1 AND COALESCE(u.email, '') != ''", (athlete["id"],)).fetchall():
                    parents.setdefault(int(p["id"]), (p["display_name"], p["email"], []))[2].append(
                        _first(athlete["display_name"]))
            if mailer.can_send(conn, int(team["org_id"])):
                for parent_id, (name, email, kids) in parents.items():
                    try:
                        subject, text, html = parent_email(g, team["program"], _first(name), kids,
                                                           mailer.unsubscribe_url(parent_id, KIND))
                        if mailer.enqueue(conn, to_email=email, subject=subject, html=html, text=text, kind=KIND,
                                          dedupe_key=f"gamewatch:{pick['id']}:{parent_id}", user_id=parent_id,
                                          from_name=f"{team['program']} game of the week"):
                            stats["parent_emails"] += 1
                    except Exception:  # noqa: BLE001
                        log.exception("game of the week email failed for parent %s", parent_id)
            stats["teams"] += 1
    return stats


def sweep(conn: sqlite3.Connection, now: datetime | None = None, opener: Callable[..., Any] | None = None) -> dict[str, int]:
    """The hourly pass. Reads the schedule when it is due, makes a pick when one is due, and sends what is due."""
    now = now or clock.now_utc()
    stats = {"read": 0, "picked": 0, "director_emails": 0, "teams": 0, "players": 0, "parent_emails": 0}
    if not anyone_on(conn):
        return stats
    if LIVE or opener is not None:
        stats["read"] = refresh(conn, now, opener)
    stats["picked"] = len(choose(conn, now))
    stats["director_emails"] = tell_directors(conn, now)
    stats.update(send(conn, now))
    return stats


# ---------------------------------------------------------------------------
# The dashboard
# ---------------------------------------------------------------------------

VALUES = ("", "off", "m", "w")


def set_program(conn: sqlite3.Connection, org_id: int, value: str) -> None:
    if value not in ("off", "m", "w"):
        raise ValueError("choose off, men's games or women's games")
    conn.execute("UPDATE organizations SET game_watch = ? WHERE id = ?", ("" if value == "off" else value, org_id))
    conn.commit()


def set_team(conn: sqlite3.Connection, team_id: int, value: str) -> None:
    """'' follows the program; 'off', 'm' and 'w' are the team's own choice."""
    if value not in VALUES:
        raise ValueError("choose follow the program, off, men's games or women's games")
    conn.execute("UPDATE teams SET game_watch = ? WHERE id = ?", (value, team_id))
    conn.commit()


def skip(conn: sqlite3.Connection, pick_id: int, team_id: int, user_id: int, now: datetime | None = None) -> bool:
    """This team is not sent this pick. False when it has gone out already."""
    now = now or clock.now_utc()
    row = conn.execute("SELECT status FROM game_pick_teams WHERE pick_id = ? AND team_id = ?", (pick_id, team_id)).fetchone()
    if row is not None:
        return row["status"] == "skipped"
    if conn.execute("SELECT 1 FROM game_picks WHERE id = ?", (pick_id,)).fetchone() is None:
        return False
    conn.execute("INSERT INTO game_pick_teams(pick_id, team_id, status, at, by_user) VALUES (?,?,'skipped',?,?)",
                 (pick_id, team_id, _iso(now), user_id))
    conn.commit()
    return True


def view(conn: sqlite3.Connection, org_id: int, team_ids: list[int], now: datetime | None = None) -> dict[str, Any]:
    """What a coach or director sees: the settings, and for each team the game coming up and whether it has gone."""
    now = now or clock.now_utc()
    org = conn.execute("SELECT name, game_watch FROM organizations WHERE id = ?", (org_id,)).fetchone()
    program = org["game_watch"] or "off"
    since = (week_of(clock.day_of(now)) - timedelta(days=1)).isoformat()
    picks: dict[str, dict[str, Any]] = {}
    for pick in conn.execute("SELECT * FROM game_picks WHERE week >= ? ORDER BY week", (since,)).fetchall():
        g = _pick_game(conn, pick)
        if g is None or g.starts_at <= now:
            continue
        title, body = message(g, org["name"])
        picks.setdefault(pick["side"], {"pick_id": int(pick["id"]), "title": title, "body": body, "off": g.off,
                                        "starts_at": _iso(g.starts_at)})
    teams = []
    for team_id in team_ids:
        t = conn.execute("SELECT id, name, game_watch FROM teams WHERE id = ? AND org_id = ?", (team_id, org_id)).fetchone()
        if t is None:
            continue
        effective = t["game_watch"] or program
        pick = picks.get(effective) if effective in SIDES else None
        status = ""
        if pick is not None:
            row = conn.execute("SELECT status FROM game_pick_teams WHERE pick_id = ? AND team_id = ?",
                               (pick["pick_id"], team_id)).fetchone()
            status = row["status"] if row is not None else ("off" if pick["off"] else "waiting")
        teams.append({"team_id": int(t["id"]), "team": t["name"], "setting": t["game_watch"], "effective": effective,
                      "pick": pick, "status": status})
    return {"program": program, "program_name": org["name"], "teams": teams}
