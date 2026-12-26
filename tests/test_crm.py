"""The operator's customer list: programs roll up by themselves, broken down by sport, and only the operator sees it."""
from __future__ import annotations

import re

import csv
import hashlib
import io
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import clock
from offdays import guardians as G
from offdays.db import connect
from offdays.store import Store

KEY = "c" * 32
ROOT = Path(__file__).resolve().parents[1]
ROSTER = ("First Name,Last Name,Birth Year,Jersey,Parent Name,Parent Email,Parent Phone\n"
          "Ava,Reed,2013,7,Pat Reed,pat.reed@example.com,615-555-0101\n"
          "Ben,Cole,2013,12,Sam Cole,sam.cole@example.com,615-555-0102\n"
          "Cy,Young,2013,3,\"=HYPERLINK(\"\"http://x\"\")\",lee.cy@example.com,615-555-0103\n")


@pytest.fixture
def client(tmp_path, monkeypatch):
    api_module._store = Store(connect(tmp_path / "t.db"))
    monkeypatch.setenv("OFFDAYS_ADMIN_KEY_SHA256", hashlib.sha256(KEY.encode()).hexdigest())
    admin_mod._FAILS.clear()
    yield TestClient(api_module.app)
    api_module._store = None
    admin_mod._FAILS.clear()


H = {"Authorization": f"Bearer {KEY}"}


def conn():
    return api_module._store.conn


def start(client, name, sport="lacrosse", director="Dana Director"):
    """What the landing page's "Start a program" sends."""
    made = client.post("/api/orgs", json={"name": name, "sport": sport, "accept_terms": True,
                                          "director_name": director})
    assert made.status_code == 201, made.text
    made = made.json()
    return {"org": made["org_id"], "h": {"Authorization": f"Bearer {made['director']['token']}"}}


def build(client, name="Riverside Lacrosse", sport="lacrosse"):
    """A program the way a director sets it up: a team with its coach, then a roster with parents."""
    p = start(client, name, sport)
    team = client.post("/api/teams", headers=p["h"], json={"name": "2031 Red", "coach_name": "Casey Coach",
                                                           "coach_email": "casey@example.com"})
    assert team.status_code == 201, team.text
    p["team"] = team.json()["id"]
    r = client.post("/api/coach/roster/import", headers=p["h"],
                    json={"content": ROSTER, "team_id": p["team"], "filename": "red.csv"})
    assert r.status_code == 201, r.text
    return p


