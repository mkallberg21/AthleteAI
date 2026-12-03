"""Challenges that run themselves: Rookie Week, the weekly challenge and the weekly team goal.

What these hold in place: nobody on staff has to do anything for the next one to appear, every award is given once,
nothing is counted in reps, nobody sees anybody else's progress, and no reward is promised that a coach did not type.
"""
from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
import offdays.config as config_module
from offdays import challenges as C
from offdays import guardians as G
from offdays import mailer, team_goals
from offdays import notifications as notify
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

# A fixed week well in the past, so a session's moment at the real "now" during submit never lands inside it.
BASE = date(2026, 3, 2)
assert BASE.weekday() == 0


def monday_of(key: str) -> date:
    """A Monday on which the rotation lands on this challenge."""
    for i in range(len(C.TEMPLATES)):
        monday = BASE + timedelta(days=7 * i)
        if C.template_for("lacrosse", monday).key == key:
            return monday
    raise AssertionError(key)


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def w(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, G, api_module, config_module):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    store = Store(connect(tmp_path / "ch.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Joel White", email="joel@example.com")
    team = store.create_team(org, "2031 Red")
    store.assign_staff_to_team(coach["id"], team["id"])
    kids = []
    for i in range(12):
        kid = store.create_user(org, "athlete", f"Kid{i} Stone", birth_year=2013, dominant_hand="right")
        store.join_team(team["join_code"], kid["id"])
        kids.append(kid)
    store.conn.execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (org,))
    store.conn.commit()
    yield {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "team": team["id"],
           "kids": kids, "rec": rec, "client": TestClient(api_module.app)}
    api_module._store = None


def train(w, kid, day, drill=""):
    """One real counted session, moved to `day` afterwards."""
    store = w["store"]
    rng = random.Random(hash((kid["id"], day.toordinal(), drill, random.random())))
    started = store.start_session(kid["id"], "gen_squat")
    t, reps = 0, []
    for _ in range(20):
        t += max(600, int(rng.gauss(1500, 220)))
        value = 74.0 + rng.uniform(-3, 3)
        reps.append({"t_ms": t, "hand": "none", "confidence": 0.9, "rom": value, "peak": value,
                     "cycle_ms": 1150 + rng.randint(-120, 120)})
    store.submit_session(kid["id"], started["session_id"], started["nonce"], duration_ms=t + 900, reps=reps, mean_confidence=0.9)
    stamp = day.isoformat() + "T18:00:00+00:00"
    store.conn.execute("UPDATE sessions SET submitted_at = ?, completed_at = ?, drill_key = COALESCE(NULLIF(?, ''), drill_key) "
                       "WHERE id = ?", (stamp, stamp, drill, started["session_id"]))
    assert store.conn.execute("SELECT status FROM sessions WHERE id = ?", (started["session_id"],)).fetchone()[0] == "counted"
    store.conn.commit()


def settle(w, kid, today):
    w["store"]._sync_badges(kid["id"])
    return C.settle(w["conn"], kid["id"], today)


def alerts(w, user, kind=None):
    return [dict(r) for r in w["conn"].execute(
        "SELECT kind, title, body, from_name FROM notifications WHERE user_id = ? AND is_copy = 0 ORDER BY id", (user["id"],))
        if kind is None or r["kind"] == kind]


def headers(person):
    return {"Authorization": f"Bearer {person['token']}"}


# ---------------------------------------------------------------------------

