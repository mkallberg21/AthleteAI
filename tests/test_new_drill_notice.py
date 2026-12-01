"""An athlete is told when a coach puts a new drill on their list (offdays/new_drills.py)."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import guardians, library, mailer, new_drills
from offdays.db import connect
from offdays.store import Store

SPORT = "lacrosse"
STATIC = Path(__file__).resolve().parent.parent / "offdays" / "web" / "static"
CLAMP = {"name": "Face Off Clamp", "based_on": "gen_plank", "description": "Set the clamp, hold it, then pop out.",
         "setup_hint": "Side-on, whole body in frame."}
STARTER = ["lax_ground_ball_everyday", "lax_wall_ball_strong", "lax_wall_ball_offhand", "lax_shooting"]


@pytest.fixture
def w(tmp_path):
    store = Store(connect(tmp_path / "nd.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport=SPORT)
    director = store.create_user(org, "director", "Matt Kallberg")
    coach = store.create_user(org, "coach", "Joel White")
    locked = store.create_user(org, "coach", "Coach Mike")
    red = store.create_team(org, "2031 Red", "2026")
    blue = store.create_team(org, "2031 Blue", "2026")
    store.assign_staff_to_team(coach["id"], red["id"])
    store.assign_staff_to_team(locked["id"], blue["id"])
    ryder = store.create_user(org, "athlete", "Ryder Cole", birth_year=2012)
    sam = store.create_user(org, "athlete", "Sam Lee", birth_year=2012)
    far = store.create_user(org, "athlete", "Far Away", birth_year=2012)
    both = store.create_user(org, "athlete", "On Both", birth_year=2012)
    gone = store.create_user(org, "athlete", "Left Club", birth_year=2012)
    for team, kid in ((red, ryder), (red, sam), (blue, far), (red, both), (blue, both), (red, gone)):
        store.join_team(team["join_code"], kid["id"])
    store.conn.execute("UPDATE users SET active = 0 WHERE id = ?", (gone["id"],))
    store.conn.commit()
    other_org = store.create_org("Other Club", sport=SPORT)
    other_dir = store.create_user(other_org, "director", "Other Dir")
    out = {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "locked": locked,
           "red": red["id"], "blue": blue["id"], "ryder": ryder, "sam": sam, "far": far, "both": both, "gone": gone,
           "other_dir": other_dir, "client": TestClient(api_module.app)}
    yield out
    api_module._store = None


def h(w, who):
    return {"Authorization": f"Bearer {w[who]['token']}"}


def notes(w, who):
    feed = w["client"].get("/api/notifications", headers=h(w, who)).json()
    return [n for n in feed["notifications"] if n["kind"] == "drill_new"]


def put_team(w, keys, team="red", who="coach"):
    r = w["client"].put(f"/api/coach/teams/{w[team]}/drills", json={"drill_keys": keys}, headers=h(w, who))
    assert r.status_code == 200, r.text
    return r.json()


class TestADrillForATeam:
    def test_every_athlete_on_the_team_is_told_and_nobody_else(self, w):
        out = put_team(w, [*STARTER, "gen_wall_sit"])
        assert out["athletes_notified"] == 3
        for kid in ("ryder", "sam", "both"):
            (n,) = notes(w, kid)
            assert n["title"] == "New drill from Joel White: Wall Sit" and n["read_at"] is None
            assert n["link"] == "drill:gen_wall_sit"
            assert "Wall Sit is on your drill list now" in n["body"]
        assert notes(w, "far") == []
        # someone who has left the club (and can no longer sign in) is not written to either
        assert w["conn"].execute("SELECT COUNT(*) FROM notifications WHERE user_id = ?", (w["gone"]["id"],)).fetchone()[0] == 0
        assert w["client"].get("/api/notifications", headers=h(w, "ryder")).json()["unread"] == 1

    def test_several_at_once_are_one_notification_that_names_them(self, w):
        put_team(w, [*STARTER, "gen_wall_sit", "gen_lunge", "gen_dead_bug"])
        (n,) = notes(w, "ryder")
        assert n["title"] == "3 new drills from Joel White"
        assert sorted(n["link"][len("drill:"):].split(",")) == ["gen_dead_bug", "gen_lunge", "gen_wall_sit"]
        for name in ("Wall Sit", "Lunge", "Dead Bug"):
            assert name in n["body"]

    def test_saving_the_same_list_again_tells_nobody(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"])
        assert put_team(w, [*STARTER, "gen_wall_sit"])["athletes_notified"] == 0
        assert len(notes(w, "ryder")) == 1

    def test_taking_a_drill_away_tells_nobody(self, w):
        assert put_team(w, STARTER[:2])["athletes_notified"] == 0
        assert notes(w, "ryder") == []

    def test_a_second_drill_later_is_a_second_notification_for_that_drill_only(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"])
        put_team(w, [*STARTER, "gen_wall_sit", "gen_lunge"])
        assert [n["link"] for n in notes(w, "ryder")].count("drill:gen_lunge") == 1
        assert len(notes(w, "ryder")) == 2

    def test_off_and_straight_back_on_is_not_new(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"])
        put_team(w, STARTER)
        assert put_team(w, [*STARTER, "gen_wall_sit"])["athletes_notified"] == 0
        assert len(notes(w, "ryder")) == 1

    def test_an_athlete_who_already_had_it_through_another_team_is_not_told(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"], team="blue", who="director")
        assert len(notes(w, "both")) == 1 and len(notes(w, "far")) == 1
        put_team(w, [*STARTER, "gen_wall_sit"])
        assert len(notes(w, "both")) == 1, "already on this athlete's list through the other team"
        assert len(notes(w, "ryder")) == 1

    def test_a_refused_change_tells_nobody(self, w):
        r = w["client"].put(f"/api/coach/teams/{w['red']}/drills", json={"drill_keys": ["no_such_drill"]}, headers=h(w, "coach"))
        assert r.status_code == 400 and notes(w, "ryder") == []
        r = w["client"].put(f"/api/coach/teams/{w['blue']}/drills", json={"drill_keys": [*STARTER, "gen_lunge"]}, headers=h(w, "coach"))
        assert r.status_code == 403 and notes(w, "far") == []

    def test_another_programs_director_cannot_reach_this_team(self, w):
        r = w["client"].put(f"/api/coach/teams/{w['red']}/drills", json={"drill_keys": [*STARTER, "gen_lunge"]}, headers=h(w, "other_dir"))
        assert notes(w, "ryder") == [] or r.status_code >= 400
        assert notes(w, "ryder") == []


class TestADrillForOnePlayer:
    def test_only_that_player_is_told(self, w):
        r = w["client"].put(f"/api/coach/athletes/{w['ryder']['id']}/drills", json={"drill_keys": ["gen_wall_sit"]}, headers=h(w, "coach"))
        assert r.status_code == 200 and r.json()["athletes_notified"] == 1
        (n,) = notes(w, "ryder")
        assert n["title"] == "New drill from Joel White: Wall Sit" and n["link"] == "drill:gen_wall_sit"
        assert notes(w, "sam") == []

    def test_a_drill_the_team_already_has_is_not_new(self, w):
        r = w["client"].put(f"/api/coach/athletes/{w['ryder']['id']}/drills", json={"drill_keys": [STARTER[0]]}, headers=h(w, "coach"))
        assert r.json()["athletes_notified"] == 0 and notes(w, "ryder") == []

    def test_keeping_one_and_adding_another_announces_only_the_other(self, w):
        url = f"/api/coach/athletes/{w['ryder']['id']}/drills"
        w["client"].put(url, json={"drill_keys": ["gen_wall_sit"]}, headers=h(w, "coach"))
        w["client"].put(url, json={"drill_keys": ["gen_wall_sit", "gen_lunge"]}, headers=h(w, "coach"))
        assert [n["link"] for n in notes(w, "ryder")] .count("drill:gen_lunge") == 1 and len(notes(w, "ryder")) == 2


class TestADrillOfTheCoachsOwn:
    def test_made_for_a_team_it_is_announced_to_the_team(self, w):
        r = w["client"].post("/api/coach/drills", json={**CLAMP, "team_id": w["red"]}, headers=h(w, "coach"))
        assert r.status_code == 201 and r.json()["athletes_notified"] == 3
        (n,) = notes(w, "sam")
        assert n["title"] == "New drill from Joel White: Face Off Clamp" and n["link"] == f"drill:{r.json()['key']}"
        assert notes(w, "far") == []

    def test_made_for_one_player_it_is_announced_to_that_player(self, w):
        r = w["client"].post("/api/coach/drills", json={**CLAMP, "athlete_id": w["ryder"]["id"]}, headers=h(w, "coach"))
        assert r.json()["athletes_notified"] == 1 and len(notes(w, "ryder")) == 1 and notes(w, "sam") == []

    def test_made_for_nobody_yet_it_is_announced_to_nobody(self, w):
        r = w["client"].post("/api/coach/drills", json=CLAMP, headers=h(w, "coach"))
        assert r.status_code == 201 and r.json()["athletes_notified"] == 0
        assert all(notes(w, k) == [] for k in ("ryder", "sam", "far", "both"))


class TestWhatTheAthleteAndParentGet:
    def test_the_link_names_drills_the_athlete_can_really_open(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"])
        mine = {d["key"] for d in w["client"].get("/api/me/drills", headers=h(w, "ryder")).json()["drills"]}
        assert set(notes(w, "ryder")[0]["link"][len("drill:"):].split(",")) <= mine

    def test_marking_it_read_clears_it(self, w):
        put_team(w, [*STARTER, "gen_wall_sit"])
        (n,) = notes(w, "ryder")
        r = w["client"].post("/api/notifications/read", json={"notification_id": n["id"]}, headers=h(w, "ryder"))
        assert r.json()["marked"] == 1 and notes(w, "ryder")[0]["read_at"]
        assert notes(w, "sam")[0]["read_at"] is None

    def test_a_parent_gets_the_in_app_copy_and_no_email(self, w, monkeypatch):
        sent = []
        monkeypatch.setattr(mailer, "enqueue", lambda *a, **k: sent.append(k) or 1)
        inv = guardians.create_invite(w["conn"], w["ryder"]["id"], created_by=w["director"]["id"])
        dana = guardians.redeem_invite(w["conn"], inv["code"], "Dana Cole", email="dana@example.com")
        put_team(w, [*STARTER, "gen_wall_sit"])
        copy = w["conn"].execute("SELECT title, is_copy FROM notifications WHERE user_id = ? AND kind = 'drill_new'",
                                 (dana["guardian_id"],)).fetchone()
        assert copy["is_copy"] == 1 and copy["title"] == "New drill from Joel White: Wall Sit"
        assert sent == [], "a new drill is shown in the app; nobody is emailed about it"

    def test_the_words_follow_the_house_rules(self):
        for names in (["Wall Sit"], ["Wall Sit", "Lunge"], ["A", "B", "C"]):
            for by in ("Joel White", ""):
                title, body = new_drills.words(names, by)
                text = title + " " + body
                assert not any(c in text for c in "\u2013\u2014") and " - " not in text
                assert not any(f" {p} " in f" {text.lower()} " for p in ("he", "she", "his", "her"))
        assert new_drills.words(["Wall Sit"], "")[0] == "New drill from your coach: Wall Sit"
        assert "A, B and C" in new_drills.words(["A", "B", "C"], "x")[1]


class TestTheAthletesScreen:
    def test_the_home_screen_shows_it_and_marks_the_drill(self):
        page = (STATIC / "capture.html").read_text(encoding="utf-8")
        for needle in ('id="new-drills-card"', "New from your coach", 'id="new-drills-seen"', "data-new-drill",
                       "n.kind === 'drill_new'", "notification_id: n.id", "sawNewDrill(d.key)"):
            assert needle in page, needle
        assert page.index('id="new-drills-card"') < page.index('id="drill-card"'), "above the drill list, not below it"
