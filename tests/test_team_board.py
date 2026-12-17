"""Team leaderboard: the director chooses which teams' players, and parents, see XP rankings among teammates."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import guardians as G
from offdays.db import connect
from offdays.store import Store

STATIC = Path(__file__).resolve().parents[1] / "offdays" / "web" / "static"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path):
    api_module._store = Store(connect(tmp_path / "t.db"))
    yield TestClient(api_module.app)
    api_module._store = None


@pytest.fixture
def p(client):
    store = api_module._store
    made = client.post("/api/orgs", json={"name": "Big Club", "accept_terms": True, "director_name": "Dir K"}).json()
    org = made["org_id"]
    red = store.create_team(org, "2031 Red", "2026", age_group="2031")
    blue = store.create_team(org, "2031 Blue", "2026", age_group="2031")
    kids = {}
    for name, team, xp, jersey in [("Ana Alvarez", red, 300, "7"), ("Ben Brooks", red, 120, "12"),
                                   ("Cy Chen", red, 120, ""), ("Di Diaz", red, 0, "3"), ("Flo Fox", blue, 50, "9")]:
        kid = store.create_user(org, "athlete", name, birth_year=2016, dominant_hand="right")
        store.join_team(team["join_code"], kid["id"], jersey=jersey)
        if xp:
            store.conn.execute("INSERT INTO xp_ledger(athlete_id, day, amount, reason, created_at) "
                               "VALUES (?, date('now'), ?, 'test', datetime('now'))", (kid["id"], xp))
        kids[name] = kid
    store.conn.commit()
    coach = store.create_user(org, "coach", "Coach R")
    store.assign_staff_to_team(coach["id"], red["id"])
    inv = G.create_invite(store.conn, kids["Ben Brooks"]["id"], 1, "ben.mom@example.com")
    parent = G.redeem_invite(store.conn, inv["code"], "Ben Mom", email="ben.mom@example.com")
    # Ana's parent agreed to her full name on team leaderboards; nobody else's did.
    inv2 = G.create_invite(store.conn, kids["Ana Alvarez"]["id"], 1, "ana.mom@example.com")
    ana_mom = G.redeem_invite(store.conn, inv2["code"], "Ana Mom", email="ana.mom@example.com")
    G.set_consent(store.conn, kids["Ana Alvarez"]["id"], ana_mom["guardian_id"], G.Scope.LEADERBOARD_NAME, True)
    store.conn.commit()
    return {"client": client, "store": store, "red": red["id"], "blue": blue["id"], "kids": kids,
            "director": bearer(made["director"]["token"]), "coach": bearer(coach["token"]),
            "ben": bearer(kids["Ben Brooks"]["token"]), "flo": bearer(kids["Flo Fox"]["token"]),
            "di": bearer(kids["Di Diaz"]["token"]), "parent": bearer(parent["token"]),
            "ben_id": kids["Ben Brooks"]["id"], "ana_id": kids["Ana Alvarez"]["id"]}


def turn(p, team, players, parents=False, who="director"):
    return p["client"].put(f"/api/coach/team-boards/{p[team]}", headers=p[who],
                           json={"players": players, "parents": parents})


def boards(p, who):
    r = p["client"].get("/api/team-board", headers=p[who])
    assert r.status_code == 200, r.text
    return r.json()["boards"]


def parent_boards(p):
    r = p["client"].get(f"/api/parent/athletes/{p['ben_id']}/team-board", headers=p["parent"])
    assert r.status_code == 200, r.text
    return r.json()["boards"]


class TestOnlyTheDirectorChooses:
    def test_off_for_every_team_until_turned_on(self, p):
        teams = p["client"].get("/api/coach/team-boards", headers=p["director"]).json()["teams"]
        assert {(t["team"], t["players"], t["parents"]) for t in teams} == {
            ("2031 Red", False, False), ("2031 Blue", False, False)}
        assert boards(p, "ben") == [] and parent_boards(p) == []

    def test_a_coach_cannot(self, p):
        assert turn(p, "red", True, who="coach").status_code == 403
        assert p["client"].get("/api/coach/team-boards", headers=p["coach"]).status_code == 403

    def test_a_player_or_parent_cannot(self, p):
        assert turn(p, "red", True, who="ben").status_code == 403
        assert turn(p, "red", True, who="parent").status_code == 403

    def test_another_programs_team_is_not_found(self, p):
        assert p["client"].put("/api/coach/team-boards/999", headers=p["director"],
                               json={"players": True}).status_code == 404

    def test_parents_cannot_see_a_board_the_players_do_not(self, p):
        teams = turn(p, "red", False, parents=True).json()["teams"]
        assert next(t for t in teams if t["team"] == "2031 Red")["parents"] is False


class TestWhatAPlayerSees:
    def test_their_own_team_ranked_by_xp_this_week(self, p):
        turn(p, "red", True)
        [b] = boards(p, "ben")
        assert b["team"] == "2031 Red" and b["window"] == "week"
        assert [(r["rank"], r["xp"]) for r in b["rows"]] == [(1, 300), (2, 120), (2, 120)]
        assert [r["you"] for r in b["rows"]].count(True) == 1

    def test_players_who_did_not_train_are_left_off(self, p):
        turn(p, "red", True)
        rows = boards(p, "ben")[0]["rows"]
        assert len(rows) == 3 and all(r["xp"] > 0 for r in rows)
        assert not any("D." in r["name"] or "Diaz" in r["name"] for r in rows)

    def test_a_player_who_has_not_trained_still_sees_the_board_without_themselves(self, p):
        turn(p, "red", True)
        rows = boards(p, "di")[0]["rows"]
        assert len(rows) == 3 and not any(r["you"] for r in rows)

    def test_names_follow_the_parents_choice(self, p):
        turn(p, "red", True)
        names = {r["name"] for r in boards(p, "ben")[0]["rows"]}
        assert "Ana Alvarez" in names, "her parent agreed to her full name"
        assert "Athlete C." in names and "Cy Chen" not in names, "the others show by initial and jersey"
        assert "Ben Brooks" in names, "a player's own row carries their own name"

    def test_no_birth_year_on_file_is_treated_as_a_child(self, p):
        """Rosters usually arrive without birth years. Unknown must not mean "adult" on a board children read."""
        p["store"].conn.execute("UPDATE users SET birth_year = NULL WHERE role = 'athlete'")
        p["store"].conn.commit()
        turn(p, "red", True)
        names = {r["name"] for r in boards(p, "di")[0]["rows"]}
        assert names == {"Ana Alvarez", "B. (#12)", "Athlete C."}, names

    def test_a_player_known_to_be_an_adult_shows_by_name(self, p):
        p["store"].conn.execute("UPDATE users SET birth_year = 1995 WHERE id = ?", (p["kids"]["Cy Chen"]["id"],))
        p["store"].conn.commit()
        turn(p, "red", True)
        assert "Cy Chen" in {r["name"] for r in boards(p, "di")[0]["rows"]}

    def test_only_their_own_team(self, p):
        turn(p, "red", True)
        assert boards(p, "flo") == [], "Blue is off, so a Blue player sees nothing"
        turn(p, "blue", True)
        [b] = boards(p, "flo")
        assert b["team"] == "2031 Blue" and [r["xp"] for r in b["rows"]] == [50]
        assert [x["team"] for x in boards(p, "ben")] == ["2031 Red"]

    def test_no_ids_and_no_other_teams_in_what_is_sent(self, p):
        turn(p, "red", True)
        row = boards(p, "ben")[0]["rows"][0]
        assert set(row) == {"rank", "name", "xp", "you"}

    def test_last_weeks_xp_does_not_count(self, p):
        p["store"].conn.execute("UPDATE xp_ledger SET day = date('now', '-10 day') WHERE athlete_id = ?", (p["ana_id"],))
        p["store"].conn.commit()
        turn(p, "red", True)
        assert [r["xp"] for r in boards(p, "ben")[0]["rows"]] == [120, 120]

    def test_turning_it_off_takes_it_away(self, p):
        turn(p, "red", True)
        turn(p, "red", False)
        assert boards(p, "ben") == []

    def test_the_program_and_other_boards_stay_closed(self, p):
        turn(p, "red", True, parents=True)
        for url in ("/api/leaderboard", f"/api/leaderboard?team_id={p['red']}", "/api/leaderboard?age_group=2031",
                    "/api/standings", "/api/coach/team-ranking"):
            assert p["client"].get(url, headers=p["ben"]).status_code == 403, url
            assert p["client"].get(url, headers=p["parent"]).status_code == 403, url


class TestWhatAParentSees:
    def test_only_if_the_director_says_so(self, p):
        turn(p, "red", True)
        assert parent_boards(p) == [], "players only"
        turn(p, "red", True, parents=True)
        [b] = parent_boards(p)
        assert b["team"] == "2031 Red" and len(b["rows"]) == 3
        assert next(r for r in b["rows"] if r["you"])["name"] == "Ben Brooks", "a parent sees their own child by name"
        assert "Athlete C." in {r["name"] for r in b["rows"]}, "and other children as the rule says"

    def test_only_for_their_own_child(self, p):
        turn(p, "blue", True, parents=True)
        flo = p["kids"]["Flo Fox"]["id"]
        assert p["client"].get(f"/api/parent/athletes/{flo}/team-board", headers=p["parent"]).status_code in (400, 403, 404), "refused, as every parent route refuses a child not theirs"

    def test_a_player_cannot_use_the_parent_route(self, p):
        turn(p, "red", True, parents=True)
        r = p["client"].get(f"/api/parent/athletes/{p['ben_id']}/team-board", headers=p["flo"])
        assert r.status_code in (400, 403, 404), "refused, as every parent route refuses a child not theirs"


class TestThePages:
    def test_the_dashboard_card_is_for_directors_on_settings(self):
        coach = (STATIC / "coach.html").read_text(encoding="utf-8")
        assert 'id="team-board-card"' in coach and "'team-board-card': 'settings'" in coach
        assert "loadTeamBoards(isDirector)" in coach

    def test_the_training_screen_shows_it_only_when_on(self):
        capture = (STATIC / "capture.html").read_text(encoding="utf-8")
        assert '<div class="card hidden" id="team-board-card">' in capture and "/api/team-board" in capture

    def test_the_parent_page_shows_it_only_when_on(self):
        parent = (STATIC / "parent.html").read_text(encoding="utf-8")
        assert 'class="hidden" data-board=' in parent and "/team-board" in parent

    def test_the_privacy_policy_says_so(self):
        text = " ".join((STATIC / "privacy.html").read_text(encoding="utf-8").split())
        assert "<b>team leaderboard</b>" in text and "Nobody outside the team sees it." in text
        assert "Athletes and parents are never shown a ranking" not in text