class TestRookieWeek:
    def test_an_athlete_who_has_not_started_is_asked_for_one_session(self, w):
        card = C.rookie(w["conn"], w["kids"][0]["id"], BASE)
        assert card["have"] == 0 and not card["done"] and [s["done"] for s in card["steps"]] == [False, False, False]
        assert card["note"] == "Do one session today and Rookie Week starts."

    def test_each_new_day_ticks_a_step_and_a_second_session_the_same_day_does_not(self, w):
        kid = w["kids"][0]
        train(w, kid, BASE)
        train(w, kid, BASE)
        card = C.rookie(w["conn"], kid["id"], BASE)
        assert card["have"] == 1 and [s["done"] for s in card["steps"]] == [True, False, False]
        assert card["note"] == "2 more days this week and the Rookie Week badge is yours."
        train(w, kid, BASE + timedelta(days=2))
        assert C.rookie(w["conn"], kid["id"], BASE + timedelta(days=2))["note"] == \
            "1 more day this week and the Rookie Week badge is yours."

    def test_three_days_inside_a_week_earn_the_badge_and_one_note_from_the_coach(self, w):
        kid = w["kids"][0]
        for d in (0, 2, 6):
            train(w, kid, BASE + timedelta(days=d))
        today = BASE + timedelta(days=6)
        assert C.ROOKIE_BADGE in settle(w, kid, today)
        assert w["conn"].execute("SELECT 1 FROM badges WHERE athlete_id = ? AND badge_key = 'rookie_week'", (kid["id"],)).fetchone()
        (note,) = alerts(w, kid, notify.Kind.RECOGNITION)[-1:]
        assert note["title"] == "Joel White noticed" and note["from_name"] == "Joel White", "signed by the team's own coach"
        assert "Kid0" in note["body"] and "Rookie Week" in note["body"]
        before = len(alerts(w, kid))
        assert C.ROOKIE_BADGE not in settle(w, kid, today) and len(alerts(w, kid)) == before, "told once"
        assert C.rookie(w["conn"], kid["id"], today)["done"]

    def test_three_days_spread_over_more_than_a_week_do_not(self, w):
        kid = w["kids"][0]
        for d in (0, 4, 8):
            train(w, kid, BASE + timedelta(days=d))
        assert C.best_week_days(w["conn"], kid["id"]) == 2
        assert C.ROOKIE_BADGE not in settle(w, kid, BASE + timedelta(days=8))
        card = C.rookie(w["conn"], kid["id"], BASE + timedelta(days=8))
        assert card["have"] == 2 and not card["done"], "the week is any seven days, so the last two still stand"

    def test_the_card_makes_room_a_week_after_it_is_done(self, w):
        kid = w["kids"][0]
        for d in (0, 1, 2):
            train(w, kid, BASE + timedelta(days=d))
        settle(w, kid, BASE + timedelta(days=2))
        earned = date.fromisoformat(w["conn"].execute(
            "SELECT awarded_at FROM badges WHERE athlete_id = ? AND badge_key = 'rookie_week'", (kid["id"],)).fetchone()[0][:10])
        assert C.rookie(w["conn"], kid["id"], earned + timedelta(days=C.ROOKIE_SHOW_DAYS - 2)) is not None
        assert C.rookie(w["conn"], kid["id"], earned + timedelta(days=C.ROOKIE_SHOW_DAYS + 1)) is None

    def test_it_is_earned_the_moment_the_third_day_is_recorded(self, w):
        """The real path: nothing but sessions, on the real calendar."""
        kid = w["kids"][0]
        now = date.today()
        train(w, kid, now - timedelta(days=2))
        train(w, kid, now - timedelta(days=1))
        assert not [a for a in alerts(w, kid, notify.Kind.RECOGNITION) if "Rookie Week" in a["body"]]
        train(w, kid, now)
        assert [a for a in alerts(w, kid, notify.Kind.RECOGNITION) if "Rookie Week" in a["body"]]
        assert "Badge unlocked: Rookie Week" in [a["title"] for a in alerts(w, kid)]

    def test_the_parent_is_emailed_what_the_coach_said(self, w):
        kid = w["kids"][0]
        invite = G.create_invite(w["conn"], kid["id"], w["director"]["id"], "dana@example.com")
        parent = G.redeem_invite(w["conn"], invite["code"], "Dana Stone", email="dana@example.com")
        G.set_consent(w["conn"], kid["id"], parent["guardian_id"], G.Scope.PARTICIPATION, True)
        for d in (0, 1, 2):
            train(w, kid, BASE + timedelta(days=d))
        settle(w, kid, BASE + timedelta(days=2))
        mailer.flush(w["conn"])
        said = alerts(w, kid, notify.Kind.RECOGNITION)[-1]["body"]
        assert [m for m in w["rec"].sent if m["to"] == "dana@example.com" and said in m["text"]]


