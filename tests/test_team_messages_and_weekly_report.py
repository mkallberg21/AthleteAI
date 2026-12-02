"""A director or coach messages the athletes on their teams and the parents get the same words; the weekly report
reaches the director and each coach; and a signed-in request no longer leaves the database locked."""
from __future__ import annotations

import random
import sqlite3
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import clock, guardians, invites, mailer, throttle
from offdays import digest as D
from offdays import notifications as N
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

STATIC = Path(__file__).resolve().parent.parent / "offdays" / "web" / "static"
UTC = timezone.utc
THIS_MONDAY = date.today() - timedelta(days=date.today().weekday())
LAST_WEEK = THIS_MONDAY - timedelta(days=7)


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text, "headers": headers})
        return mailer.SendResult(ok=True)


@pytest.fixture
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: r)
    return r


@pytest.fixture
def w(tmp_path, monkeypatch, rec):
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    for mod in (mailer, invites, guardians, N):
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    path = tmp_path / "wk.db"
    store = Store(connect(path))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Joel White", email="joel@example.com")
    mike = store.create_user(org, "coach", "Coach Mike", email="mike@example.com")
    red = store.create_team(org, "2031 Red", "2026")
    blue = store.create_team(org, "2031 Blue", "2026")
    store.assign_staff_to_team(coach["id"], red["id"])
    store.assign_staff_to_team(mike["id"], blue["id"])
    kids = {}
    for name, key, teams in (("Ryder Cole", "ryder", (red,)), ("Sam Lee", "sam", (red,)), ("Far Away", "far", (blue,)),
                             ("On Both", "both", (red, blue))):
        kids[key] = store.create_user(org, "athlete", name, birth_year=2012, dominant_hand="right")
        for t in teams:
            store.join_team(t["join_code"], kids[key]["id"])
    parents = {}
    for name, email, kid in (("Dana Cole", "dana@example.com", "ryder"), ("Pat Cole", "pat@example.com", "ryder"),
                             ("Lee Away", "lee@example.com", "far")):
        inv = guardians.create_invite(store.conn, kids[kid]["id"], created_by=director["id"])
        parents[email] = guardians.redeem_invite(store.conn, inv["code"], name, email=email)
        guardians.set_consent(store.conn, kids[kid]["id"], parents[email]["guardian_id"], guardians.Scope.PARTICIPATION, True)
    other = store.create_org("Other Club", sport="lacrosse")
    other_dir = store.create_user(other, "director", "Other Dir", email="other@example.com")
    other_team = store.create_team(other, "Elsewhere", "2026")
    store.conn.commit()
    out = {"store": store, "conn": store.conn, "path": path, "org": org, "director": director, "coach": coach,
           "mike": mike, "red": red["id"], "blue": blue["id"], "other_dir": other_dir, "other_team": other_team["id"],
           "parents": parents, "client": TestClient(api_module.app), **kids}
    yield out
    api_module._store = None


def h(w, who):
    return {"Authorization": f"Bearer {w[who]['token']}"}


def release(w):
    w["conn"].execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (w["org"],))
    w["conn"].commit()


def got(w, who):
    feed = w["client"].get("/api/notifications", headers=h(w, who)).json()["notifications"]
    return [n for n in feed if n["kind"] == "coach_message"]


def send(w, who="director", **body):
    return w["client"].post("/api/coach/broadcast", headers=h(w, who),
                            json={"title": "Practice moved", "body": "Tuesday at 6, bring water.", **body})


def parent_copies(w, email):
    gid = w["parents"][email]["guardian_id"]
    return w["conn"].execute("SELECT title, body, from_name FROM notifications WHERE user_id = ? AND is_copy = 1 "
                             "AND kind = 'coach_message'", (gid,)).fetchall()


