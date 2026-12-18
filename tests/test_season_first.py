"""No roster goes into a program until the director has set the season's start and end dates.

The program is billed per rostered athlete per day between those dates, so every way a player gets in (a file,
typed rows, Add a player, one athlete at a time, a provider sync, the scheduled sync) waits for them.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import clock
from offdays import store as store_module

ROOT = Path(__file__).resolve().parents[1]
ROSTER = ("First Name,Last Name,Birth Year,Jersey,Parent Name,Parent Email,Parent Phone\n"
          "Ava,Reed,2013,7,Pat Reed,pat.reed@example.com,615-555-0101\n")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(store_module, "REQUIRE_SEASON_FOR_ROSTER", True)
    return TestClient(api_module.app)


def program(client, sport="lacrosse"):
    made = client.post("/api/orgs", json={"name": "Season Club", "sport": sport, "accept_terms": True,
                                          "director_name": "Dana"})
    assert made.status_code == 201, made.text
    made = made.json()
    h = {"Authorization": f"Bearer {made['director']['token']}"}
    team = client.post("/api/teams", headers=h, json={"name": "2031 Red"})
    assert team.status_code == 201, team.text
    return {"org": made["org_id"], "h": h, "team": team.json()["id"], "code": team.json().get("join_code")}


def set_season(client, p, starts="", ends=""):
    return client.put("/api/org/season", headers=p["h"], json={"starts_on": starts, "ends_on": ends})


def season_now():
    today = clock.today()
    return (today - timedelta(days=10)).isoformat(), (today + timedelta(days=120)).isoformat()


def athletes(org):
    return api_module._store.conn.execute(
        "SELECT COUNT(*) FROM users WHERE org_id = ? AND role = 'athlete'", (org,)).fetchone()[0]


def imp(client, p):
    return client.post("/api/coach/roster/import", headers=p["h"],
                       json={"content": ROSTER, "team_id": p["team"], "filename": "red.csv"})


class TestNoDatesNoRoster:
    def test_a_file_or_typed_roster_is_refused_and_nothing_is_written(self, client):
        p = program(client)
        r = imp(client, p)
        assert r.status_code == 409
        assert "season's start and end dates first" in r.json()["detail"]
        assert athletes(p["org"]) == 0
        assert api_module._store.conn.execute(
            "SELECT COUNT(*) FROM roster_imports WHERE org_id = ?", (p["org"],)).fetchone()[0] == 0

    def test_the_preview_says_so_before_any_columns_are_matched(self, client):
        p = program(client)
        r = client.post("/api/coach/roster/preview", headers=p["h"], json={"content": ROSTER})
        assert r.status_code == 409 and "Season" in r.json()["detail"]

    def test_one_player_at_a_time_is_refused_too(self, client):
        p = program(client)
        r = client.post("/api/athletes", headers=p["h"], json={"display_name": "Jo P."})
        assert r.status_code == 409
        assert athletes(p["org"]) == 0

    def test_a_start_with_no_end_is_not_enough(self, client):
        p = program(client)
        starts, _ = season_now()
        set_season(client, p, starts=starts)
        assert imp(client, p).status_code == 409
        assert athletes(p["org"]) == 0

    def test_the_store_itself_refuses_so_no_other_path_gets_round_it(self, client):
        p = program(client)
        store = api_module._store
        plan = store.resolve_import(p["org"], api_module.roster_mod.parse(ROSTER, sport="lacrosse"))
        with pytest.raises(store_module.StoreError, match="season"):
            store.apply_import(p["org"], p["team"], plan, 0)
        assert athletes(p["org"]) == 0

    def test_the_scheduled_sync_writes_nothing_and_says_why(self, client):
        from offdays import roster_sync
        p = program(client)
        store = api_module._store
        roster_sync.BY_KEY["stub"] = roster_sync.Provider(
            key="stub", label="Stub League", credential_label="Token", team_field="Team ID", help_url="",
            fetch=lambda token, ref: [{"first_name": "Jordan", "last_name": "Pierce", "jersey": "7"}], verified=True)
        try:
            director = store.conn.execute("SELECT id FROM users WHERE org_id = ? AND role = 'director'",
                                          (p["org"],)).fetchone()[0]
            store.link_roster(p["org"], p["team"], "stub", "tok", "team-1", director)
            # What the cron sweep calls: apply, with no person behind it. It must not raise (that would stop the
            # sweep for every other program); it records why and writes nobody.
            result = store.sync_roster(p["org"], p["team"], "stub", dry_run=False, actor_id=0)
            assert "season's start and end dates first" in result["error"]
            assert athletes(p["org"]) == 0
            set_season(client, p, *season_now())
            result = store.sync_roster(p["org"], p["team"], "stub", dry_run=False, actor_id=0)
            assert not result.get("error") and athletes(p["org"]) == 1
        finally:
            roster_sync.BY_KEY.pop("stub", None)

    def test_a_family_plan_has_no_season_and_is_not_held_back(self, client):
        store = api_module._store
        org = store.create_org("The Parks")
        store.conn.execute("UPDATE organizations SET kind = ? WHERE id = ?", (store.FAMILY_KIND, org))
        assert store.season_missing(org) is False


class TestWithDates:
    def test_once_both_dates_are_set_the_roster_goes_in(self, client):
        p = program(client)
        r = set_season(client, p, *season_now())
        assert r.status_code == 200, r.text
        r = imp(client, p)
        assert r.status_code == 201, r.text
        assert athletes(p["org"]) == 1
        assert client.post("/api/athletes", headers=p["h"], json={"display_name": "Jo P."}).status_code == 201

    def test_clearing_the_dates_stops_the_next_roster(self, client):
        p = program(client)
        set_season(client, p, *season_now())
        assert imp(client, p).status_code == 201
        set_season(client, p, "", "")
        assert client.post("/api/athletes", headers=p["h"], json={"display_name": "Late Kid"}).status_code == 409


class TestTheDashboardSaysSoFirst:
    def test_both_cards_that_add_players_carry_the_notice(self):
        page = (ROOT / "offdays" / "web" / "static" / "coach.html").read_text(encoding="utf-8")
        for card in ('id="import-card"', 'id="add-player-card"'):
            at = page.index(card)
            assert "data-season-first" in page[at:at + 600], card
        assert "seasonFirst(st.season)" in page
