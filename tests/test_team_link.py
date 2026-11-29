"""One link for the whole program, pasted into the team's own chat (offdays/team_link.py).

The link is the same for every parent, so it proves nothing about who tapped it. A parent says which roster parent
they are with the email or mobile number the PROGRAM holds, and only then gets that family's invite. These tests are
mostly about what the link must NOT do.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import guardians, invites, mailer, roster
from offdays import team_link as TL
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

STATIC = Path(__file__).resolve().parent.parent / "offdays" / "web" / "static"

CSV = (
    "Last Name,First Name,Birth Year,Parent Name,Parent Email,Parent Phone,Parent 2 Name,Parent 2 Email,Parent 2 Phone\n"
    "Pierce,Jordan,2012,Dana Pierce,dana@example.com,615 555 0100,Lee Pierce,lee@example.com,\n"
    "Pierce,Robin,2014,Dana Pierce,dana@example.com,615 555 0100,,,\n"
    "Rivera,Sam,2012,Maria Rivera,,615 555 0200,,,\n"
    "Rivera,Alex,2013,Maria Rivera,,(615) 555-0200,,,\n"
    "Okafor,Lee,2012,,,,,,\n"
)


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers, *a, **k):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def w(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com")
    for mod in (mailer, invites, TL):
        monkeypatch.setattr(mod, "CONFIG", patched)
    monkeypatch.setattr(api_module, "CONFIG", patched)
    store = Store(connect(tmp_path / "tl.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Joel White")
    team = store.create_team(org, "2031 Red")
    store.apply_import(org, team["id"], store.resolve_import(org, roster.parse(CSV)), director["id"])
    other = store.create_org("Other Club")
    other_dir = store.create_user(other, "director", "Other Dir")
    other_team = store.create_team(other, "Elsewhere")
    store.apply_import(other, other_team["id"], store.resolve_import(other, roster.parse(
        "Last Name,First Name,Birth Year,Parent Name,Parent Email,Parent Phone\n"
        "Stone,Casey,2012,Pat Stone,pat@example.com,615 555 0900\n")), other_dir["id"])
    yield {"store": store, "conn": store.conn, "org": org, "other": other, "director": director, "coach": coach,
           "other_dir": other_dir, "client": TestClient(api_module.app), "rec": rec}
    api_module._store = None


def bearer(w, who="director"):
    return {"Authorization": f"Bearer {w[who]['token']}"}


def make_link(w, who="director"):
    r = w["client"].post("/api/coach/team-link/new", headers=bearer(w, who))
    assert r.status_code == 200, r.text
    return r.json()["link"].split("join=")[1]


def start(w, code, contact):
    return w["client"].post(f"/api/join/{code}", json={"contact": contact})


def signup(w, invite, name="Dana Pierce", email="dana@example.com", phone="615 555 0100"):
    r = w["client"].post("/api/guardians/redeem",
                         json={"code": invite, "display_name": name, "email": email, "phone": phone})
    assert r.status_code == 201, r.text
    return r.json()


def kids_of(w, guardian_id):
    return sorted(r[0] for r in w["conn"].execute(
        "SELECT u.display_name FROM guardians g JOIN users u ON u.id = g.athlete_id WHERE g.guardian_id = ?",
        (guardian_id,)))


class TestTheLinkIsTheDirectorsToMake:
    def test_there_is_no_link_until_a_director_makes_one(self, w):
        st = w["client"].get("/api/coach/team-link", headers=bearer(w)).json()
        assert st["on"] is False and st["link"] == "" and st["can_change"] is True

    def test_a_director_makes_it_and_a_coach_can_copy_it(self, w):
        code = make_link(w)
        assert len(code) == TL.CODE_LENGTH
        st = w["client"].get("/api/coach/team-link", headers=bearer(w, "coach")).json()
        assert st["on"] and st["link"] == f"https://app.0ffdays.com/app/index.html?join={code}"
        assert st["can_change"] is False and st["signups"] == []
        # The message to paste has the link alone on its own line.
        assert f"\n\n{st['link']}\n\n" in st["text"] and "Nashville Dogs parents" in st["text"]

    def test_a_coach_cannot_make_replace_or_turn_it_off(self, w):
        for action in ("new", "off"):
            assert w["client"].post(f"/api/coach/team-link/{action}", headers=bearer(w, "coach")).status_code == 403
        assert w["client"].get("/api/coach/team-link", headers=bearer(w)).json()["on"] is False

    def test_nobody_else_can_read_or_change_it(self, w):
        assert w["client"].get("/api/coach/team-link").status_code in (401, 403)
        assert w["client"].post("/api/coach/team-link/new").status_code in (401, 403)

    def test_a_new_link_replaces_the_old_one(self, w):
        old = make_link(w)
        new = make_link(w)
        assert old != new
        assert w["client"].get(f"/api/join/{old}").status_code == 404
        assert start(w, old, "dana@example.com").status_code == 404
        assert w["client"].get(f"/api/join/{new}").json() == {"program": "Nashville Dogs"}

    def test_turning_it_off_stops_the_link_and_the_invites_it_handed_out(self, w):
        code = make_link(w)
        invite = start(w, code, "dana@example.com").json()["code"]
        assert w["client"].post("/api/coach/team-link/off", headers=bearer(w)).json()["on"] is False
        assert w["client"].get(f"/api/join/{code}").status_code == 404
        r = w["client"].post("/api/guardians/redeem", json={
            "code": invite, "display_name": "Dana Pierce", "email": "dana@example.com", "phone": "615 555 0100"})
        assert r.status_code >= 400

    def test_a_made_up_link_is_nothing(self, w):
        make_link(w)
        for code in ("x" * TL.CODE_LENGTH, "", "short", "a" * 60):
            assert w["client"].get(f"/api/join/{code or 'none'}").status_code == 404
            assert start(w, code or "none", "dana@example.com").status_code == 404


class TestAParentSaysWhoTheyAre:
    def test_the_roster_email_gets_the_family_invite_and_one_account_for_both_children(self, w):
        code = make_link(w)
        r = start(w, code, "  Dana@Example.com ")
        assert r.status_code == 200, r.text
        got = r.json()
        assert got["already"] is False and got["athletes"] == ["Jordan", "Robin"] and got["program"] == "Nashville Dogs"
        made = signup(w, got["code"])
        assert kids_of(w, made["guardian_id"]) == ["Jordan Pierce", "Robin Pierce"]

    @pytest.mark.parametrize("typed", ["615 555 0100", "(615) 555-0100", "+1 615-555-0100", "6155550100"])
    def test_the_roster_mobile_number_works_however_it_is_typed(self, w, typed):
        got = start(w, make_link(w), typed).json()
        assert got["athletes"] == ["Jordan", "Robin"]
        assert got["email"] == "", "typing a number must not hand back the email the roster has"

    def test_a_parent_the_roster_has_only_a_number_for_can_sign_up_and_sees_every_child(self, w):
        """Maria has no email on the roster, so she never got an invite at all. The link is her way in."""
        got = start(w, make_link(w), "615-555-0200").json()
        assert got["athletes"] == ["Sam", "Alex"] or got["athletes"] == ["Alex", "Sam"]
        made = signup(w, got["code"], name="Maria Rivera", email="maria@example.com", phone="615 555 0200")
        assert kids_of(w, made["guardian_id"]) == ["Alex Rivera", "Sam Rivera"]
        # and asking again does not make a second account
        again = start(w, w["client"].get("/api/coach/team-link", headers=bearer(w)).json()["link"].split("join=")[1],
                      "615-555-0200").json()
        assert again["already"] is True and "code" not in again

    def test_the_second_parent_on_the_row_gets_only_their_own_child(self, w):
        got = start(w, make_link(w), "lee@example.com").json()
        assert got["athletes"] == ["Jordan"]
        made = signup(w, got["code"], name="Lee Pierce", email="lee@example.com", phone="615 555 0111")
        assert kids_of(w, made["guardian_id"]) == ["Jordan Pierce"]

    @pytest.mark.parametrize("typed", ["nobody@example.com", "615 555 9999", "Dana Pierce", "Jordan Pierce", "12345", "@@@"])
    def test_anything_not_on_the_roster_is_told_so_and_given_nothing(self, w, typed):
        r = start(w, make_link(w), typed)
        assert r.status_code == 400 and r.json()["detail"] == TL.NO_MATCH
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_invites WHERE via = ?", (TL.VIA,)).fetchone()[0] == 0

    def test_another_programs_parent_does_not_match_this_programs_link(self, w):
        code = make_link(w)
        assert start(w, code, "pat@example.com").status_code == 400
        assert start(w, code, "615 555 0900").status_code == 400

    def test_an_address_typed_at_sign_up_is_not_a_roster_address(self, w):
        """Lee signs up and types a different address. That address must not become a way in for anyone."""
        code = make_link(w)
        signup(w, start(w, code, "lee@example.com").json()["code"], name="Lee Pierce",
               email="someone.else@example.com", phone="615 555 0333")
        assert start(w, code, "someone.else@example.com").status_code == 400
        assert start(w, code, "615 555 0333").status_code == 400

    def test_a_removed_athlete_is_not_offered(self, w):
        w["conn"].execute("UPDATE users SET active = 0 WHERE display_name = 'Robin Pierce'")
        w["conn"].commit()
        assert start(w, make_link(w), "dana@example.com").json()["athletes"] == ["Jordan"]

    def test_the_invite_lasts_an_hour(self, w):
        got = start(w, make_link(w), "dana@example.com").json()
        row = w["conn"].execute("SELECT expires_at, created_at, via FROM guardian_invites WHERE via = ?",
                                (TL.VIA,)).fetchone()
        life = datetime.fromisoformat(row["expires_at"]) - datetime.fromisoformat(row["created_at"])
        assert timedelta(minutes=59) <= life <= timedelta(minutes=61)
        w["conn"].execute("UPDATE guardian_invites SET expires_at = ? WHERE via = ?",
                          ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(), TL.VIA))
        w["conn"].commit()
        r = w["client"].post("/api/guardians/redeem", json={
            "code": got["code"], "display_name": "Dana Pierce", "email": "dana@example.com", "phone": "615 555 0100"})
        assert r.status_code >= 400

    def test_asking_twice_leaves_one_live_invite(self, w):
        code = make_link(w)
        first = start(w, code, "dana@example.com").json()["code"]
        second = start(w, code, "615 555 0100").json()["code"]
        assert first != second
        live = w["conn"].execute(
            "SELECT COUNT(*) FROM guardian_invites WHERE via = ? AND revoked_at IS NULL AND redeemed_at IS NULL",
            (TL.VIA,)).fetchone()[0]
        assert live == 1
        r = w["client"].post("/api/guardians/redeem", json={
            "code": first, "display_name": "Dana Pierce", "email": "dana@example.com", "phone": "615 555 0100"})
        assert r.status_code >= 400
        signup(w, second)


class TestNoSecondAccount:
    def test_a_parent_who_already_signed_up_is_pointed_at_get_back_in(self, w):
        code = make_link(w)
        signup(w, start(w, code, "dana@example.com").json()["code"])
        for typed in ("dana@example.com", "615 555 0100"):
            got = start(w, code, typed).json()
            assert got == {"already": True, "message": TL.ALREADY}

    def test_signing_up_from_the_emailed_invite_closes_the_link_for_that_parent(self, w):
        emailed = guardians.create_invite(w["conn"], w["conn"].execute(
            "SELECT id FROM users WHERE display_name = 'Jordan Pierce'").fetchone()[0], w["director"]["id"],
            "dana@example.com")
        signup(w, emailed["code"])
        assert start(w, make_link(w), "dana@example.com").json()["already"] is True

    def test_signing_up_from_the_link_retires_the_emailed_invite(self, w):
        """Otherwise the email, found in junk a week later, would make the same parent a second account."""
        jordan = w["conn"].execute("SELECT id FROM users WHERE display_name = 'Jordan Pierce'").fetchone()[0]
        emailed = guardians.create_invite(w["conn"], jordan, w["director"]["id"], "dana@example.com")
        signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        r = w["client"].post("/api/guardians/redeem", json={
            "code": emailed["code"], "display_name": "Dana Pierce", "email": "dana@example.com", "phone": "615 555 0100"})
        assert r.status_code >= 400
        assert w["conn"].execute("SELECT COUNT(*) FROM users WHERE role = 'guardian' AND org_id = ?",
                                 (w["org"],)).fetchone()[0] == 1

    def test_the_other_parents_invite_is_left_alone(self, w):
        jordan = w["conn"].execute("SELECT id FROM users WHERE display_name = 'Jordan Pierce'").fetchone()[0]
        lee = guardians.create_invite(w["conn"], jordan, w["director"]["id"], "lee@example.com")
        signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        signup(w, lee["code"], name="Lee Pierce", email="lee@example.com", phone="615 555 0111")


class TestTheChildStillNeedsAYes:
    def test_signing_up_through_the_link_is_not_consent(self, w):
        made = signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        assert not guardians.has_consent(w["conn"], made["athlete_id"], guardians.Scope.PARTICIPATION)


class TestTheDirectorKnowsAndCanUndoIt:
    def test_the_director_is_told_and_sees_who_came_through_the_link(self, w):
        made = signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        note = w["conn"].execute("SELECT title, body FROM notifications WHERE user_id = ? AND kind = 'team_link_signup'",
                                 (w["director"]["id"],)).fetchone()
        assert note and "Dana Pierce signed up from the team link" == note["title"]
        assert "Jordan and Robin" in note["body"] and "email on the roster" in note["body"]
        seen = w["client"].get("/api/coach/team-link", headers=bearer(w)).json()["signups"]
        assert [(s["guardian_id"], s["name"], s["athletes"]) for s in seen] == [
            (made["guardian_id"], "Dana Pierce", ["Jordan Pierce", "Robin Pierce"])]

    def test_a_coach_is_not_shown_who_signed_up(self, w):
        signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        st = w["client"].get("/api/coach/team-link", headers=bearer(w, "coach")).json()
        assert st["on"] and st["signups"] == []

    def test_a_number_on_one_childs_row_still_finds_the_whole_family(self, w):
        """The roster has Dana's number beside Jordan only. Dana is still one parent with two children."""
        w["conn"].execute("UPDATE guardian_contacts SET phone = '' WHERE email = 'dana@example.com' AND athlete_id = "
                          "(SELECT id FROM users WHERE display_name = 'Robin Pierce')")
        w["conn"].commit()
        assert start(w, make_link(w), "615 555 0100").json()["athletes"] == ["Jordan", "Robin"]

    def test_an_ordinary_emailed_sign_up_is_not_listed_or_announced(self, w):
        jordan = w["conn"].execute("SELECT id FROM users WHERE display_name = 'Jordan Pierce'").fetchone()[0]
        make_link(w)
        signup(w, guardians.create_invite(w["conn"], jordan, w["director"]["id"], "dana@example.com")["code"])
        assert w["client"].get("/api/coach/team-link", headers=bearer(w)).json()["signups"] == []
        assert w["conn"].execute("SELECT COUNT(*) FROM notifications WHERE kind = 'team_link_signup'").fetchone()[0] == 0

    def test_the_rosters_address_is_emailed_once_email_is_on(self, w):
        w["conn"].execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (w["org"],))
        w["conn"].commit()
        signup(w, start(w, make_link(w), "615 555 0100").json()["code"], email="typed.other@example.com")
        mailer.flush(w["conn"])
        mine = [m for m in w["rec"].sent if "A parent account was set up" in m["subject"]]
        assert [m["to"] for m in mine] == ["dana@example.com"], "to the roster's address, not the one typed"
        assert "Jordan and Robin" in mine[0]["text"] and "If it was not you" in mine[0]["text"]

    def test_nothing_is_emailed_while_the_program_is_on_hold(self, w):
        signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        mailer.flush(w["conn"])
        assert [m for m in w["rec"].sent if "A parent account was set up" in m["subject"]] == []

    def test_a_director_removes_a_wrong_sign_up_and_the_real_parent_can_then_sign_up(self, w):
        code = make_link(w)
        wrong = signup(w, start(w, code, "dana@example.com").json()["code"], name="Not Dana")
        guardians.set_consent(w["conn"], wrong["athlete_id"], wrong["guardian_id"], guardians.Scope.PARTICIPATION, True)
        r = w["client"].post(f"/api/coach/team-link/signups/{wrong['guardian_id']}/remove", headers=bearer(w))
        assert r.status_code == 200, r.text
        assert w["conn"].execute("SELECT COUNT(*) FROM users WHERE id = ?", (wrong["guardian_id"],)).fetchone()[0] == 0
        # the yes that the wrong person gave is withdrawn with them
        assert not guardians.has_consent(w["conn"], wrong["athlete_id"], guardians.Scope.PARTICIPATION)
        # the athletes and the roster's record of their parent are untouched
        assert w["conn"].execute("SELECT COUNT(*) FROM users WHERE role = 'athlete' AND active = 1 AND org_id = ?",
                                 (w["org"],)).fetchone()[0] == 5
        assert w["conn"].execute("SELECT COUNT(*) FROM guardian_contacts WHERE source = 'roster' AND "
                                 "email = 'dana@example.com' AND guardian_id IS NULL").fetchone()[0] == 2
        right = signup(w, start(w, code, "dana@example.com").json()["code"])
        assert kids_of(w, right["guardian_id"]) == ["Jordan Pierce", "Robin Pierce"]

    def test_only_a_director_and_only_link_sign_ups_in_their_own_program(self, w):
        jordan = w["conn"].execute("SELECT id FROM users WHERE display_name = 'Jordan Pierce'").fetchone()[0]
        emailed = signup(w, guardians.create_invite(w["conn"], jordan, w["director"]["id"], "lee@example.com")["code"],
                         name="Lee Pierce", email="lee@example.com")
        linked = signup(w, start(w, make_link(w), "dana@example.com").json()["code"])
        url = "/api/coach/team-link/signups/{}/remove"
        assert w["client"].post(url.format(linked["guardian_id"]), headers=bearer(w, "coach")).status_code == 403
        assert w["client"].post(url.format(linked["guardian_id"]), headers=bearer(w, "other_dir")).status_code == 404
        assert w["client"].post(url.format(emailed["guardian_id"]), headers=bearer(w)).status_code == 404
        assert w["client"].post(url.format(w["director"]["id"]), headers=bearer(w)).status_code == 404
        assert w["conn"].execute("SELECT COUNT(*) FROM users WHERE role = 'guardian'").fetchone()[0] == 2