def train(store, athlete_id, on: date, seed=1, reps=40):
    slot = store.start_session(athlete_id, "lax_wall_ball")
    rng = random.Random(seed)
    t, events = 0, []
    for _ in range(reps):
        rom = 0.47 * (1 + rng.gauss(0, 0.08))
        t += max(150, int(rng.gauss(880, 180)))
        events.append({"t_ms": t, "hand": "left" if rng.random() < 0.5 else "right", "confidence": 0.9,
                       "rom": round(max(0.01, rom), 3), "peak": round(rom * 0.7, 3),
                       "cycle_ms": max(120, int(rng.gauss(880, 150)))})
    when = datetime(on.year, on.month, on.day, 12, tzinfo=UTC)
    return store.submit_session(athlete_id, slot["session_id"], slot["nonce"], duration_ms=t + 700, reps=events,
                                mean_confidence=0.9, completed_at=when.isoformat())


# ----------------------------------------------------------------------------------------------- messages
class TestADirectorMessagesTheTeams:
    def test_one_team_reaches_that_team_and_names_the_sender(self, w):
        r = send(w, team_id=w["red"])
        assert r.status_code == 200, r.text
        assert r.json()["sent"] == 3 and r.json()["teams"] == 1
        for kid in ("ryder", "sam", "both"):
            (n,) = got(w, kid)
            assert n["title"] == "Practice moved" and n["body"] == "Tuesday at 6, bring water."
        assert got(w, "far") == []
        assert w["conn"].execute("SELECT DISTINCT from_name FROM notifications WHERE kind = 'coach_message'").fetchall()[0][0] \
            == "Matt Kallberg"

    def test_every_team_at_once_and_an_athlete_on_two_teams_gets_it_once(self, w):
        r = send(w, all_teams=True).json()
        assert r["sent"] == 4 and r["teams"] == 2
        assert all(len(got(w, kid)) == 1 for kid in ("ryder", "sam", "far", "both"))

    def test_several_named_teams(self, w):
        r = send(w, team_ids=[w["red"], w["blue"]]).json()
        assert r["sent"] == 4 and r["teams"] == 2 and len(got(w, "both")) == 1

    def test_two_messages_in_the_same_second_both_arrive(self, w):
        send(w, team_id=w["red"])
        w["client"].post("/api/coach/broadcast", headers=h(w, "director"),
                         json={"team_id": w["red"], "title": "And bring both sticks"})
        assert sorted(n["title"] for n in got(w, "ryder")) == ["And bring both sticks", "Practice moved"]

    def test_nobody_chosen_is_refused(self, w):
        assert w["client"].post("/api/coach/broadcast", headers=h(w, "director"), json={"title": "Hello"}).status_code == 400
        assert got(w, "ryder") == []

    def test_another_programs_team_is_refused_and_nothing_is_sent(self, w):
        assert send(w, team_ids=[w["red"], w["other_team"]]).status_code == 403
        assert got(w, "ryder") == [], "a refused message reaches nobody, not the teams listed before the bad one"
        assert send(w, "other_dir", team_id=w["red"]).status_code == 403
        assert send(w, team_id=999999).status_code == 404

    def test_an_athlete_or_parent_cannot_send(self, w):
        assert send(w, "ryder", team_id=w["red"]).status_code in (401, 403)
        assert got(w, "sam") == []


class TestACoachReachesOnlyTheirOwnTeams:
    def test_every_team_means_the_coachs_teams(self, w):
        r = send(w, "coach", all_teams=True).json()
        assert r["teams"] == 1 and r["sent"] == 3 and got(w, "far") == []

    def test_a_team_the_coach_does_not_run_is_refused(self, w):
        assert send(w, "coach", team_id=w["blue"]).status_code == 403
        assert send(w, "coach", team_ids=[w["red"], w["blue"]]).status_code == 403
        assert got(w, "ryder") == [] and got(w, "far") == []


