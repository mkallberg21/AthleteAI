"""A clip sent to one team is passed to the other coaches, who send it to theirs with one button (offdays/clip_share.py).

What these hold in place: the other coaches are told and their players are not, one press makes the team its own
copy and tells its players, a team is never offered a video it has, a coach can only send to their own team, and an
uploaded video is one file however many teams have it.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import clip_for, clip_share, guardians, invites, mailer, staff_film
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

YEAR = date.today().year
YOUTUBE = "https://youtu.be/dQw4w9WgXcQ"


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def p(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, invites, guardians):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    monkeypatch.setattr("offdays.config.CONFIG", patched)
    store = Store(connect(tmp_path / "share.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    teams = {name: store.create_team(org, name) for name in ("2031 Red", "2031 Blue", "2032 White")}
    coaches = {}
    for name, email, team in (("Coach Tommy", "tommy@example.com", "2031 Red"), ("Coach Jo", "jo@example.com", "2031 Blue"),
                              ("Coach Lee", "", "2032 White")):
        coaches[team] = store.create_user(org, "coach", name, email=email or None)
        store.assign_staff_to_team(coaches[team]["id"], teams[team]["id"])
    kids = {}
    for name, team in (("Ryder Cole", "2031 Red"), ("Blake Stone", "2031 Blue"), ("Brook Lane", "2031 Blue")):
        kids[name] = store.create_user(org, "athlete", name, birth_year=YEAR - 13, dominant_hand="right")
        store.join_team(teams[team]["join_code"], kids[name]["id"])
    store.conn.execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (org,))
    store.conn.commit()
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "tommy": coaches["2031 Red"],
           "jo": coaches["2031 Blue"], "lee": coaches["2032 White"], "red": teams["2031 Red"]["id"],
           "blue": teams["2031 Blue"]["id"], "white": teams["2032 White"]["id"], "kids": kids,
           "client": TestClient(api_module.app), "rec": rec}
    api_module._store = None


def bearer(person):
    return {"Authorization": f"Bearer {person['token']}"}


def add(p, who="tommy", title="Sliding early off the crease", **aim):
    r = p["client"].post("/api/coach/clips", headers=bearer(p[who]), json={
        "video": YOUTUBE, "title": title, "focus": "The crease defender moves before the dodge commits", "end_s": 60, **aim})
    assert r.status_code == 201, r.text
    return r.json()


def shared(p, who):
    return p["client"].get("/api/coach/clips", headers=bearer(p[who])).json()["shared"]


def send(p, who, clip_id, team):
    return p["client"].post(f"/api/coach/clips/{clip_id}/send", headers=bearer(p[who]), json={"team_id": p[team]})


def film_of(p, kid):
    return [c["title"] for c in p["client"].get("/api/film", headers=bearer(p["kids"][kid])).json()["clips"]
            if c["title"].startswith("Sliding")]


def notes(p, kid):
    return [dict(r) for r in p["conn"].execute(
        "SELECT title FROM notifications WHERE user_id = ? AND kind = ?", (p["kids"][kid]["id"], clip_for.KIND))]


class TestTheOtherCoachesAreTold:
    def test_a_coach_sending_to_their_team_emails_the_others_who_have_another_team(self, p):
        clip = add(p, for_team_id=p["red"])
        assert clip["reach"]["coaches_told"] == 2
        mailer.flush(p["conn"])
        assert sorted(m["to"] for m in p["rec"].sent) == ["jo@example.com", "matt@example.com"]
        mail = next(m for m in p["rec"].sent if m["to"] == "jo@example.com")
        assert mail["subject"] == "Coach Tommy sent a film clip to 2031 Red"
        assert "Hi Coach," in mail["text"] and "\u201cSliding early off the crease\u201d (YouTube)" in mail["text"]
        assert "What to watch for: The crease defender moves before the dodge commits" in mail["text"]
        assert "press \u201cSend to 2031 Blue\u201d" in mail["text"]
        assert "Nothing goes to your players unless you press it." in mail["text"]
        assert '<a href="https://app.0ffdays.com/app/coach.html#film-card"' in mail["html"], "the link is a hyperlink"
        assert "Stop these emails" in mail["html"]

    def test_the_same_when_the_director_sends_one(self, p):
        clip = add(p, who="director", for_team_id=p["blue"])
        assert clip["reach"]["coaches_told"] == 1                              # Tommy; Lee has no address
        mailer.flush(p["conn"])
        (mail,) = p["rec"].sent
        assert mail["to"] == "tommy@example.com" and mail["subject"] == "Matt Kallberg sent a film clip to 2031 Blue"

    def test_their_players_are_told_nothing_until_their_coach_sends_it(self, p):
        add(p, for_team_id=p["red"])
        assert film_of(p, "Blake Stone") == [] and notes(p, "Blake Stone") == []

    def test_a_clip_for_one_player_or_for_everyone_is_not_passed_on(self, p):
        assert add(p, for_athlete_id=p["kids"]["Ryder Cole"]["id"])["reach"]["coaches_told"] == 0
        assert add(p, title="Sliding for all")["reach"]["coaches_told"] == 0
        assert shared(p, "jo") == [] and shared(p, "director") == []
        mailer.flush(p["conn"])
        assert [m for m in p["rec"].sent if "film clip" in m["subject"]] == []

    def test_a_program_holding_its_email_emails_nobody_and_still_shows_it_on_the_dashboard(self, p):
        p["conn"].execute("UPDATE organizations SET mail_hold = 1 WHERE id = ?", (p["org"],))
        p["conn"].commit()
        assert add(p, for_team_id=p["red"])["reach"]["coaches_told"] == 0
        mailer.flush(p["conn"])
        assert p["rec"].sent == [] and len(shared(p, "jo")) == 1

    def test_a_coach_who_stopped_these_emails_gets_none(self, p):
        mailer.set_preference(p["conn"], p["jo"]["id"], clip_share.MAIL_KIND, False)
        assert add(p, for_team_id=p["red"])["reach"]["coaches_told"] == 1
        page = p["client"].get(mailer.unsubscribe_url(p["director"]["id"], clip_share.MAIL_KIND).replace("https://app.0ffdays.com", ""))
        assert page.status_code == 200 and "another coach sends a film clip" in page.text


class TestOneButton:
    def test_the_dashboard_lists_it_with_a_button_for_each_of_their_teams(self, p):
        clip = add(p, for_team_id=p["red"])
        (offer,) = shared(p, "jo")
        assert (offer["id"], offer["from"], offer["from_team"], offer["mine"]) == (clip["id"], "Coach Tommy", "2031 Red", False)
        assert [t["name"] for t in offer["teams"]] == ["2031 Blue"]
        (offer,) = shared(p, "director")
        assert [t["name"] for t in offer["teams"]] == ["2031 Blue", "2032 White"]
        assert shared(p, "tommy") == [], "the coach who sent it has no other team to send it to"

    def test_one_press_gives_the_team_its_own_copy_and_tells_its_players(self, p):
        clip = add(p, for_team_id=p["red"])
        r = send(p, "jo", clip["id"], "blue")
        assert r.status_code == 201, r.text
        assert r.json()["for"] == "2031 Blue" and r.json()["reach"] == {"told": 2, "cannot_see": [], "coaches_told": 0}
        assert film_of(p, "Blake Stone") == ["Sliding early off the crease"] == film_of(p, "Brook Lane")
        assert notes(p, "Blake Stone") == [{"title": "New film clip from Coach Jo"}]
        copy = p["conn"].execute("SELECT * FROM clips WHERE id = ?", (r.json()["id"],)).fetchone()
        assert (copy["video_id"], copy["focus"], copy["end_s"], copy["shared_from"], copy["created_by"]) == (
            "dQw4w9WgXcQ", "The crease defender moves before the dodge commits", 60, clip["id"], p["jo"]["id"])
        mine = p["client"].get("/api/coach/clips", headers=bearer(p["jo"])).json()["clips"]
        assert [(c["title"], c["for"]) for c in mine] == [("Sliding early off the crease", "2031 Blue")]

    def test_a_team_that_has_it_is_not_offered_it_or_sent_it_again(self, p):
        clip = add(p, for_team_id=p["red"])
        assert send(p, "jo", clip["id"], "blue").status_code == 201
        assert shared(p, "jo") == []
        again = send(p, "jo", clip["id"], "blue")
        assert again.status_code == 400 and again.json()["detail"] == "That team already has this clip."
        assert len(notes(p, "Blake Stone")) == 1
        (offer,) = shared(p, "director")
        assert [t["name"] for t in offer["teams"]] == ["2032 White"] and offer["from"] == "Coach Tommy", "one row per video"

    def test_passing_it_along_does_not_email_the_coaches_a_second_time(self, p):
        clip = add(p, for_team_id=p["red"])
        mailer.flush(p["conn"])
        before = len(p["rec"].sent)
        send(p, "jo", clip["id"], "blue")
        mailer.flush(p["conn"])
        assert len(p["rec"].sent) == before

    def test_a_coach_can_send_only_to_their_own_team(self, p):
        clip = add(p, for_team_id=p["red"])
        assert send(p, "jo", clip["id"], "white").status_code == 403
        other = p["store"].create_org("Other Club")
        stranger = p["store"].create_user(other, "director", "Sam Away")
        elsewhere = p["store"].create_team(other, "Elsewhere")
        r = p["client"].post(f"/api/coach/clips/{clip['id']}/send", headers=bearer(stranger), json={"team_id": elsewhere["id"]})
        assert r.status_code == 400
        assert p["conn"].execute("SELECT COUNT(*) FROM clips WHERE shelf = ''").fetchone()[0] == 1

    def test_a_coach_cannot_remove_another_teams_clip(self, p):
        clip = add(p, for_team_id=p["red"])
        r = p["client"].delete(f"/api/coach/clips/{clip['id']}", headers=bearer(p["jo"]))
        assert r.status_code == 403
        assert film_of(p, "Ryder Cole") == ["Sliding early off the crease"]
        assert p["client"].delete(f"/api/coach/clips/{clip['id']}", headers=bearer(p["director"])).json() == {"retired": True}

    def test_a_clip_for_one_player_cannot_be_sent_on_by_its_number(self, p):
        clip = add(p, for_athlete_id=p["kids"]["Ryder Cole"]["id"])
        assert send(p, "director", clip["id"], "blue").status_code == 400
        assert film_of(p, "Blake Stone") == []

    def test_it_drops_off_the_list_after_a_month(self, p):
        add(p, for_team_id=p["red"])
        old = (datetime.now(timezone.utc) - timedelta(days=clip_share.OFFER_DAYS + 1)).isoformat()
        p["conn"].execute("UPDATE clips SET created_at = ?", (old,))
        p["conn"].commit()
        assert shared(p, "jo") == []

    def test_removing_the_first_teams_clip_leaves_the_other_teams_copy(self, p):
        clip = add(p, for_team_id=p["red"])
        send(p, "jo", clip["id"], "blue")
        p["client"].delete(f"/api/coach/clips/{clip['id']}", headers=bearer(p["tommy"]))
        assert film_of(p, "Blake Stone") == ["Sliding early off the crease"] and film_of(p, "Ryder Cole") == []


class TestAnUploadedVideoIsOneFile:
    @pytest.fixture
    def upload(self, p, monkeypatch, tmp_path):
        removed = []
        monkeypatch.setattr(staff_film, "remove", lambda name: removed.append(name))
        monkeypatch.setattr(staff_film, "path_for", lambda name: tmp_path / name)
        made = p["store"].create_clip(p["org"], "abc123.mp4", "Our ride from Saturday", provider="upload", start_s=0,
                                      end_s=40, created_by=p["tommy"]["id"], media_bytes=5_000_000, for_team_id=p["red"])
        return {"id": made["id"], "removed": removed}

    def test_the_copy_points_at_the_same_file_and_is_counted_once(self, p, upload):
        r = send(p, "jo", upload["id"], "blue")
        assert r.status_code == 201, r.text
        rows = p["conn"].execute("SELECT video_id, media_bytes FROM clips WHERE provider = 'upload' ORDER BY id").fetchall()
        assert [(x["video_id"], x["media_bytes"]) for x in rows] == [("abc123.mp4", 5_000_000), ("abc123.mp4", 0)]
        assert p["store"].uploaded_video_bytes(p["org"]) == 5_000_000

    def test_the_file_stays_until_the_last_clip_using_it_is_removed(self, p, upload):
        copy = send(p, "jo", upload["id"], "blue").json()
        assert p["store"].retire_clip(p["org"], upload["id"]) is True
        assert upload["removed"] == [], "Blue still has it"
        assert p["store"].uploaded_video_bytes(p["org"]) == 5_000_000, "and it still counts against the allowance"
        assert p["store"].retire_clip(p["org"], copy["id"]) is True
        assert upload["removed"] == ["abc123.mp4"] and p["store"].uploaded_video_bytes(p["org"]) == 0

    def test_erasing_a_player_deletes_the_file_of_a_video_uploaded_for_them(self, p, monkeypatch, tmp_path):
        removed = []
        monkeypatch.setattr(staff_film, "remove", lambda name: removed.append(name))
        monkeypatch.setattr(staff_film, "path_for", lambda name: tmp_path / name)
        ryder = p["kids"]["Ryder Cole"]["id"]
        p["store"].create_clip(p["org"], "ryder1.mp4", "Your shot from Saturday", provider="upload", start_s=0, end_s=30,
                               created_by=p["tommy"]["id"], media_bytes=1_000_000, for_athlete_id=ryder)
        guardians.erase_athlete(p["conn"], ryder, "all", requested_by="test")
        assert removed == ["ryder1.mp4"]
