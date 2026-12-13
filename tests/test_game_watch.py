"""Game of the week (offdays/game_watch.py).

What these hold in place: it is off until someone turns it on; one game a week, chosen two days ahead; the
directors hear first and can skip it; players and parents get the same words the day before, from the program and
never in a coach's name; and anything wrong with the schedule means no message, never a wrong one.
"""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import clock
from offdays import game_watch as GW
from offdays import guardians as G
from offdays import mailer
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

DATA = Path(__file__).parent / "feeds"
UTC = timezone.utc
SUNDAY_NOON = datetime(2026, 12, 6, 18, 0, tzinfo=UTC)            # noon in Nashville, two days before the game
MONDAY_2PM = datetime(2026, 12, 7, 20, 5, tzinfo=UTC)
MONDAY_3PM = datetime(2026, 12, 7, 21, 5, tzinfo=UTC)             # the day before, 3:05pm Central
USA_CANADA = datetime(2026, 12, 8, 22, 30, tzinfo=UTC)            # Tuesday 4:30pm Central


def game(event_id, away, home, starts, channels, status="STATUS_SCHEDULED", note="", abroad=False, women=False):
    mark = " (W)" if women else (" (M)" if abroad else "")

    def team(name):
        code = name[:3].upper()
        return {"displayName": f"{code} {name}{mark}" if abroad else name, "shortDisplayName": name + mark,
                "name": name + mark, "location": code if abroad else name}

    return {"id": str(event_id), "date": starts.strftime("%Y-%m-%dT%H:%MZ"), "name": f"{away}{mark} at {home}{mark}",
            "status": {"type": {"name": status}}, "links": [{"href": f"https://www.espn.com/pll/video?gameId={event_id}"}],
            "competitions": [{"competitors": [{"homeAway": "home", "team": team(home)}, {"homeAway": "away", "team": team(away)}],
                              "broadcasts": [{"market": "national", "names": channels}] if channels else [],
                              "notes": [{"type": "event", "headline": note}] if note else []}]}


def airing(airing_id, name, starts, network="ESPNU", kind="linear", re_air=True, sport="Lacrosse", league="GLG",
           state="UPCOMING"):
    """One line of ESPN's TV guide, shaped as the guide gives it."""
    return {"id": str(airing_id), "name": name, "type": state, "isReAir": re_air,
            "startDateTime": starts.strftime("%Y-%m-%dT%H:%M:%SZ"), "network": {"name": network, "type": kind},
            "sport": {"name": sport}, "league": {"name": league}}