class TestTheParentsGetTheSameWords:
    def test_every_parent_gets_a_copy_in_the_app_even_while_email_is_held(self, w, rec):
        r = send(w, all_teams=True).json()
        assert r["parents_copied"] == 3 and r["parent_emails"] == 0 and r["email_held"] is True
        for email in ("dana@example.com", "pat@example.com", "lee@example.com"):
            (c,) = parent_copies(w, email)
            assert (c["title"], c["body"], c["from_name"]) == ("Practice moved", "Tuesday at 6, bring water.", "Matt Kallberg")
        assert rec.sent == [], "held: nothing is emailed"
        assert w["conn"].execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0] == 0, "and nothing waits to go later"

    def test_once_the_program_is_sending_each_parent_is_emailed_word_for_word(self, w, rec):
        release(w)
        r = send(w, all_teams=True).json()
        assert r["parents_copied"] == 3 and r["parent_emails"] == 3 and r["email_held"] is False
        assert sorted(m["to"] for m in rec.sent) == ["dana@example.com", "lee@example.com", "pat@example.com"]
        for m in rec.sent:
            assert "Practice moved" in m["text"] and "Tuesday at 6, bring water." in m["text"]
            assert "Matt Kallberg" in m["subject"], "the parent is told who sent it"
            assert "https://app.0ffdays.com/app/parent.html" in m["html"]

    def test_only_the_parents_of_the_team_that_was_messaged(self, w, rec):
        release(w)
        r = send(w, "coach", team_id=w["red"]).json()
        assert r["parents_copied"] == 2 and sorted(m["to"] for m in rec.sent) == ["dana@example.com", "pat@example.com"]
        assert parent_copies(w, "lee@example.com") == []

    def test_a_parent_cannot_reply_in_the_app(self, w):
        send(w, team_id=w["red"])
        routes = {r.path for r in api_module.app.routes}
        assert not any("reply" in p for p in routes if "message" in p)


class TestTheSendersScreen:
    def test_the_card_says_parents_are_copied_and_offers_every_team(self):
        page = (STATIC / "coach.html").read_text(encoding="utf-8")
        assert "Message your athletes" in page and "Each parent gets the same words" in page
        assert 'value="all">Every team' in page and "all_teams: true" in page
        assert "Email to parents is on hold for your program, so nothing was emailed." in page
        start = page.index("setTeams('b-team'")
        line = page[start:page.index("\n", start)]
        assert line.index("options") < line.index("Every team"), "every team is the last choice, never the default"


