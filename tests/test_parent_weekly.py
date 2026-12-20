"""The weekly email each parent gets about their own child (offdays/parent_weekly.py).

What these tests hold in place: one email per child; the comparison is a quarter of the team on days trained and
nothing finer; no other child's name or number, and no count of how many of the team are training, ever reaches a
family; and every email says what the numbers are not.
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import guardians as G
from offdays import mailer
from offdays import parent_weekly as W
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

MONDAY = date(2026, 11, 30)                 # so the week reported is Nov 23 to Nov 29
WEEK = [date(2026, 11, 23) + timedelta(days=n) for n in range(7)]
BEFORE = [date(2026, 11, 16) + timedelta(days=n) for n in range(7)]
TEAMMATES = ["Avery Stone", "Blake Rivers", "Casey Flint", "Devon Marsh", "Emery Vale", "Finley Brook", "Gray Holt"]


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


def train(store, kid, day, drill="gen_squat"):
    rng = random.Random(kid["id"] * 1000 + day.toordinal() + len(drill))
    started = store.start_session(kid["id"], drill)
    t, reps = 0, []
    for i in range(20):
        t += max(600, int(rng.gauss(1500, 220)))
        value = 74.0 + rng.uniform(-3, 3)
        reps.append({"t_ms": t, "hand": "left" if i % 2 else "right", "confidence": 0.9,
                     "rom": value, "peak": value, "cycle_ms": 1150 + rng.randint(-120, 120)})
    store.submit_session(kid["id"], started["session_id"], started["nonce"], duration_ms=t + 900, reps=reps, mean_confidence=0.9)
    stamp = day.isoformat() + "T18:00:00+00:00"
    store.conn.execute("UPDATE sessions SET submitted_at = ?, completed_at = ? WHERE id = ?", (stamp, stamp, started["session_id"]))
    store.conn.commit()


def parent_of(store, kid, director, name, email):
    invite = G.create_invite(store.conn, kid["id"], director["id"], email)
    made = G.redeem_invite(store.conn, invite["code"], name, email=email)
    G.set_consent(store.conn, kid["id"], made["guardian_id"], G.Scope.PARTICIPATION, True)
    return made


@pytest.fixture
def w(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    monkeypatch.setattr(mailer, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    store = Store(connect(tmp_path / "pw.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    red = store.create_team(org, "2031 Red", "2026")
    small = store.create_team(org, "2032 White", "2026")
    other_coach = store.create_user(org, "coach", "Coach Mike")
    store.assign_staff_to_team(other_coach["id"], small["id"])
    kids = {}
    for name in ["Ryder Cole", "Robin Cole", *TEAMMATES]:
        kids[name] = store.create_user(org, "athlete", name, birth_year=2013, dominant_hand="right")
        store.join_team(red["join_code"], kids[name]["id"])
    solo = store.create_user(org, "athlete", "Sky Lone", birth_year=2014, dominant_hand="right")
    store.join_team(small["join_code"], solo["id"])
    dana = parent_of(store, kids["Ryder Cole"], director, "Dana Cole", "dana@example.com")
    second = G.create_invite(store.conn, kids["Robin Cole"]["id"], director["id"], "dana@example.com")
    G.link_existing(store.conn, second["code"], dana["guardian_id"])        # one parent, two children
    G.set_consent(store.conn, kids["Robin Cole"]["id"], dana["guardian_id"], G.Scope.PARTICIPATION, True)
    lone = parent_of(store, solo, director, "Lee Lone", "lee@example.com")
    store.conn.execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (org,))
    store.conn.commit()
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "other_coach": other_coach, "rec": rec,
           "kids": kids, "ryder": kids["Ryder Cole"], "robin": kids["Robin Cole"], "solo": solo, "dana": dana, "lone": lone,
           "client": TestClient(api_module.app)}
    api_module._store = None


def week(w, kid="ryder"):
    return W.build(w["conn"], w[kid]["id"], MONDAY)


class TestTheWeekItCovers:
    def test_it_is_the_week_that_finished(self, w):
        for day in (WEEK[1], WEEK[2], WEEK[2]):
            train(w["store"], w["ryder"], day)
        train(w["store"], w["ryder"], MONDAY)                 # this week: not yet
        train(w["store"], w["ryder"], BEFORE[3])
        r = week(w)
        assert (r.start, r.end) == (WEEK[0], WEEK[6])
        assert r.current.days == [WEEK[1].isoformat(), WEEK[2].isoformat()] and r.current.sessions == 3
        assert r.previous.sessions == 1 and r.current.reps > 0
        assert r.headline == "Ryder trained on 2 days this week."
        assert r.week_label == "Nov 23 to Nov 29" and r.team_name == "2031 Red"

    def test_the_subject_names_the_child_and_carries_no_number_about_them(self, w):
        assert W.subject_line(week(w)) == "Ryder's week in 0FFDAYS: Nov 23 to Nov 29"

    def test_an_athlete_who_left_gets_no_email(self, w):
        w["conn"].execute("UPDATE users SET active = 0 WHERE id = ?", (w["ryder"]["id"],))
        assert week(w) is None


class TestTheComparison:
    def test_it_is_a_quarter_of_the_team_on_days_trained(self, w):
        for day in WEEK[:3]:
            train(w["store"], w["ryder"], day)
        for day in WEEK[:5]:
            train(w["store"], w["kids"]["Avery Stone"], day)       # 1 of 8 teammates ahead
        assert W.BANDS[week(w).band] == "Top quarter"
        for name in ("Blake Rivers", "Casey Flint"):
            for day in WEEK[:4]:
                train(w["store"], w["kids"][name], day)             # 3 of 8 ahead
        r = week(w)
        assert W.BANDS[r.band] == "Upper half"
        html = W.render_html(r)
        assert "For days trained, Ryder was in the upper half of 2031 Red this week." in html and W.BAND_NOTE in html

    def test_reps_do_not_move_it(self, w):
        train(w["store"], w["ryder"], WEEK[0])
        for name in TEAMMATES[:3]:
            for _ in range(4):
                train(w["store"], w["kids"][name], WEEK[0])         # four times the sessions and reps, the same one day
        assert W.BANDS[week(w).band] == "Top quarter", "three teammates did more work on the day, none trained on more days"

    def test_a_small_team_gets_none(self, w):
        train(w["store"], w["solo"], WEEK[0])
        r = week(w, "solo")
        assert r.band is None and "Next to the rest of" not in W.render_html(r) and "quarter" not in W.render_text(r)

    def test_a_week_with_no_training_gets_none(self, w):
        train(w["store"], w["kids"]["Avery Stone"], WEEK[0])
        r = week(w)
        assert r.band is None and "quarter" not in W.render_html(r).lower()

    def test_no_other_child_and_no_count_of_the_team_reaches_a_family(self, w):
        for day in WEEK[:3]:
            train(w["store"], w["ryder"], day)
        for name in TEAMMATES[:3]:
            train(w["store"], w["kids"][name], WEEK[0])
        for kid in ("ryder", "robin"):
            r = week(w, kid)
            for out in (W.render_html(r), W.render_text(r), str(r.to_dict())):
                for name in [*TEAMMATES, "Sky Lone", "Robin" if kid == "ryder" else "Ryder"]:
                    assert name not in out and name.split()[0] not in out, (kid, name)
                for tell in ("of the 9", "of 9", "9 players", "players had", "4 players", "3 players", "4 of the", "3 of the", "percent"):
                    assert tell not in out, (kid, tell)


class TestAChildWhoHasNotTrained:
    def test_it_says_so_plainly_and_how_to_start(self, w):
        r = week(w)
        assert r.headline == "No training was recorded for Ryder this week."
        assert r.room[0] == "Ryder has not done a first session in 0FFDAYS yet."
        html = W.render_html(r, "https://app.0ffdays.com/app/parent.html")
        assert "Getting started" in html and 'href="https://app.0ffdays.com/app/parent.html"' in html
        assert "What went well" not in html

    def test_teammates_training_is_said_only_when_it_is_true(self, w):
        assert not any("trained in 0FFDAYS this week" in line for line in week(w).room)
        train(w["store"], w["kids"]["Avery Stone"], WEEK[0])
        assert any(line.startswith("Players on 2031 Red trained in 0FFDAYS this week.") for line in week(w).room)

    def test_a_step_back_is_named_for_one_who_trained_before(self, w):
        train(w["store"], w["ryder"], BEFORE[1])
        r = week(w)
        assert "has not done a first session" not in " ".join(r.room)
        assert r.room[0] == "The week before had 1 day of training, so this was a step back."


class TestWhatItSaysAboutTheWeek:
    def test_room_is_things_a_family_can_act_on(self, w):
        train(w["store"], w["ryder"], WEEK[1])
        train(w["store"], w["ryder"], BEFORE[1], drill="lax_wall_ball")
        train(w["store"], w["ryder"], BEFORE[2])
        r = week(w)
        assert "1 day of training this week, down from 2 the week before." in r.room
        assert any(line.startswith("All of it came on Tuesday.") for line in r.room)
        assert "No stick work was recorded this week. Everything was strength and fitness. The week before included some." in r.room

    def test_every_email_says_what_the_numbers_are_not(self, w):
        for kid in ("ryder", "solo"):
            r = week(w, kid)
            for out in (W.render_html(r), W.render_text(r)):
                assert "Team practice, games, other sports and anything done without the app are not in it." in out
                assert "which can miss some" in out and "started but not finished is not counted" in out

    def test_the_drills_are_listed_by_name(self, w):
        train(w["store"], w["ryder"], WEEK[0], drill="lax_quick_stick")
        out = W.render_text(week(w))
        assert "Quick Stick (Wristers): 1 session, " in out


class TestMoreRepsThanTheTimeBefore:
    def reps(self, w, day, n):
        w["conn"].execute("UPDATE sessions SET reps_total = ? WHERE athlete_id = ? AND substr(submitted_at, 1, 10) = ?",
                          (n, w["ryder"]["id"], day.isoformat()))
        w["conn"].commit()

    def test_a_day_with_more_is_said_under_what_went_well(self, w):
        for day in (BEFORE[3], WEEK[1], WEEK[3]):
            train(w["store"], w["ryder"], day)
        self.reps(w, WEEK[1], 26)
        self.reps(w, WEEK[3], 31)
        r = week(w)
        assert r.beat_days == 2
        assert "On 2 days Ryder did more reps of a drill than the time before." in r.went_well
        assert "more reps of a drill than the time before" in W.render_html(r) and "more reps of a drill" in W.render_text(r)

    def test_a_day_with_fewer_is_never_said(self, w):
        for day in (BEFORE[3], WEEK[1]):
            train(w["store"], w["ryder"], day)
        self.reps(w, WEEK[1], 12)
        r = week(w)
        assert r.beat_days == 0
        said = " ".join(r.went_well + r.room).lower()
        assert "time before" not in said and "fewer reps" not in said and "less" not in said


class TestSending:
    def send(self, w, **more):
        stats = W.send(w["conn"], MONDAY, **more)
        mailer.flush(w["conn"])
        # Other mail (a parent's copy of a coach's note) shares the queue. These tests are about the weekly one.
        w["weekly"] = [m for m in w["rec"].sent if "week in 0FFDAYS" in m["subject"]]
        return stats

    def test_a_parent_of_two_gets_two_emails_each_about_one_child(self, w):
        train(w["store"], w["ryder"], WEEK[0])
        stats = self.send(w)
        assert stats == {"composed": 3, "queued": 3, "not_queued": 0}
        mine = [m for m in w["weekly"] if m["to"] == "dana@example.com"]
        assert sorted(m["subject"] for m in mine) == ["Robin's week in 0FFDAYS: Nov 23 to Nov 29", "Ryder's week in 0FFDAYS: Nov 23 to Nov 29"]
        for m in mine:
            other = "Robin" if m["subject"].startswith("Ryder") else "Ryder"
            assert other not in m["html"] and other not in m["text"]
            assert "/api/email/unsubscribe?token=" in m["html"]

    def test_a_second_run_sends_nothing_more(self, w):
        self.send(w)
        assert self.send(w)["queued"] == 0 and len(w["weekly"]) == 3

    def test_nothing_goes_while_the_programs_email_is_held(self, w):
        w["conn"].execute("UPDATE organizations SET mail_hold = 1 WHERE id = ?", (w["org"],))
        w["conn"].commit()
        assert self.send(w) == {"composed": 3, "queued": 0, "not_queued": 3} and w["weekly"] == []
        assert w["conn"].execute("SELECT COUNT(*) FROM email_outbox WHERE dedupe_key LIKE 'parent_week:%'").fetchone()[0] == 0

    def test_a_dry_run_queues_nothing(self, w):
        assert self.send(w, dry_run=True)["queued"] == 0 and w["weekly"] == []

    def test_a_parent_who_switched_weekly_email_off_is_left_alone(self, w):
        mailer.set_preference(w["conn"], w["dana"]["guardian_id"], mailer.Kind.GUARDIAN_DIGEST, False)
        w["conn"].commit()
        self.send(w)
        assert [m["to"] for m in w["weekly"]] == ["lee@example.com"]


class TestWhoCanLookAtIt:
    def get(self, w, path, token):
        return w["client"].get(path, headers={"Authorization": f"Bearer {token}"})

    def test_a_parent_sees_their_own_childs_and_nobody_elses(self, w):
        r = self.get(w, f"/api/parent/athletes/{w['ryder']['id']}/week", w["dana"]["token"])
        assert r.status_code == 200 and r.json()["subject"].startswith("Ryder's week") and "<!doctype html>" in r.json()["html"]
        assert self.get(w, f"/api/parent/athletes/{w['ryder']['id']}/week", w["lone"]["token"]).status_code in (400, 403, 404)
        assert self.get(w, f"/api/parent/athletes/{w['ryder']['id']}/week", w["robin"]["token"]).status_code in (400, 401, 403, 404)

    def test_staff_see_what_the_parents_of_their_own_players_get(self, w):
        path = f"/api/coach/athletes/{w['ryder']['id']}/parent-week"
        assert self.get(w, path, w["director"]["token"]).status_code == 200
        assert self.get(w, path, w["other_coach"]["token"]).status_code == 404, "Ryder is not on that coach's team"
        assert self.get(w, path, w["dana"]["token"]).status_code in (401, 403)