def crm(client):
    r = client.get("/api/admin/crm", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def row(client, org):
    return next(p for p in crm(client)["programs"] if p["org_id"] == org)


def detail(client, org):
    r = client.get(f"/api/admin/crm/programs/{org}", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def athletes(org):
    return [int(r[0]) for r in conn().execute("SELECT id FROM users WHERE org_id = ? AND role = 'athlete' ORDER BY id",
                                               (org,))]


def join_parent(athlete_id, email, marketing=None):
    inv = G.create_invite(conn(), athlete_id, 1, email)
    g = G.redeem_invite(conn(), inv["code"], "A Parent", email=email)
    G.set_consent(conn(), athlete_id, g["guardian_id"], G.Scope.PARTICIPATION, True)
    if marketing is not None:
        G.set_consent(conn(), athlete_id, g["guardian_id"], G.Scope.MARKETING, marketing)
    conn().commit()


def trained(athlete_id, days_ago=0, n=1):
    for i in range(n):
        at = (clock.now_utc() - timedelta(days=days_ago, minutes=i)).isoformat()
        conn().execute("INSERT INTO sessions(athlete_id, drill_key, nonce, started_at, status) "
                       "VALUES (?, 'lax_wall_ball', ?, ?, 'counted')", (athlete_id, f"n{athlete_id}-{days_ago}-{i}", at))
    conn().commit()


def backdate(table, column, org, days, where="org_id"):
    when = (clock.now_utc() - timedelta(days=days)).isoformat()
    conn().execute(f"UPDATE {table} SET {column} = ? WHERE {where} = ?", (when, org))
    conn().commit()


class TestOnlyTheOperator:
    def test_the_page_is_not_there_without_a_key(self, client, monkeypatch):
        monkeypatch.delenv("OFFDAYS_ADMIN_KEY_SHA256")
        assert client.get("/api/admin/crm", headers=H).status_code == 404

    def test_a_wrong_key_or_a_directors_sign_in_is_refused(self, client):
        p = build(client)
        assert client.get("/api/admin/crm", headers={"Authorization": "Bearer nope"}).status_code == 401
        for url in ("/api/admin/crm", f"/api/admin/crm/programs/{p['org']}", "/api/admin/crm/contacts.csv"):
            assert client.get(url, headers=p["h"]).status_code == 401, url
        assert client.post(f"/api/admin/crm/programs/{p['org']}/notes", headers=p["h"],
                           json={"body": "x"}).status_code == 401

    def test_no_other_route_reads_the_operators_notes(self):
        for path in (ROOT / "offdays").rglob("*.py"):
            # pilot_wipe.py names them only to empty them at launch; it never reads a note.
            if path.name in ("crm.py", "db.py", "pilot_wipe.py"):
                continue
            assert "crm_notes" not in path.read_text(encoding="utf-8"), path
            assert "crm_accounts" not in path.read_text(encoding="utf-8"), path


class TestItRollsUpByItself:
    def test_start_a_program_puts_it_on_the_list(self, client):
        p = start(client, "Hoops Academy", sport="basketball", director="Jordan Hale")
        got = row(client, p["org"])
        assert got["name"] == "Hoops Academy" and got["sport"] == "basketball" and got["sport_label"] == "Basketball"
        assert got["stage"] == "signed_up" and got["director"]["name"] == "Jordan Hale"
        assert crm(client)["totals"]["new_7d"] == 1

    def test_coaches_teams_roster_and_parents_roll_up_under_the_program(self, client):
        p = build(client)
        got = row(client, p["org"])
        assert got["counts"]["teams"] == 1 and got["counts"]["coaches"] == 1
        assert got["counts"]["athletes"] == 3 and got["counts"]["parents"] == 3
        assert got["stage"] == "roster_in"
        d = detail(client, p["org"])
        assert [c["name"] for c in d["coaches"]] == ["Casey Coach"] and d["coaches"][0]["teams"] == "2031 Red"
        [team] = d["teams"]
        assert team["name"] == "2031 Red" and team["coaches"] == ["Casey Coach"]
        assert sorted(x["jersey"] for x in team["players"]) == ["12", "3", "7"]
        assert {x["email"] for x in d["parents"]} == {"pat.reed@example.com", "sam.cole@example.com",
                                                       "lee.cy@example.com"}
        whats = [e["what"] for e in d["timeline"]]
        assert "Program started" in whats and "Team added: 2031 Red" in whats
        assert "Coach added: Casey Coach" in whats and "Roster uploaded: red.csv (3 new players)" in whats

    def test_the_stage_follows_the_families(self, client):
        p = build(client)
        a = athletes(p["org"])
        join_parent(a[0], "pat.reed@example.com")
        assert row(client, p["org"])["stage"] == "families_joining"
        trained(a[0])
        got = row(client, p["org"])
        assert got["stage"] == "training" and got["counts"]["active_7d"] == 1
        conn().execute("UPDATE sessions SET started_at = ?", ((clock.now_utc() - timedelta(days=20)).isoformat(),))
        conn().commit()
        got = row(client, p["org"])
        assert got["stage"] == "gone_quiet" and any(f["key"] == "quiet" for f in got["flags"])

    def test_test_programs_are_not_customers(self, client):
        start(client, "UI health check 123")
        assert crm(client)["programs"] == []


class TestBySport:
    def test_each_sport_adds_up_its_own_programs(self, client):
        build(client, "Riverside Lacrosse", "lacrosse")
        build(client, "Hillside Lacrosse", "lacrosse")
        start(client, "Hoops Academy", sport="basketball")
        sports = {s["sport"]: s for s in crm(client)["sports"]}
        assert set(sports) == {"lacrosse", "basketball"}
        assert sports["lacrosse"]["programs"] == 2 and sports["lacrosse"]["athletes"] == 6
        assert sports["lacrosse"]["coaches"] == 2 and sports["lacrosse"]["teams"] == 2
        assert sports["basketball"]["programs"] == 1 and sports["basketball"]["athletes"] == 0
        assert crm(client)["sports"][0]["sport"] == "lacrosse", "the sport with the most programs first"

    def test_the_contact_list_can_be_cut_by_sport(self, client):
        build(client, "Riverside Lacrosse", "lacrosse")
        start(client, "Hoops Academy", sport="basketball", director="Jordan Hale")
        rows = list(csv.DictReader(io.StringIO(client.get("/api/admin/crm/contacts.csv?sport=basketball",
                                                          headers=H).text)))
        assert [(r["program"], r["role"], r["name"]) for r in rows] == [("Hoops Academy", "director", "Jordan Hale")]


class TestWhatNeedsACall:
    def test_a_program_with_no_team_after_three_days(self, client):
        p = start(client, "Slow Start")
        assert not row(client, p["org"])["flags"]
        backdate("organizations", "created_at", p["org"], 4, where="id")
        assert [f["key"] for f in row(client, p["org"])["flags"]] == ["no_team"]

    def test_a_roster_with_no_parent_after_a_week(self, client):
        p = build(client)
        backdate("roster_imports", "created_at", p["org"], 8)
        assert "no_parents" in [f["key"] for f in row(client, p["org"])["flags"]]

    def test_training_that_fell_by_half(self, client):
        p = build(client)
        a = athletes(p["org"])
        join_parent(a[0], "pat.reed@example.com")
        trained(a[0], days_ago=9, n=8)
        trained(a[0], days_ago=1, n=2)
        assert "dropping" in [f["key"] for f in row(client, p["org"])["flags"]]

    def test_a_season_ending_soon_and_a_roster_with_no_season(self, client):
        p = build(client)
        assert "no_season" in [f["key"] for f in row(client, p["org"])["flags"]]
        today = clock.today()
        conn().execute("UPDATE organizations SET season_starts_on = ?, season_ends_on = ? WHERE id = ?",
                       ((today - timedelta(days=60)).isoformat(), (today + timedelta(days=12)).isoformat(), p["org"]))
        conn().commit()
        keys = [f["key"] for f in row(client, p["org"])["flags"]]
        assert "renewal" in keys and "no_season" not in keys

    def test_flagged_programs_come_first(self, client):
        quiet = start(client, "Fine One")
        late = start(client, "Needs One")
        backdate("organizations", "created_at", late["org"], 5, where="id")
        names = [p["name"] for p in crm(client)["programs"]]
        assert names.index("Needs One") < names.index("Fine One") and quiet


class TestNotesAndFollowUps:
    def test_notes_are_kept_signed_and_can_be_deleted(self, client):
        p = start(client, "Called Club")
        r = client.post(f"/api/admin/crm/programs/{p['org']}/notes", headers=H, json={"body": "Wants a demo Tuesday"})
        assert r.status_code == 201
        [n] = r.json()["notes"]
        assert n["body"] == "Wants a demo Tuesday" and n["author"] == "Operator"
        assert "Note from Operator: Wants a demo Tuesday" in [e["what"] for e in detail(client, p["org"])["timeline"]]
        assert client.delete(f"/api/admin/crm/programs/{p['org']}/notes/{n['id']}", headers=H).json()["notes"] == []

    def test_a_follow_up_due_today_is_flagged_and_can_be_cleared(self, client):
        p = start(client, "Called Club")
        today = clock.today().isoformat()
        r = client.put(f"/api/admin/crm/programs/{p['org']}/follow-up", headers=H,
                       json={"on": today, "what": "check roster is in"})
        assert r.status_code == 200
        got = row(client, p["org"])
        assert got["follow_up"] == {"on": today, "what": "check roster is in"}
        assert got["flags"][0]["key"] == "follow_up"
        client.put(f"/api/admin/crm/programs/{p['org']}/follow-up", headers=H, json={"on": "", "what": ""})
        assert not row(client, p["org"])["flags"]

    def test_a_bad_date_or_unknown_program_is_refused(self, client):
        p = start(client, "Called Club")
        assert client.put(f"/api/admin/crm/programs/{p['org']}/follow-up", headers=H,
                          json={"on": "next tuesday"}).status_code == 422
        assert client.post("/api/admin/crm/programs/999/notes", headers=H, json={"body": "x"}).status_code == 404
        assert client.get("/api/admin/crm/programs/999", headers=H).status_code == 404

    def test_looking_changes_nothing_in_the_program(self, client):
        p = build(client)
        before = conn().total_changes
        crm(client)
        detail(client, p["org"])
        client.get("/api/admin/crm/contacts.csv", headers=H)
        assert conn().total_changes == before


class TestTheContactList:
    def test_every_person_once_with_the_parents_own_marketing_answer(self, client):
        p = build(client)
        a = athletes(p["org"])
        join_parent(a[0], "pat.reed@example.com", marketing=True)
        join_parent(a[1], "sam.cole@example.com", marketing=False)
        r = client.get("/api/admin/crm/contacts.csv", headers=H)
        assert r.headers["content-type"].startswith("text/csv")
        rows = list(csv.DictReader(io.StringIO(r.text)))
        roles = [x["role"] for x in rows]
        assert roles.count("director") == 1 and roles.count("coach") == 1 and roles.count("parent") == 3
        mk = {x["email"]: x["marketing"] for x in rows if x["role"] == "parent"}
        assert mk == {"pat.reed@example.com": "yes", "sam.cole@example.com": "no", "lee.cy@example.com": "not asked"}
        assert all(x["marketing"] == "n/a" for x in rows if x["role"] != "parent")

    def test_a_name_that_is_a_formula_is_made_harmless(self, client):
        build(client)
        text = client.get("/api/admin/crm/contacts.csv?role=parent", headers=H).text
        parent = next(r for r in csv.DictReader(io.StringIO(text)) if r["email"] == "lee.cy@example.com")
        assert parent["name"].startswith("'="), parent["name"]

    def test_an_unknown_role_is_refused(self, client):
        assert client.get("/api/admin/crm/contacts.csv?role=athlete", headers=H).status_code == 400


class TestThePage:
    def test_customers_is_the_first_tab_on_the_master_admin_page(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        assert '<button type="button" data-page="customers" class="on">Customers</button>' in page
        # Three sections. The record of master admins opening a program is still kept and served (/api/admin/log);
        # it is just not a tab.
        assert re.findall(r'data-page="(\w+)"', page)[:3] == ["customers", "prospects", "money"]
        assert 'data-page="log"' not in page and "Who opened what" not in page
        assert "/api/admin/crm" in page and 'id="crm-sports"' in page and 'id="crm-csv"' in page
        # A key stays in memory only. Stored: a random name for this browser, so a device that finished the emailed
        # code is not asked again, and a session only when "Keep me signed in" is ticked (offdays/master_login.py).
        stored = set(re.findall(r"localStorage\.\w+\(([^,)]*)", page))
        assert stored <= {"'offdays.master.device'", "'offdays.master.session'"} and "sessionStorage" not in page, stored


class TestExportCsv:
    """Every list on the master admin page can be written out as a CSV."""

    def test_each_list_has_an_export(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        for key in ("crm-sports", "crm-programs", "crm-programs-all", "people-", "people-director", "people-coach",
                    "people-parent", "pr-shown", "pr-all", "inv-shown", "inv-all"):
            assert f'data-export="{key}"' in page, key
        # written exactly as filtered, and safe to open in a spreadsheet
        assert "exportProspects(prFiltered()" in page and "exportCrmPrograms(crmFiltered()" in page
        assert "DATA.programs.filter(inFilter)" in page and "function csvCell" in page

    def test_the_people_download_takes_a_role(self, client):
        for role in ("director", "coach", "parent"):
            assert client.get(f"/api/admin/crm/contacts.csv?role={role}", headers=H).status_code == 200