class TestTheWeeklyChallenge:
    def test_it_changes_every_monday_and_comes_round_again_without_anybody_setting_it(self):
        keys = [C.template_for("lacrosse", BASE + timedelta(days=7 * i)).key for i in range(2 * len(C.TEMPLATES))]
        assert keys[:len(C.TEMPLATES)] == keys[len(C.TEMPLATES):] and len(set(keys)) == len(C.TEMPLATES)
        assert all(a != b for a, b in zip(keys, keys[1:])), "never the same one two weeks running"
        for day in range(7):
            assert C.template_for("lacrosse", C.week_start(BASE + timedelta(days=day))).key == keys[0]

    def test_a_sport_with_no_stick_is_never_asked_for_stick_work(self):
        keys = {C.template_for("soccer", BASE + timedelta(days=7 * i)).key for i in range(12)}
        assert "sport_4" not in keys and len(keys) == len(C.TEMPLATES) - 1

    def test_nothing_is_counted_in_reps(self):
        assert {t.measure for t in C.TEMPLATES} <= {"days", "sessions", "drills", "sport"}
        for t in C.TEMPLATES:
            assert "rep" not in (t.ask + t.title + t.unit).lower()

    @pytest.mark.parametrize("key, plan, short", [
        ("days_3", [(0, ""), (1, ""), (3, "")], [(0, ""), (0, ""), (1, "")]),
        ("days_4", [(0, ""), (1, ""), (3, ""), (5, "")], [(0, ""), (1, ""), (3, ""), (3, "")]),
        ("sessions_5", [(0, "")] * 3 + [(1, "")] * 2, [(0, "")] * 4),
        ("drills_3", [(0, "gen_squat"), (0, "gen_push_up"), (1, "gen_calf_raise")], [(0, "gen_squat"), (1, "gen_squat"), (2, "gen_push_up")]),
        ("sport_4", [(0, "lax_wall_ball_strong")] * 2 + [(1, "lax_wall_ball_weak")] * 2,
         [(0, "lax_wall_ball_strong")] * 3 + [(1, "gen_squat")] * 3),
    ])
    def test_each_one_is_earned_by_doing_exactly_what_it_asks(self, w, key, plan, short):
        monday = monday_of(key)
        done, nearly = w["kids"][0], w["kids"][1]
        for d, drill in plan:
            train(w, done, monday + timedelta(days=d), drill)
        for d, drill in short:
            train(w, nearly, monday + timedelta(days=d), drill)
        sunday = monday + timedelta(days=6)
        mine = C.weekly(w["conn"], done["id"], sunday)
        assert mine["key"] == key and mine["done"] and mine["have"] == mine["need"]
        theirs = C.weekly(w["conn"], nearly["id"], sunday)
        assert not theirs["done"] and theirs["have"] == theirs["need"] - 1, theirs
        assert theirs["note"].startswith("1 more ") and theirs["note"].endswith("today and it is yours.")
        assert key in settle(w, done, sunday) and key not in settle(w, nearly, sunday)

    def test_it_is_awarded_once_and_counted(self, w):
        kid = w["kids"][0]
        first, second = monday_of("days_3"), monday_of("days_4")
        for d in (0, 1, 2):
            train(w, kid, first + timedelta(days=d))
        assert "days_3" in settle(w, kid, first + timedelta(days=2))
        won = alerts(w, kid, C.KIND)
        assert [a["title"] for a in won] == ["Challenge complete: Three Day Week"]
        assert won[0]["body"] == "Train on 3 different days by Sunday: done. That is 1 weekly challenge earned."
        settle(w, kid, first + timedelta(days=4))
        assert len(alerts(w, kid, C.KIND)) == 1, "told once"
        for d in (0, 1, 2, 3):
            train(w, kid, second + timedelta(days=d))
        settle(w, kid, second + timedelta(days=3))
        assert C.wins(w["conn"], kid["id"]) == 2
        assert alerts(w, kid, C.KIND)[-1]["body"].endswith("That is 2 weekly challenges earned.")

    def test_last_weeks_work_does_not_carry_over(self, w):
        kid = w["kids"][0]
        monday = monday_of("days_3")
        for d in (-3, -2, -1):
            train(w, kid, monday + timedelta(days=d))
        assert C.weekly(w["conn"], kid["id"], monday)["have"] == 0

    def test_a_parent_is_not_emailed_about_a_weekly_challenge(self, w):
        kid = w["kids"][0]
        invite = G.create_invite(w["conn"], kid["id"], w["director"]["id"], "dana@example.com")
        parent = G.redeem_invite(w["conn"], invite["code"], "Dana Stone", email="dana@example.com")
        G.set_consent(w["conn"], kid["id"], parent["guardian_id"], G.Scope.PARTICIPATION, True)
        monday = monday_of("sessions_5")
        for _ in range(5):
            train(w, kid, monday)
        C.settle(w["conn"], kid["id"], monday)
        mailer.flush(w["conn"])
        assert alerts(w, kid, C.KIND) and not [m for m in w["rec"].sent if "Challenge complete" in m["text"]]


