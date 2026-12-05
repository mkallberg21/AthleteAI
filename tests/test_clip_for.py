"""A film clip for one team or one player (offdays/clip_for.py).

What these hold in place: nobody else can see or open it, the player is told and a parent reads the same words,
the coach is told who cannot be shown it, and a coach can only aim a clip at their own teams and players.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import clip_for, guardians, invites, mailer
from offdays import notifications as N
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

YEAR = date.today().year
YOUTUBE = "https://youtu.be/dQw4w9WgXcQ"
FACEBOOK = "https://www.facebook.com/reel/1234567890123"


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: r)
    return r


@pytest.fixture
def p(tmp_path, monkeypatch, rec):
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, invites, guardians):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    store = Store(connect(tmp_path / "cf.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg")
    red = store.create_team(org, "2031 Red")
    blue = store.create_team(org, "2031 Blue")
    red_coach = store.create_user(org, "coach", "Coach Tommy")
    store.assign_staff_to_team(red_coach["id"], red["id"])

    def kid(name, team, age=13):
        a = store.create_user(org, "athlete", name, birth_year=YEAR - age, dominant_hand="right")
        store.join_team(team["join_code"], a["id"])
        return a

    ryder = kid("Ryder Cole", red)
    mason = kid("Mason Hart", red)
    young = kid("Eli Young", red, age=11)
    blake = kid("Blake Stone", blue)
    inv = guardians.create_invite(store.conn, ryder["id"], created_by=director["id"])
    parent = guardians.redeem_invite(store.conn, inv["code"], "Dana Cole", email="dana@example.com")
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "coach": red_coach, "red": red["id"],
           "blue": blue["id"], "ryder": ryder, "mason": mason, "young": young, "blake": blake, "parent": parent,
           "client": TestClient(api_module.app), "rec": rec}
    api_module._store = None


def bearer(person):
    return {"Authorization": f"Bearer {person['token']}"}


def add(p, who="director", video=YOUTUBE, title="Sliding early off the crease", **aim):
    body = {"video": video, "title": title, "focus": "The crease defender moves before the dodge commits"}
    if "facebook" not in video:
        body["end_s"] = 60
    return p["client"].post("/api/coach/clips", headers=bearer(p[who]), json={**body, **aim})


def offered(p, who):
    r = p["client"].get("/api/film", headers=bearer(p[who]))
    assert r.status_code == 200, r.text
    return {c["title"]: c.get("picked", "") for c in r.json()["clips"] if c["title"].startswith(("Sliding", "For", "Every"))}


def alerts(p, who, kind):
    return [dict(r) for r in p["conn"].execute(
        "SELECT title, body, link, is_copy FROM notifications WHERE user_id = ? AND kind = ? ORDER BY id",
        (p[who]["id"] if "id" in p[who] else p[who]["guardian_id"], kind))]


def release(p):
    p["conn"].execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (p["org"],))
    p["conn"].commit()


class TestWhoSeesIt:
    def test_a_clip_for_one_player_is_offered_to_that_player_only(self, p):
        r = add(p, for_athlete_id=p["ryder"]["id"])
        assert r.status_code == 201, r.text
        assert offered(p, "ryder") == {"Sliding early off the crease": "you"}
        assert offered(p, "mason") == {} and offered(p, "blake") == {}

    def test_a_clip_for_a_team_is_offered_to_that_team_only(self, p):
        assert add(p, for_team_id=p["red"]).status_code == 201
        assert offered(p, "ryder") == offered(p, "mason") == {"Sliding early off the crease": "team"}
        assert offered(p, "blake") == {}

    def test_a_clip_for_everyone_is_what_it_always_was(self, p):
        r = add(p)
        assert r.status_code == 201 and r.json()["for"] == "Everyone" and r.json()["reach"] == {"told": 0, "cannot_see": [], "coaches_told": 0}
        assert offered(p, "ryder") == offered(p, "blake") == {"Sliding early off the crease": ""}

    def test_what_was_picked_for_the_player_comes_first_then_the_team_then_the_rest(self, p):
        add(p, title="For Ryder", for_athlete_id=p["ryder"]["id"])
        add(p, title="For Red", for_team_id=p["red"])
        add(p, title="Everyone clip")                                       # the newest, which used to mean first
        assert list(offered(p, "ryder")) == ["For Ryder", "For Red", "Everyone clip"]

    def test_nobody_else_can_open_it_by_its_number(self, p):
        clip = add(p, for_athlete_id=p["ryder"]["id"]).json()
        for other in ("mason", "blake"):
            r = p["client"].post(f"/api/film/{clip['id']}/start", headers=bearer(p[other]))
            assert r.status_code >= 400, other
        assert p["conn"].execute("SELECT COUNT(*) FROM clip_watches").fetchone()[0] == 0
        assert p["client"].post(f"/api/film/{clip['id']}/start", headers=bearer(p["ryder"])).status_code == 201

    def test_a_clip_whose_team_is_gone_is_for_nobody_not_for_everybody(self, p):
        add(p, for_team_id=p["blue"])
        p["conn"].execute("DELETE FROM team_members WHERE team_id = ?", (p["blue"],))
        p["conn"].execute("DELETE FROM teams WHERE id = ?", (p["blue"],))
        p["conn"].commit()
        assert offered(p, "blake") == {} and offered(p, "ryder") == {}

    def test_a_player_who_leaves_the_team_stops_being_offered_its_clips(self, p):
        add(p, for_team_id=p["red"])
        p["conn"].execute("DELETE FROM team_members WHERE user_id = ?", (p["mason"]["id"],))
        p["conn"].commit()
        assert offered(p, "mason") == {} and offered(p, "ryder") != {}


class TestThePlayerIsTold:
    def test_one_player_gets_a_message_from_the_coach_saying_what_and_where(self, p):
        r = add(p, who="coach", for_athlete_id=p["ryder"]["id"])
        assert r.json()["reach"] == {"told": 1, "cannot_see": [], "coaches_told": 0} and r.json()["for"] == "Ryder Cole"
        (note,) = alerts(p, "ryder", N.Kind.COACH_MESSAGE)
        assert note["title"] == "Coach Tommy picked a film clip for you"
        assert note["body"] == ("\u201cSliding early off the crease\u201d is in Film study on your home screen. "
                                "What to watch for: The crease defender moves before the dodge commits.")
        assert note["link"] == "/app/capture.html"
        assert alerts(p, "mason", N.Kind.COACH_MESSAGE) == []

    def test_the_parent_reads_the_same_words_in_the_app_and_by_email(self, p):
        release(p)
        add(p, who="coach", for_athlete_id=p["ryder"]["id"])
        (kid,) = alerts(p, "ryder", N.Kind.COACH_MESSAGE)
        (copy,) = alerts(p, "parent", N.Kind.COACH_MESSAGE)
        assert (copy["title"], copy["body"], copy["is_copy"]) == (kid["title"], kid["body"], 1)
        mailer.flush(p["conn"])
        (mail,) = [m for m in p["rec"].sent if m["to"] == "dana@example.com"]
        assert kid["title"] in mail["text"] and "Sliding early off the crease" in mail["text"]
        assert "The crease defender moves before the dodge commits." in mail["text"]

    def test_a_program_holding_its_email_sends_the_parent_nothing_by_email(self, p):
        add(p, who="coach", for_athlete_id=p["ryder"]["id"])
        mailer.flush(p["conn"])
        assert p["rec"].sent == []
        assert len(alerts(p, "parent", N.Kind.COACH_MESSAGE)) == 1, "the copy in the app is still there"

    def test_a_team_gets_a_note_in_the_app_and_no_email(self, p):
        release(p)
        r = add(p, who="coach", for_team_id=p["red"])
        assert r.json()["reach"] == {"told": 3, "cannot_see": [], "coaches_told": 0} and r.json()["for"] == "2031 Red"
        for who in ("ryder", "mason", "young"):
            (note,) = alerts(p, who, clip_for.KIND)
            assert note["title"] == "New film clip from Coach Tommy"
        assert alerts(p, "blake", clip_for.KIND) == []
        mailer.flush(p["conn"])
        assert p["rec"].sent == []

    def test_a_clip_for_everyone_tells_nobody(self, p):
        add(p)
        assert p["conn"].execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0


class TestTheCoachIsToldWhoCannotSeeIt:
    def test_a_clip_the_one_player_could_never_be_shown_is_refused_with_the_reason(self, p):
        r = add(p, video=FACEBOOK, for_athlete_id=p["young"]["id"])
        assert r.status_code == 400
        assert "would not be shown" in r.json()["detail"] and "aged 13 and over" in r.json()["detail"]
        assert p["conn"].execute("SELECT COUNT(*) FROM clips WHERE shelf = ''").fetchone()[0] == 0
        assert p["conn"].execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 0

    def test_no_birth_year_on_file_is_said_in_those_words(self, p):
        p["conn"].execute("UPDATE users SET birth_year = NULL WHERE id = ?", (p["ryder"]["id"],))
        p["conn"].commit()
        r = add(p, video=FACEBOOK, for_athlete_id=p["ryder"]["id"])
        assert r.status_code == 400 and "no birth year is on file" in r.json()["detail"]

    def test_for_a_team_it_is_saved_and_the_coach_is_told_who_is_left_out(self, p):
        r = add(p, video=FACEBOOK, for_team_id=p["red"])
        assert r.status_code == 201, r.text
        assert r.json()["reach"] == {"told": 2, "cannot_see": ["Eli Young"], "coaches_told": 0}
        assert alerts(p, "young", clip_for.KIND) == [], "not told about a clip they cannot open"
        assert offered(p, "young") == {}


class TestACoachAimsOnlyAtTheirOwn:
    def test_not_at_another_coachs_team_or_player(self, p):
        assert add(p, who="coach", for_team_id=p["blue"]).status_code == 403
        assert add(p, who="coach", for_athlete_id=p["blake"]["id"]).status_code == 404
        assert add(p, who="coach", for_team_id=p["red"], for_athlete_id=p["ryder"]["id"]).status_code == 400
        assert p["conn"].execute("SELECT COUNT(*) FROM clips WHERE shelf = ''").fetchone()[0] == 0

    def test_not_at_a_team_or_player_in_another_program(self, p):
        store = p["store"]
        other = store.create_org("Other Club")
        team = store.create_team(other, "Elsewhere")
        stranger = store.create_user(other, "athlete", "Sam Away", birth_year=YEAR - 13)
        assert add(p, for_team_id=team["id"]).status_code == 404
        assert add(p, for_athlete_id=stranger["id"]).status_code == 404

    def test_the_list_offers_only_their_own_teams_and_players(self, p):
        aud = p["client"].get("/api/coach/clips", headers=bearer(p["coach"])).json()["audiences"]
        assert [t["name"] for t in aud["teams"]] == ["2031 Red"]
        assert [a["name"] for a in aud["athletes"]] == ["Eli Young", "Mason Hart", "Ryder Cole"]
        aud = p["client"].get("/api/coach/clips", headers=bearer(p["director"])).json()["audiences"]
        assert [t["name"] for t in aud["teams"]] == ["2031 Blue", "2031 Red"] and len(aud["athletes"]) == 4

    def test_a_coach_does_not_see_a_clip_picked_for_another_teams_player(self, p):
        add(p, title="For Blake", for_athlete_id=p["blake"]["id"])
        add(p, title="For Ryder", for_athlete_id=p["ryder"]["id"])
        mine = p["client"].get("/api/coach/clips", headers=bearer(p["coach"])).json()["clips"]
        assert [(c["title"], c["for"], c["for_kind"]) for c in mine] == [("For Ryder", "Ryder Cole", "you")]
        everything = p["client"].get("/api/coach/clips", headers=bearer(p["director"])).json()["clips"]
        assert {c["title"]: c["for"] for c in everything} == {"For Blake": "Blake Stone", "For Ryder": "Ryder Cole"}

    def test_who_has_watched_counts_only_the_players_it_is_for(self, p):
        add(p, title="For Ryder", for_athlete_id=p["ryder"]["id"])
        cover = p["client"].get(f"/api/coach/film/coverage?team_id={p['red']}", headers=bearer(p["director"])).json()
        (clip,) = cover["clips"]
        assert clip["for"] == "Ryder Cole" and [a["display_name"] for a in clip["not_yet"]] == ["Ryder Cole"]
        cover = p["client"].get(f"/api/coach/film/coverage?team_id={p['blue']}", headers=bearer(p["director"])).json()
        assert cover["clips"] == [], "a clip for a Red player is not Blue's to have missed"


class TestErasing:
    def test_erasing_a_player_takes_the_clips_picked_for_them(self, p):
        add(p, title="For Ryder", for_athlete_id=p["ryder"]["id"])
        add(p, title="Everyone clip")
        guardians.erase_athlete(p["conn"], p["ryder"]["id"], "all", requested_by="test")
        assert [r["title"] for r in p["conn"].execute("SELECT title FROM clips WHERE shelf = ''")] == ["Everyone clip"]