# ----------------------------------------------------------------------------------------------- weekly report
class TestTheWeeklyReport:
    def week(self, w):
        # The week before. The store dates a session "now" when the phone's clock is too far off, so it is moved by hand.
        train(w["store"], w["ryder"]["id"], LAST_WEEK - timedelta(days=7), seed=7)
        old = datetime.combine(LAST_WEEK - timedelta(days=7), datetime.min.time(), UTC).replace(hour=12).isoformat()
        w["conn"].execute("UPDATE sessions SET completed_at = ?, submitted_at = ? WHERE id = (SELECT MAX(id) FROM sessions)", (old, old))
        w["conn"].commit()
        for n, (kid, days) in enumerate((("ryder", 3), ("sam", 1), ("far", 2))):
            for d in range(days):
                train(w["store"], w[kid]["id"], LAST_WEEK + timedelta(days=d), seed=100 + n * 10 + d)

    def test_the_director_and_each_coach_get_it_for_what_they_run(self, w, rec):
        release(w)
        self.week(w)
        stats = N.send_coach_digests(w["conn"], today=THIS_MONDAY)
        assert stats["queued"] >= 3
        rows = {r["to_email"]: r for r in w["conn"].execute("SELECT to_email, subject, html_body, text_body FROM email_outbox")}
        assert set(rows) >= {"matt@example.com", "joel@example.com", "mike@example.com"}
        assert "2031 Red" in rows["joel@example.com"]["subject"] and "2031 Blue" in rows["mike@example.com"]["subject"]
        assert "Nashville Dogs" in rows["matt@example.com"]["subject"]
        assert "2031 Blue" not in rows["joel@example.com"]["html_body"], "a coach is not sent another coach's team"
        assert "other@example.com" not in rows, "the other program has not released its email"
        assert not any("Other Club" in r["html_body"] for r in rows.values())

    def test_the_directors_covers_the_program_team_by_team(self, w):
        self.week(w)
        report = D.compute(w["conn"], w["org"], today=THIS_MONDAY)
        by = {t["team_name"]: t for t in report.teams}
        assert by["2031 Red"]["roster"] == 3 and by["2031 Red"]["trained"] == 2 and by["2031 Red"]["trained_before"] == 1
        assert by["2031 Blue"]["roster"] == 2 and by["2031 Blue"]["trained"] == 1 and by["2031 Blue"]["not_trained"] == 1
        html, text = D.render_html(report), D.render_text(report)
        assert "Team by team" in html and "2 of 3</b> trained" in html and "1 more than the week before" in html
        assert "TEAM BY TEAM" in text and "2031 Blue: 1 of 2 trained" in text

    def test_a_coachs_own_report_has_no_list_of_other_teams(self, w):
        self.week(w)
        report = D.compute(w["conn"], w["org"], team_id=w["red"], today=THIS_MONDAY)
        assert report.teams == [] and "Team by team" not in D.render_html(report)

    def test_a_program_with_one_team_has_no_team_table(self, w):
        w["conn"].execute("DELETE FROM team_members WHERE team_id = ?", (w["blue"],))
        w["conn"].commit()
        assert D.compute(w["conn"], w["org"], today=THIS_MONDAY).teams == []

    def test_it_says_how_far_sign_up_has_got_and_stops_once_everyone_is_in(self, w):
        w["conn"].execute("UPDATE users SET last_seen_at = ? WHERE id = ?", ("2026-11-01T12:00:00+00:00", w["ryder"]["id"]))
        w["conn"].commit()
        report = D.compute(w["conn"], w["org"], today=THIS_MONDAY)
        assert report.families == {"athletes": 4, "parent_signed_up": 2, "athlete_signed_in": 1}
        line = D.families_line(report.families)
        assert line.startswith("1 of 4 athletes have signed in so far, and 2 of 4 have a parent signed up.")
        assert "Getting everyone in" in D.render_html(report) and "GETTING EVERYONE IN" in D.render_text(report)
        assert D.families_line({"athletes": 4, "parent_signed_up": 4, "athlete_signed_in": 4}) == ""
        assert D.families_line({}) == ""

    def test_no_athlete_is_named_and_the_copy_follows_the_house_rules(self, w):
        self.week(w)
        for team in (None, w["red"]):
            report = D.compute(w["conn"], w["org"], team_id=team, today=THIS_MONDAY)
            html, text = D.render_html(report, "https://app.0ffdays.com/app/coach.html"), D.render_text(report)
            for name in ("Ryder", "Cole", "Sam Lee", "Far Away", "On Both"):
                assert name not in html and name not in text
            for bad in ("&mdash;", "&ndash;", "\u2014", "\u2013", " -- ", "analysed"):
                assert bad not in html and bad not in text, bad
            assert " - " not in text
            assert 'href="https://app.0ffdays.com/app/coach.html"' in html, "the dashboard link is a real link"
        assert D.ACCENT == "#008BFD"

    def test_every_report_says_which_team_it_is_about(self, w):
        """A director with one team got "Nashville Dogs" and had to guess that it meant 2031 Red."""
        team = D.compute(w["conn"], w["org"], team_id=w["red"], today=THIS_MONDAY)
        assert D.scope_label(team) == "2031 Red (Nashville Dogs)" and D.subject_line(team).startswith("2031 Red (Nashville Dogs): ")
        assert D.covers_line(team) == "This report is for the 2031 Red team only: 3 players."
        whole = D.compute(w["conn"], w["org"], today=THIS_MONDAY)
        assert whole.covers == ["2031 Blue", "2031 Red"] and D.scope_label(whole) == "Nashville Dogs"
        assert D.covers_line(whole) == "This report covers all 2 teams (2031 Blue and 2031 Red): 4 players."
        for report in (team, whole):
            line = D.covers_line(report)
            assert line in D.render_html(report) and line in D.render_text(report)
            assert report.to_dict()["covers_line"] == line

    def test_a_one_team_programs_report_names_the_team(self, w):
        w["conn"].execute("DELETE FROM team_members WHERE team_id = ?", (w["blue"],))
        w["conn"].execute("UPDATE users SET active = 0 WHERE id = ?", (w["far"]["id"],))
        w["conn"].commit()
        only = D.compute(w["conn"], w["org"], today=THIS_MONDAY)
        assert D.scope_label(only) == "Nashville Dogs, 2031 Red"
        assert D.subject_line(only).startswith("Nashville Dogs, 2031 Red: ")
        assert D.covers_line(only) == "This report is for the 2031 Red team, the only team in the program: 3 players."
        assert "2031 Red" in D.render_html(only) and "2031 Red" in D.render_text(only)

    def test_a_teams_record_is_called_the_teams(self, w):
        self.week(w)
        team = D.compute(w["conn"], w["org"], team_id=w["red"], today=THIS_MONDAY)
        whole = D.compute(w["conn"], w["org"], today=THIS_MONDAY)
        assert team.headline.startswith("Team record: ") and whole.headline.startswith("Program record: ")

    def test_one_player_is_one_player(self, w):
        w["conn"].execute("DELETE FROM team_members WHERE team_id = ? AND user_id <> ?", (w["blue"], w["far"]["id"]))
        w["conn"].commit()
        assert D.covers_line(D.compute(w["conn"], w["org"], team_id=w["blue"], today=THIS_MONDAY)).endswith(": 1 player.")

    def test_words_for_the_change(self):
        assert D.team_change({"trained": 3, "trained_before": 3}) == "same as the week before"
        assert D.team_change({"trained": 4, "trained_before": 3}) == "1 more than the week before"
        assert D.team_change({"trained": 1, "trained_before": 3}) == "2 fewer than the week before"