class TestTheWeeklyTeamGoal:
    def test_every_team_gets_one_each_week_without_anybody_setting_it(self, w):
        monday = BASE
        first = C.ensure_team_goal(w["conn"], w["team"], monday)
        assert C.ensure_team_goal(w["conn"], w["team"], monday + timedelta(days=4)) == first, "one a week"
        goal = team_goals.get(w["conn"], first, monday)
        assert goal.auto and goal.title == "This week's team goal" and goal.per_athlete_days == C.TEAM_BAR_DAYS
        assert (goal.starts_on, goal.ends_on) == (monday.isoformat(), (monday + timedelta(days=6)).isoformat())
        assert C.ensure_team_goal(w["conn"], w["team"], monday + timedelta(days=7)) != first, "and a new one next Monday"

    def test_the_target_is_one_stretch_past_last_week_never_the_whole_roster(self, w):
        assert C.auto_target(w["conn"], w["team"], BASE) == 3, "nobody trained last week: a small first step for 12 players"
        for kid in w["kids"][:5]:
            train(w, kid, BASE)
            train(w, kid, BASE + timedelta(days=1))
        train(w, w["kids"][5], BASE)                                     # one day only: did not clear the bar
        assert C.auto_target(w["conn"], w["team"], BASE + timedelta(days=7)) == 7
        for kid in w["kids"][5:]:
            train(w, kid, BASE + timedelta(days=2))
            train(w, kid, BASE + timedelta(days=3))
        assert C.auto_target(w["conn"], w["team"], BASE + timedelta(days=7)) == 12, "capped at the roster"

    def test_a_team_of_one_or_two_gets_none(self, w):
        small = w["store"].create_team(w["org"], "Twins")
        for kid in w["kids"][:2]:
            w["store"].join_team(small["join_code"], kid["id"])
        assert C.ensure_team_goal(w["conn"], small["id"], BASE) is None

    def test_a_goal_the_coach_closed_is_not_made_again_that_week(self, w):
        first = C.ensure_team_goal(w["conn"], w["team"], BASE)
        team_goals.close(w["conn"], first)
        assert C.ensure_team_goal(w["conn"], w["team"], BASE + timedelta(days=2)) == first
        assert team_goals.for_team(w["conn"], w["team"], BASE + timedelta(days=2)) == []

    def test_no_reward_is_ever_invented(self, w):
        goal = team_goals.get(w["conn"], C.ensure_team_goal(w["conn"], w["team"], BASE), BASE)
        assert goal.reward == ""
        C.announce(w["conn"], w["team"], BASE)
        assert "eward" not in alerts(w, w["kids"][0], C.KIND)[0]["body"]

    def test_the_coachs_reward_rides_on_this_week_and_every_week_after(self, w, monkeypatch):
        monkeypatch.setattr(C.clock, "today", lambda: BASE)
        C.ensure_team_goal(w["conn"], w["team"], BASE)
        assert C.set_reward(w["conn"], w["team"], "  The team picks   the practice playlist ") == "The team picks the practice playlist"
        (this_week,) = team_goals.for_team(w["conn"], w["team"], BASE)
        assert this_week.reward == "The team picks the practice playlist"
        nxt = team_goals.get(w["conn"], C.ensure_team_goal(w["conn"], w["team"], BASE + timedelta(days=7)), BASE + timedelta(days=7))
        assert nxt.reward == "The team picks the practice playlist"
        C.set_reward(w["conn"], w["team"], "")
        assert team_goals.for_team(w["conn"], w["team"], BASE)[0].reward == ""

    def test_reaching_it_tells_the_team_and_the_staff_once_with_the_reward(self, w, monkeypatch):
        monkeypatch.setattr(C.clock, "today", lambda: BASE)
        C.ensure_team_goal(w["conn"], w["team"], BASE)
        C.set_reward(w["conn"], w["team"], "No sprints on Thursday")
        today = BASE + timedelta(days=1)
        for kid in w["kids"][:2]:
            train(w, kid, BASE)
            train(w, kid, today)
        assert not C.settle_team(w["conn"], w["team"], today), "two of the three it asks for"
        train(w, w["kids"][2], BASE)
        train(w, w["kids"][2], today)
        assert C.settle_team(w["conn"], w["team"], today)
        quiet = alerts(w, w["kids"][9], C.KIND)[-1]
        assert quiet["title"] == "Team goal reached"
        assert quiet["body"] == "2031 Red got there. 3 players trained on 2 days this week. The reward from your coach: No sprints on Thursday."
        for person in (w["coach"], w["director"]):
            (told,) = alerts(w, person, C.KIND)
            assert told["title"] == "2031 Red reached this week's team goal"
            assert told["body"] == "3 players trained on 2 days this week. You promised: No sprints on Thursday."
        assert not C.settle_team(w["conn"], w["team"], today) and len(alerts(w, w["coach"], C.KIND)) == 1, "once"

    def test_nobody_is_named_in_anything_the_team_is_told(self, w):
        today = BASE + timedelta(days=1)
        C.announce(w["conn"], w["team"], BASE)
        for kid in w["kids"][:3]:
            train(w, kid, BASE)
            train(w, kid, today)
        C.settle_team(w["conn"], w["team"], today)
        for a in alerts(w, w["kids"][9], C.KIND) + alerts(w, w["coach"], C.KIND):
            assert "Kid" not in a["title"] + a["body"], a