class Feed:
    """Stands in for ESPN. `days[(league, 'YYYYMMDD')]` is that day's events and `guide['YYYY-MM-DD']` that day's
    airings; anything else is an empty day."""

    def __init__(self):
        self.days: dict[tuple[str, str], list] = {}
        self.guide: dict[str, list] = {}
        self.calls = 0
        self.guide_calls = 0
        self.down = False
        self.guide_down = False

    def add_airing(self, item):
        day = datetime.strptime(item["startDateTime"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).astimezone(clock.zone())
        self.guide.setdefault(day.strftime("%Y-%m-%d"), []).append(item)

    def add(self, league, event):
        day = datetime.strptime(event["date"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC).astimezone(clock.zone())
        self.days.setdefault((league, day.strftime("%Y%m%d")), []).append(event)

    def __call__(self, req, timeout=0):
        self.calls += 1
        if self.down:
            raise urllib.error.URLError("down")
        if "watch.graph.api.espn.com" in req.full_url:
            self.guide_calls += 1
            if self.guide_down:
                raise urllib.error.URLError("guide down")
            asked = urllib.parse.unquote(req.full_url)
            assert 'tz:"America/Chicago"' in asked
            day = asked.split('day:"')[1].split('"')[0]
            return io.BytesIO(json.dumps({"data": {"airings": self.guide.get(day, [])}}).encode("utf-8"))
        assert req.full_url.startswith("https://site.web.api.espn.com/"), "the address that answers the server"
        league = req.full_url.split("/lacrosse/")[1].split("/")[0]
        day = req.full_url.split("dates=")[1]
        return io.BytesIO(json.dumps({"events": self.days.get((league, day), [])}).encode("utf-8"))


@pytest.fixture
def w(tmp_path, monkeypatch):
    before = clock.zone_name()
    clock.set_zone("America/Chicago")
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    monkeypatch.setattr(mailer, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    monkeypatch.setattr("offdays.config.CONFIG", patched)
    store = Store(connect(tmp_path / "gw.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    red = store.create_team(org, "2031 Red")
    blue = store.create_team(org, "2031 Blue")
    tommy = store.create_user(org, "coach", "Coach Tommy", email="tommy@example.com")
    store.assign_staff_to_team(tommy["id"], red["id"])
    kids = {}
    for name, team in (("Ryder Cole", red), ("Robin Cole", red), ("Avery Stone", red), ("Blake Rivers", blue)):
        kids[name] = store.create_user(org, "athlete", name, birth_year=2013, dominant_hand="right")
        store.join_team(team["join_code"], kids[name]["id"])
    invite = G.create_invite(store.conn, kids["Ryder Cole"]["id"], director["id"], "dana@example.com")
    dana = G.redeem_invite(store.conn, invite["code"], "Dana Cole", email="dana@example.com")
    G.set_consent(store.conn, kids["Ryder Cole"]["id"], dana["guardian_id"], G.Scope.PARTICIPATION, True)
    second = G.create_invite(store.conn, kids["Robin Cole"]["id"], director["id"], "dana@example.com")
    G.link_existing(store.conn, second["code"], dana["guardian_id"])
    store.conn.execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (org,))
    store.conn.execute("DELETE FROM email_outbox")
    store.conn.commit()
    feed = Feed()
    feed.add("pll", game(1, "Canada", "United States", USA_CANADA, ["ESPN2"], note="Global Lacrosse Games", abroad=True))
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "tommy": tommy, "red": red["id"],
           "blue": blue["id"], "kids": kids, "dana": dana, "feed": feed, "client": TestClient(api_module.app)}
    api_module._store = None
    clock.set_zone(before)


def bearer(person):
    return {"Authorization": f"Bearer {person['token']}"}


def dashboard_at(monkeypatch, when):
    """The dashboard as it reads at `when`. Without this it reads at the real time, and the games in these tests
    have a date: once that date passes, a game that has been played is rightly no longer shown as coming up."""
    real = GW.view
    monkeypatch.setattr(GW, "view", lambda conn, org_id, team_ids, now=None: real(conn, org_id, team_ids, when))


def turn_on(w, value="m", team=None, who="director"):
    return w["client"].put("/api/coach/game-watch", headers=bearer(w[who]),
                           json={"team_id": w[team] if team else None, "value": value})


def run(w, now):
    return GW.sweep(w["conn"], now, w["feed"])


def notes(w, name):
    return [dict(r) for r in w["conn"].execute(
        "SELECT title, body, from_name FROM notifications WHERE user_id = ? AND kind = 'game_watch'", (w["kids"][name]["id"],))]


def mail(w, like):
    return [dict(r) for r in w["conn"].execute(
        "SELECT to_email, subject, text_body, html_body, from_name FROM email_outbox WHERE dedupe_key LIKE ? ORDER BY id", (like,))]


class TestReadingTheSchedule:
    def test_a_real_days_feed_is_read_as_it_is(self):
        games = GW.parse("pll", json.loads((DATA / "espn_pll_20261208.json").read_text(encoding="utf-8")))
        usa = next(g for g in games if "United States" in g.title)
        assert usa.title == "Canada at United States" and usa.channels == ["ESPN2"] and usa.side == "m"
        assert usa.international and usa.note == "Global Lacrosse Games" and not usa.off
        assert usa.starts_at == USA_CANADA and usa.link.startswith("https://www.espn.com/")

    def test_womens_internationals_are_womens_games(self):
        games = GW.parse("pll", json.loads((DATA / "espn_pll_20261209.json").read_text(encoding="utf-8")))
        assert games and all(g.side == "w" for g in games) and all("(W)" not in g.title for g in games)

    def test_a_feed_that_changed_shape_gives_nothing_not_a_guess(self):
        assert GW.parse("pll", {"events": [{"id": "1", "date": "soon"}, {"nonsense": True}]}) == []
        assert GW.fetch_day("pll", SUNDAY_NOON.date(), lambda req, timeout=0: io.BytesIO(b'{"code":400}')) is None
        assert GW.fetch_day("pll", SUNDAY_NOON.date(), lambda req, timeout=0: io.BytesIO(b"<html>")) is None

    def test_college_games_use_the_school_names(self):
        g = GW.parse("mens-college-lacrosse", {"events": [
            game(7, "Duke", "Princeton", USA_CANADA, ["ESPNU"])]})[0]
        assert g.title == "Duke at Princeton" and g.side == "m" and not g.international


class TestItIsOffUntilSomeoneTurnsItOn:
    def test_nothing_is_read_or_sent_while_it_is_off(self, w):
        assert not any(run(w, SUNDAY_NOON).values()) and not any(run(w, MONDAY_3PM).values())
        assert w["feed"].calls == 0, "ESPN is not asked anything while nobody has this on"
        assert notes(w, "Ryder Cole") == []

    def test_a_director_turns_it_on_for_the_program(self, w):
        r = turn_on(w)
        assert r.status_code == 200 and r.json()["program"] == "m" and r.json()["can_set_program"] is True
        assert {t["effective"] for t in r.json()["teams"]} == {"m"}

    def test_a_coach_turns_it_on_for_their_own_team_only(self, w):
        assert turn_on(w, who="tommy").status_code == 403
        assert turn_on(w, team="blue", who="tommy").status_code == 403
        r = turn_on(w, "w", team="red", who="tommy")
        assert r.status_code == 200 and r.json()["can_set_program"] is False
        assert [(t["team"], t["effective"]) for t in r.json()["teams"]] == [("2031 Red", "w")]

    def test_a_team_can_be_left_out_of_the_programs_choice(self, w):
        turn_on(w)
        turn_on(w, "off", team="blue")
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        assert notes(w, "Ryder Cole") and notes(w, "Blake Rivers") == []

    def test_it_cannot_be_turned_on_while_the_schedule_cannot_be_read(self, w, monkeypatch):
        monkeypatch.setattr(GW, "readable", lambda opener=None: False)
        r = turn_on(w)
        assert r.status_code == 503 and "cannot be turned on yet" in r.json()["detail"]
        assert turn_on(w, team="red", who="tommy").status_code == 503
        assert not GW.anyone_on(w["conn"]), "nothing was changed"
        assert turn_on(w, "off").status_code == 200 and turn_on(w, "", team="red").status_code == 200

    def test_readable_asks_the_feed(self, w):
        w["feed"].down = True
        assert GW.readable(w["feed"]) is False
        w["feed"].down = False
        assert GW.readable(w["feed"]) is True and GW.readable() is True

    def test_a_value_that_is_not_a_choice_is_refused(self, w):
        assert turn_on(w, "yes").status_code == 400
        assert w["client"].get("/api/coach/game-watch").status_code == 401
        assert w["client"].get("/api/coach/game-watch", headers=bearer(w["kids"]["Ryder Cole"])).status_code == 403


class TestChoosing:
    def test_the_pick_is_made_two_days_before_the_game(self, w):
        turn_on(w)
        assert run(w, SUNDAY_NOON - timedelta(days=1))["picked"] == 0, "three days out is too early"
        assert run(w, SUNDAY_NOON)["picked"] == 1
        assert run(w, SUNDAY_NOON + timedelta(hours=1))["picked"] == 0, "one a week"
        pick = w["conn"].execute("SELECT week, side, game_id FROM game_picks").fetchone()
        assert tuple(pick) == ("2026-12-07", "m", "espn:1")

    def test_it_waits_for_a_better_game_later_in_the_week(self, w):
        w["feed"].days.clear()
        w["feed"].add("nll", game(2, "Georgia Swarm", "Toronto Rock", USA_CANADA, ["ESPN+"]))
        saturday = datetime(2026, 12, 12, 19, 0, tzinfo=UTC)                  # 1pm Central
        w["feed"].add("mens-college-lacrosse", game(3, "Duke", "Princeton", saturday, ["ESPN2"]))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0, "Tuesday's is on a paid service; Saturday's is on TV"
        assert run(w, datetime(2026, 12, 10, 18, 0, tzinfo=UTC))["picked"] == 1
        assert w["conn"].execute("SELECT game_id FROM game_picks").fetchone()[0] == "espn:3"

    def test_a_paid_service_is_picked_when_it_is_all_there_is(self, w):
        w["feed"].days.clear()
        w["feed"].add("nll", game(2, "Georgia Swarm", "Toronto Rock", USA_CANADA, ["ESPN+"]))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 1

    @pytest.mark.parametrize("starts, why", [
        (datetime(2026, 12, 8, 19, 0, tzinfo=UTC), "1pm on a school day"),
        (datetime(2026, 12, 9, 3, 0, tzinfo=UTC), "9pm on a school night"),
    ])
    def test_a_game_at_an_hour_a_family_cannot_watch_is_never_picked(self, w, starts, why):
        w["feed"].days.clear()
        w["feed"].add("pll", game(4, "Canada", "United States", starts, ["ESPN2"], abroad=True))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0, why

    def test_a_game_with_no_channel_yet_is_not_a_game_to_send(self, w):
        w["feed"].days.clear()
        w["feed"].add("pll", game(5, "Canada", "United States", USA_CANADA, [], abroad=True))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0

    def test_a_womens_team_is_sent_a_womens_game(self, w):
        women = datetime(2026, 12, 8, 23, 30, tzinfo=UTC)
        w["feed"].add("pll", game(6, "Australia", "United States", women, ["ESPNU"], abroad=True, women=True))
        turn_on(w)
        turn_on(w, "w", team="blue")
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        assert "Canada at United States" in notes(w, "Ryder Cole")[0]["title"]
        assert "Australia at United States" in notes(w, "Blake Rivers")[0]["title"]

    def test_how_a_channel_is_described(self):
        assert GW.tier(["ESPN+"]) == 1 and GW.tier(["ESPN+", "ESPNU"]) == 2 and GW.tier(["ABC"]) == 3 and GW.tier([]) == 0
        assert "regular broadcast channel" in GW.where_words(["ABC"])
        assert "most cable and live TV streaming plans" in GW.where_words(["ESPN2"])
        assert "paid service" in GW.where_words(["ESPN+"]) and "paid service" in GW.where_words(["Some New Thing"])


class TestTheDirectorsHearFirst:
    def test_each_director_is_emailed_the_pick_once_with_the_way_to_skip_it(self, w):
        turn_on(w)
        assert run(w, SUNDAY_NOON)["director_emails"] == 1
        assert run(w, SUNDAY_NOON + timedelta(hours=1))["director_emails"] == 0
        sent = mail(w, "gamewatch_pick:%")
        assert [m["to_email"] for m in sent] == ["matt@example.com"]
        assert sent[0]["subject"] == "Going out soon: Game of the week: Canada at United States"
        assert "2031 Blue, 2031 Red" in sent[0]["text_body"] or "2031 Red, 2031 Blue" in sent[0]["text_body"]
        assert "https://app.0ffdays.com/app/coach.html#game-watch-card" in sent[0]["text_body"]
        assert 'href="https://app.0ffdays.com/app/coach.html#game-watch-card"' in sent[0]["html_body"]
        assert "tommy@example.com" not in [m["to_email"] for m in sent]

    def test_skipping_it_means_that_team_hears_nothing(self, w, monkeypatch):
        turn_on(w)
        run(w, SUNDAY_NOON)
        dashboard_at(monkeypatch, SUNDAY_NOON)
        seen = w["client"].get("/api/coach/game-watch", headers=bearer(w["director"])).json()
        red = next(t for t in seen["teams"] if t["team"] == "2031 Red")
        assert red["status"] == "waiting" and red["pick"]["title"] == "Game of the week: Canada at United States"
        r = w["client"].post("/api/coach/game-watch/skip", headers=bearer(w["tommy"]),
                             json={"team_id": w["red"], "pick_id": red["pick"]["pick_id"]})
        assert r.status_code == 200 and r.json()["teams"][0]["status"] == "skipped"
        run(w, MONDAY_3PM)
        assert notes(w, "Ryder Cole") == [] and len(notes(w, "Blake Rivers")) == 1
        assert mail(w, "gamewatch:%") == []

    def test_a_coach_cannot_skip_it_for_another_team_and_nobody_can_after_it_has_gone(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        pick = w["conn"].execute("SELECT id FROM game_picks").fetchone()[0]
        body = {"team_id": w["blue"], "pick_id": pick}
        assert w["client"].post("/api/coach/game-watch/skip", headers=bearer(w["tommy"]), json=body).status_code == 403
        run(w, MONDAY_3PM)
        assert w["client"].post("/api/coach/game-watch/skip", headers=bearer(w["director"]), json=body).status_code == 409
        assert w["client"].post("/api/coach/game-watch/skip", headers=bearer(w["director"]),
                                json={"team_id": w["blue"], "pick_id": 999}).status_code == 409


class TestSending:
    def test_it_goes_the_day_before_from_3pm_and_only_once(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        assert run(w, MONDAY_2PM)["players"] == 0, "before 3pm"
        out = run(w, MONDAY_3PM)
        assert (out["teams"], out["players"], out["parent_emails"]) == (2, 4, 1)
        again = run(w, MONDAY_3PM + timedelta(hours=1))
        assert (again["teams"], again["players"], again["parent_emails"]) == (0, 0, 0)
        assert len(notes(w, "Ryder Cole")) == 1

    def test_the_words_a_player_reads(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        assert notes(w, "Ryder Cole") == [{
            "title": "Game of the week: Canada at United States",
            "body": "Global Lacrosse Games. Tuesday, December 8 at 4:30 PM Central. It is on ESPN2, which comes with most "
                    "cable and live TV streaming plans. Watch it if you can. From Nashville Dogs.",
            "from_name": "Nashville Dogs"}]

    def test_it_is_from_the_program_and_never_in_a_coachs_name(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        everything = json.dumps(notes(w, "Ryder Cole") + mail(w, "gamewatch:%"))
        assert "Tommy" not in everything and "Coach" not in everything and "Kallberg" not in everything

    def test_a_parent_gets_the_same_words_once_however_many_children(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        sent = mail(w, "gamewatch:%")
        assert len(sent) == 1 and sent[0]["to_email"] == "dana@example.com"
        note = notes(w, "Ryder Cole")[0]
        assert sent[0]["subject"] == "Nashville Dogs game of the week: Canada at United States"
        assert sent[0]["from_name"] == "Nashville Dogs game of the week"
        assert note["title"] in sent[0]["text_body"] and note["body"] in sent[0]["text_body"]
        assert note["body"] in sent[0]["html_body"]
        assert "Ryder and Robin got this same message" in sent[0]["text_body"]
        assert 'href="https://www.espn.com/pll/video?gameId=1"' in sent[0]["html_body"], "the link is a hyperlink"
        assert "Stop these emails: https://app.0ffdays.com/api/email/unsubscribe?token=" in sent[0]["text_body"]

    def test_a_parent_who_stopped_these_is_not_emailed(self, w):
        turn_on(w)
        mailer.set_preference(w["conn"], w["dana"]["guardian_id"], GW.KIND, False)
        run(w, SUNDAY_NOON)
        assert run(w, MONDAY_3PM)["parent_emails"] == 0 and len(notes(w, "Ryder Cole")) == 1

    def test_while_the_program_holds_its_email_families_are_not_emailed(self, w):
        w["conn"].execute("UPDATE organizations SET mail_hold = 1")
        w["conn"].commit()
        turn_on(w)
        run(w, SUNDAY_NOON)
        out = run(w, MONDAY_3PM)
        assert out["players"] == 4 and out["parent_emails"] == 0 and mail(w, "gamewatch:%") == []

    def test_no_dashes_in_what_families_read(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        for m in mail(w, "gamewatch%"):
            words = m["subject"] + m["text_body"].split("https://")[0]
            assert "\u2014" not in words and "\u2013" not in words and " - " not in words


class TestAFailureMeansNoMessage:
    def test_a_postponed_game_is_not_sent(self, w, monkeypatch):
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].days.clear()
        w["feed"].add("pll", game(1, "Canada", "United States", USA_CANADA, ["ESPN2"], status="STATUS_POSTPONED", abroad=True))
        assert run(w, MONDAY_3PM)["players"] == 0 and notes(w, "Ryder Cole") == []
        dashboard_at(monkeypatch, MONDAY_3PM)
        seen = w["client"].get("/api/coach/game-watch", headers=bearer(w["director"])).json()
        assert seen["teams"][0]["status"] == "off"

    def test_a_game_that_moved_is_sent_with_its_new_time(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].days.clear()
        w["feed"].add("pll", game(1, "Canada", "United States", USA_CANADA + timedelta(hours=1), ["ESPNU"], abroad=True))
        run(w, MONDAY_3PM)
        assert "5:30 PM Central. It is on ESPNU" in notes(w, "Ryder Cole")[0]["body"]

    def test_when_the_schedule_cannot_be_read_nothing_is_sent(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].down = True
        out = run(w, MONDAY_3PM)
        assert out["players"] == 0 and notes(w, "Ryder Cole") == [], "not confirmed in the last day, so not sent"
        w["feed"].down = False
        assert run(w, MONDAY_3PM + timedelta(hours=1))["players"] == 4, "read again an hour later, confirmed, sent"

    def test_a_late_catch_up_waits_for_the_morning(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].down = True
        run(w, MONDAY_3PM)
        w["feed"].down = False
        assert run(w, datetime(2026, 12, 8, 9, 5, tzinfo=UTC))["players"] == 0, "3am in Nashville"
        assert run(w, datetime(2026, 12, 8, 14, 5, tzinfo=UTC))["players"] == 4, "8am on game day"

    def test_a_league_that_cannot_be_read_is_not_waited_on_day_after_day(self, w):
        turn_on(w)
        w["feed"].down = True
        run(w, SUNDAY_NOON)
        assert w["feed"].calls == len(GW.LEAGUES)

    def test_a_schedule_that_is_down_from_the_start_picks_nothing_and_breaks_nothing(self, w):
        turn_on(w)
        w["feed"].down = True
        assert not any(run(w, SUNDAY_NOON).values())

    def test_it_is_never_sent_once_the_game_is_about_to_start(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].down = True
        late = USA_CANADA - timedelta(hours=1)
        w["conn"].execute("UPDATE tv_games SET seen_at = ?", ((late - timedelta(hours=1)).isoformat(),))
        w["conn"].commit()
        assert run(w, late)["players"] == 0

    def test_the_schedule_is_read_twice_a_day_not_every_hour(self, w):
        turn_on(w)
        run(w, SUNDAY_NOON)
        first = w["feed"].calls
        assert first == (len(GW.LEAGUES) + 1) * (GW.DAYS_AHEAD + 1), "each league and the guide, a day at a time"
        run(w, SUNDAY_NOON + timedelta(hours=3))
        assert w["feed"].calls == first
        run(w, SUNDAY_NOON + timedelta(hours=13))
        assert w["feed"].calls == first * 2

    def test_no_test_reads_the_real_schedule(self):
        assert GW.LIVE is False


REPEAT_AT = USA_CANADA                                             # Tuesday 4:30pm Central


def only_a_repeat(w, **kw):
    w["feed"].days.clear()
    w["feed"].add_airing(airing("a1", "Canada vs. United States (M)", REPEAT_AT, **kw))


class TestRepeats:
    def test_a_real_day_of_the_guide_has_live_games_and_shows_but_no_repeat_to_send(self):
        payload = json.loads((DATA / "espn_guide_20261213.json").read_text(encoding="utf-8"))
        assert len(payload["data"]["airings"]) >= 8
        assert GW.parse_guide(payload) == [], "live games are the scoreboard's; other sports and shows are not ours"

    def test_a_repeat_is_read_as_a_repeat(self):
        g = GW.parse_guide({"data": {"airings": [airing("a1", "Canada vs. United States (M)", REPEAT_AT)]}})[0]
        assert (g.game_id, g.title, g.side, g.channels, g.repeat, g.off) == (
            "espnair:a1", "Canada vs. United States", "m", ["ESPNU"], True, False)
        w = GW.parse_guide({"data": {"airings": [
            airing("a2", "Lexus Global Lacrosse Games Women's Championship (Championship)", REPEAT_AT)]}})[0]
        assert w.side == "w" and w.repeat

    @pytest.mark.parametrize("item, why", [
        (airing("b1", "Canada vs. United States (M)", REPEAT_AT, re_air=False), "a live showing is the scoreboard's"),
        (airing("b2", "Canada vs. United States (M)", REPEAT_AT, network="ESPN+", kind="online"), "a paid service"),
        (airing("b3", "Canada vs. United States (M)", REPEAT_AT, network="Some New Channel"), "a channel not known"),
        (airing("b4", "Lexus Global Lacrosse Games Men's Post-Game", REPEAT_AT), "a studio show"),
        (airing("b5", "Duke vs. Princeton", REPEAT_AT, sport="Basketball"), "another sport"),
        ({"id": "b6", "isReAir": True, "sport": {"name": "Lacrosse"}}, "a line that changed shape"),
    ])
    def test_what_is_not_a_repeat_to_send(self, item, why):
        assert GW.parse_guide({"data": {"airings": [item]}}) == [], why

    def test_a_guide_that_changed_shape_gives_nothing_not_a_guess(self):
        day = SUNDAY_NOON.date()
        assert GW.fetch_guide_day(day, lambda req, timeout=0: io.BytesIO(b'{"errors":[{"message":"no"}]}')) is None
        assert GW.fetch_guide_day(day, lambda req, timeout=0: io.BytesIO(b"<html>")) is None
        assert GW.fetch_guide_day(day, lambda req, timeout=0: io.BytesIO(b'{"data":{"airings":[]}}')) == []

    def test_in_a_week_with_no_live_game_a_repeat_is_sent_and_says_so(self, w):
        only_a_repeat(w)
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 1
        run(w, MONDAY_3PM)
        assert notes(w, "Ryder Cole") == [{
            "title": "Game of the week: Canada vs. United States",
            "body": "This is a repeat of a game already played. Tuesday, December 8 at 4:30 PM Central. It is on ESPNU, "
                    "which comes with most cable and live TV streaming plans. Watch it if you can. From Nashville Dogs.",
            "from_name": "Nashville Dogs"}]
        sent = mail(w, "gamewatch:%")
        assert len(sent) == 1 and "This is a repeat of a game already played." in sent[0]["text_body"]
        assert "Where to watch" not in sent[0]["text_body"] and "Where to watch" not in sent[0]["html_body"]

    def test_a_live_game_comes_before_a_repeat_even_on_a_paid_service(self, w):
        only_a_repeat(w, network="ESPN2")
        w["feed"].add("nll", game(2, "Georgia Swarm", "Toronto Rock", USA_CANADA + timedelta(hours=1), ["ESPN+"]))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 1
        assert w["conn"].execute("SELECT game_id FROM game_picks").fetchone()[0] == "espn:2"

    def test_a_repeat_early_in_the_week_waits_for_a_live_game_later_in_it(self, w):
        only_a_repeat(w)
        saturday = datetime(2026, 12, 12, 19, 0, tzinfo=UTC)
        w["feed"].add("nll", game(3, "Georgia Swarm", "Toronto Rock", saturday, ["ESPN+"]))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0
        assert run(w, datetime(2026, 12, 10, 18, 0, tzinfo=UTC))["picked"] == 1
        assert w["conn"].execute("SELECT game_id FROM game_picks").fetchone()[0] == "espn:3"

    def test_a_repeat_at_an_hour_a_family_cannot_watch_is_never_picked(self, w):
        w["feed"].days.clear()
        w["feed"].add_airing(airing("a1", "Canada vs. United States (M)", datetime(2026, 12, 9, 8, 0, tzinfo=UTC)))
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0, "2am on a school night"

    def test_a_womens_team_is_sent_a_womens_repeat(self, w):
        only_a_repeat(w)
        w["feed"].add_airing(airing("a2", "Australia vs. United States (W)", REPEAT_AT + timedelta(hours=1)))
        turn_on(w)
        turn_on(w, "w", team="blue")
        run(w, SUNDAY_NOON)
        run(w, MONDAY_3PM)
        assert "Canada vs. United States" in notes(w, "Ryder Cole")[0]["title"]
        assert "Australia vs. United States" in notes(w, "Blake Rivers")[0]["title"]

    def test_a_repeat_dropped_from_the_guide_is_not_sent(self, w):
        only_a_repeat(w)
        turn_on(w)
        run(w, SUNDAY_NOON)
        w["feed"].guide.clear()
        w["conn"].execute("UPDATE tv_games SET seen_at = ?", ((MONDAY_3PM - timedelta(hours=30)).isoformat(),))
        w["conn"].execute("DELETE FROM meta WHERE key = 'game_watch_read_at'")
        w["conn"].commit()
        assert run(w, MONDAY_3PM)["players"] == 0 and notes(w, "Ryder Cole") == []

    def test_when_the_guide_cannot_be_read_live_games_go_on(self, w):
        w["feed"].guide_down = True
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 1
        assert w["feed"].guide_calls == 1, "the guide is not waited on day after day"
        assert run(w, MONDAY_3PM)["players"] == 4

    def test_repeats_can_be_switched_off_on_their_own(self, w, monkeypatch):
        monkeypatch.setattr(GW, "REPEATS", False)
        only_a_repeat(w)
        turn_on(w)
        assert run(w, SUNDAY_NOON)["picked"] == 0 and w["feed"].guide_calls == 0

    def test_a_database_from_before_repeats_gains_the_column(self, tmp_path):
        path = tmp_path / "old.db"
        old = Store(connect(path)).conn
        old.execute("ALTER TABLE tv_games DROP COLUMN repeat")
        old.commit()
        old.close()
        conn = Store(connect(path)).conn
        GW.store_games(conn, GW.parse_guide({"data": {"airings": [airing("a1", "A vs. B", REPEAT_AT)]}}), SUNDAY_NOON)
        assert conn.execute("SELECT repeat FROM tv_games").fetchone()[0] == 1