class TestWhoMayReadWhichReport:
    def test_another_programs_team_is_not_found(self, w):
        for who in ("director", "coach"):
            assert w["client"].get(f"/api/coach/digest?team_id={w['other_team']}", headers=h(w, who)).status_code == 404
            assert w["client"].get(f"/api/coach/digest/preview?team_id={w['other_team']}", headers=h(w, who)).status_code == 404
            assert w["client"].post("/api/coach/digest/send", json={"team_id": w["other_team"]}, headers=h(w, who)).status_code == 404

    def test_a_coach_reads_their_own_team_and_not_another(self, w):
        assert w["client"].get(f"/api/coach/digest?team_id={w['blue']}", headers=h(w, "coach")).status_code == 403
        mine = w["client"].get("/api/coach/digest", headers=h(w, "coach")).json()
        assert mine["team_id"] == w["red"] and mine["teams"] == [], "with no team asked for, a coach gets their own"

    def test_the_director_reads_the_program_and_any_of_its_teams(self, w):
        whole = w["client"].get("/api/coach/digest", headers=h(w, "director")).json()
        assert whole["team_id"] is None and "families" in whole
        assert w["client"].get(f"/api/coach/digest?team_id={w['blue']}", headers=h(w, "director")).json()["team_name"] == "2031 Blue"