class TestItRunsItself:
    def test_the_hourly_pass_sets_the_week_up_and_a_second_pass_does_nothing(self, w):
        first = C.sweep(w["conn"], BASE)
        assert first["announced"] == 12
        told = alerts(w, w["kids"][0], C.KIND)
        assert [a["title"] for a in told] == [f"This week's challenge: {C.template_for('lacrosse', BASE).title}"]
        assert told[0]["body"].endswith("Team goal: 3 players train on 2 days.")
        assert C.sweep(w["conn"], BASE + timedelta(days=3))["announced"] == 0
        assert len(alerts(w, w["kids"][0], C.KIND)) == 1
        assert C.sweep(w["conn"], BASE + timedelta(days=7))["announced"] == 12, "and next Monday brings the next one"
        assert alerts(w, w["kids"][0], C.KIND)[-1]["title"] != told[0]["title"]

    def test_the_hourly_pass_hands_over_anything_earned_that_was_missed(self, w):
        monday = monday_of("sessions_5")
        kid = w["kids"][0]
        for _ in range(5):
            train(w, kid, monday)
        w["conn"].execute("DELETE FROM challenge_wins")
        w["conn"].execute("DELETE FROM notifications")
        w["conn"].commit()
        assert C.sweep(w["conn"], monday)["earned"] == 1
        assert "Challenge complete: Five Alive" in [a["title"] for a in alerts(w, kid, C.KIND)]
        assert C.sweep(w["conn"], monday)["earned"] == 0

    def test_one_teams_fault_does_not_cost_the_others_their_week(self, w, monkeypatch):
        other = w["store"].create_team(w["org"], "2031 Blue")
        for kid in w["kids"][:4]:
            w["store"].join_team(other["join_code"], kid["id"])
        real = C.announce

        def flaky(conn, team_id, today=None):
            if team_id == w["team"]:
                raise RuntimeError("boom")
            return real(conn, team_id, today)

        monkeypatch.setattr(C, "announce", flaky)
        assert C.sweep(w["conn"], BASE)["announced"] == 4

    def test_a_fault_in_here_never_costs_an_athlete_the_session(self, w, monkeypatch):
        monkeypatch.setattr(C, "settle", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        train(w, w["kids"][0], BASE)
        assert w["conn"].execute("SELECT COUNT(*) FROM sessions WHERE status = 'counted'").fetchone()[0] == 1

    def test_erasing_an_athlete_erases_what_they_earned(self, w):
        kid = w["kids"][0]
        monday = monday_of("sessions_5")
        for _ in range(5):
            train(w, kid, monday)
        C.settle(w["conn"], kid["id"], monday)
        assert w["conn"].execute("SELECT COUNT(*) FROM challenge_wins").fetchone()[0] == 1
        G.erase_athlete(w["conn"], kid["id"], "all", requested_by="test")
        assert w["conn"].execute("SELECT COUNT(*) FROM challenge_wins").fetchone()[0] == 0


class TestOverTheWire:
    def test_an_athlete_sees_their_own_challenges_and_nobody_elses(self, w):
        kid, other = w["kids"][0], w["kids"][1]
        now = date.today()
        train(w, other, now)
        mine = w["client"].get("/api/me/challenges", headers=headers(kid)).json()
        assert mine["rookie"]["have"] == 0 and mine["weekly"]["have"] == 0
        assert set(mine) == {"rookie", "weekly"}
        assert "Kid1" not in str(mine) and "earned" not in {k for k in mine["weekly"] if k != "earned_so_far"}
        theirs = w["client"].get("/api/me/challenges", headers=headers(other)).json()
        assert theirs["rookie"]["have"] == 1

    def test_the_team_goal_is_there_the_first_time_an_athlete_looks(self, w):
        goals = w["client"].get("/api/me/goals", headers=headers(w["kids"][0])).json()["goals"]
        assert [(g["title"], g["auto"], g["target_athletes"], g["reward"]) for g in goals] == [("This week's team goal", True, 3, "")]
        assert goals[0]["my_note"] == "2 more days and you are in."

    def test_a_coach_sees_the_week_and_saves_a_reward_the_athletes_then_see(self, w):
        seen = w["client"].get(f"/api/coach/challenges?team_id={w['team']}", headers=headers(w["coach"])).json()
        assert seen["players"] == 12 and seen["weekly"]["earned"] == 0 and seen["rookie"]["earned"] == 0 and seen["reward"] == ""
        assert seen["weekly"]["title"] == C.template_for("lacrosse", C.week_start(C.clock.today())).title
        r = w["client"].put(f"/api/coach/teams/{w['team']}/goal-reward", headers=headers(w["coach"]), json={"reward": "Popsicles after practice"})
        assert r.status_code == 200 and r.json() == {"reward": "Popsicles after practice"}
        goals = w["client"].get("/api/me/goals", headers=headers(w["kids"][0])).json()["goals"]
        assert goals[0]["reward"] == "Popsicles after practice"
        listed = w["client"].get(f"/api/coach/goals?team_id={w['team']}", headers=headers(w["coach"])).json()["goals"]
        assert [(g["auto"], g["reward"]) for g in listed] == [(True, "Popsicles after practice")]

    def test_a_reward_is_not_for_athletes_other_teams_or_other_programs_to_set(self, w):
        store = w["store"]
        path = f"/api/coach/teams/{w['team']}/goal-reward"
        assert w["client"].put(path, headers=headers(w["kids"][0]), json={"reward": "x"}).status_code in (401, 403)
        blue = store.create_team(w["org"], "2031 Blue")
        elsewhere = store.create_user(w["org"], "coach", "Other Coach")
        store.assign_staff_to_team(elsewhere["id"], blue["id"])
        assert w["client"].put(path, headers=headers(elsewhere), json={"reward": "x"}).status_code == 403
        assert w["client"].get(f"/api/coach/challenges?team_id={w['team']}", headers=headers(elsewhere)).status_code == 403
        org2 = store.create_org("Rivals")
        rival = store.create_user(org2, "director", "Rival Director")
        assert w["client"].put(path, headers=headers(rival), json={"reward": "x"}).status_code == 404
        assert w["client"].get(f"/api/coach/challenges?team_id={w['team']}", headers=headers(rival)).status_code == 404
        assert w["client"].put(path, headers=headers(w["director"]), json={"reward": "y" * 121}).status_code == 422
        assert w["conn"].execute("SELECT goal_reward FROM teams WHERE id = ?", (w["team"],)).fetchone()[0] == ""