class TestItCannotBeUsedToWorkThroughAList:
    def test_wrong_answers_are_cut_off(self, w):
        code = make_link(w)
        codes = [start(w, code, f"guess{i}@example.com").status_code for i in range(40)]
        assert 429 in codes, "a run of wrong answers has to be stopped"
        assert start(w, code, "dana@example.com").status_code == 429, "and the right answer does not get through either"

    def test_a_parent_who_gets_it_right_is_not_counted_against(self, w):
        code = make_link(w)
        for _ in range(12):
            assert start(w, code, "dana@example.com").status_code == 200


class TestThePages:
    def test_the_sign_in_page_handles_a_team_link(self):
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        for needle in ("get('join')", "/api/join/", 'id="join-card"', 'id="join-contact"', 'id="join-go"'):
            assert needle in page, needle

    def test_the_dashboard_has_the_link_box_with_copy_and_undo(self):
        page = (STATIC / "coach.html").read_text(encoding="utf-8")
        for needle in ('id="team-link-box"', "/api/coach/team-link", "team-link-copy", "team-link-copy-text",
                       "team-link-new", "team-link-off", "/remove", "navigator.clipboard"):
            assert needle in page, needle

    def test_the_words_say_what_the_link_proves(self):
        page = (STATIC / "coach.html").read_text(encoding="utf-8")
        assert "email or mobile number the roster has" in page
        assert "Only post it where your parents are" in page