class TestWhenItGoesOut:
    @pytest.fixture
    def chicago(self):
        before = clock.zone_name()
        clock.set_zone("America/Chicago")
        yield
        clock.set_zone(before)

    def test_monday_morning_by_the_programs_clock_not_the_servers(self, w, chicago):
        monday = date(2026, 11, 30)
        at = lambda day, hour: datetime(day.year, day.month, day.day, hour, 5, tzinfo=UTC)  # noqa: E731
        assert N.coach_digests_due(w["conn"], at(monday, 0)) is False, "midnight UTC on Monday is Sunday evening in Tennessee"
        assert N.coach_digests_due(w["conn"], at(monday, 11)) is False, "five in the morning: not yet"
        assert N.coach_digests_due(w["conn"], at(monday, 12)) is True, "six in the morning"

    def test_a_missed_monday_is_made_up_and_then_it_is_done_for_the_week(self, w, chicago):
        tuesday = datetime(2026, 12, 1, 18, 5, tzinfo=UTC)
        assert N.coach_digests_due(w["conn"], tuesday) is True
        N.send_coach_digests(w["conn"], today=date(2026, 12, 1))
        assert N.coach_digests_due(w["conn"], tuesday) is False
        assert N.coach_digests_due(w["conn"], datetime(2026, 12, 6, 18, 5, tzinfo=UTC)) is False, "still done on Sunday"
        assert N.coach_digests_due(w["conn"], datetime(2026, 12, 11, 18, 5, tzinfo=UTC)) is False, "by Friday a missed one is left"
        assert N.coach_digests_due(w["conn"], datetime(2026, 12, 7, 14, 5, tzinfo=UTC)) is True, "next Monday it is due again"

    def test_the_hourly_job_asks_that_question(self):
        src = (Path(__file__).resolve().parent.parent / "scripts" / "run_notifications.py").read_text(encoding="utf-8")
        assert "notify.coach_digests_due(conn)" in src and "date.today().weekday()" not in src

    def test_held_programs_are_not_emailed(self, w, rec):
        stats = N.send_coach_digests(w["conn"], today=THIS_MONDAY)
        assert stats["queued"] == 0 and w["conn"].execute("SELECT COUNT(*) FROM email_outbox").fetchone()[0] == 0
        assert w["conn"].execute("SELECT COUNT(*) FROM notifications WHERE kind = 'coach_digest' AND user_id = ?",
                                 (w["director"]["id"],)).fetchone()[0] == 1, "the in-app copy still lands"


# ----------------------------------------------------------------------------------------------- the lock
def another_process_can_write(path) -> bool:
    other = sqlite3.connect(path, timeout=0.2, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


class TestASignedInRequestDoesNotLockTheDatabase:
    """Every signed-in request used to leave an empty write open on the server's one connection, which locked the
    hourly job and the Monday report out ("database is locked") until some later request happened to commit."""

    def test_reading_leaves_nothing_open(self, w):
        for who, path in (("director", "/api/coach/teams"), ("coach", "/api/coach/digest"), ("ryder", "/api/notifications")):
            assert w["client"].get(path, headers=h(w, who)).status_code == 200
            assert w["conn"].in_transaction is False, path
            assert another_process_can_write(w["path"]), path

    def test_a_right_answer_with_no_failures_on_record_writes_nothing(self, w):
        attempt = throttle.Attempt(keys=["addr:1.2.3.4", "code:abc"]) if hasattr(throttle, "Attempt") else None
        if attempt is None:
            pytest.skip("no Attempt type")
        w["conn"].commit()
        throttle.record_success(w["conn"], attempt)
        assert w["conn"].in_transaction is False

    def test_failures_are_still_cleared_by_a_right_answer(self, w):
        bad = w["client"].get("/api/me", headers={"Authorization": "Bearer nope"})
        assert bad.status_code == 401
        assert w["conn"].execute("SELECT COUNT(*) FROM auth_attempts").fetchone()[0] >= 1
        assert w["client"].get("/api/me", headers=h(w, "director")).status_code == 200
        assert w["conn"].execute("SELECT COUNT(*) FROM auth_attempts WHERE key LIKE 'addr:%'").fetchone()[0] == 0
        assert w["conn"].in_transaction is False

    def test_a_route_that_forgets_to_commit_is_finished_and_named(self, w, monkeypatch):
        def forgetful(conn, attempt):
            conn.execute("UPDATE organizations SET name = name WHERE id = -1")
        monkeypatch.setattr(throttle, "record_success", forgetful)
        api_module.LEFT_OPEN.clear()
        assert w["client"].get("/api/coach/teams", headers=h(w, "director")).status_code == 200
        assert w["conn"].in_transaction is False and another_process_can_write(w["path"])
        assert api_module.LEFT_OPEN == {"GET /api/coach/teams": 1}, "the route template, so it can be fixed"
