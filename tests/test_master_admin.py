"""Master admins: the people who run 0FFDAYS, who can look at every program and change none (offdays/master.py)."""
from __future__ import annotations

import hashlib
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import master as M
from offdays import roster
from offdays.db import connect
from offdays.store import Store

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "offdays" / "web" / "static"
CSV = ("Last Name,First Name,Birth Year,Parent Name,Parent Email,Parent Phone\n"
       "Pierce,Jordan,2012,Dana Pierce,dana@example.com,615 555 0100\n")


@pytest.fixture
def w(tmp_path, monkeypatch):
    monkeypatch.delenv("OFFDAYS_ADMIN_KEY_SHA256", raising=False)
    admin_mod._FAILS.clear()
    store = Store(connect(tmp_path / "m.db"))
    api_module._store = store
    out = {"store": store, "conn": store.conn, "client": TestClient(api_module.app)}
    for key, name in (("dogs", "Nashville Dogs"), ("other", "Other Club")):
        org = store.create_org(name)
        director = store.create_user(org, "director", f"{name} Director", email=f"{key}@example.com")
        team = store.create_team(org, "2031 Red")
        store.apply_import(org, team["id"], store.resolve_import(org, roster.parse(CSV)), director["id"])
        out[key] = {"org": org, "director": director, "team": team}
    yield out
    api_module._store = None
    admin_mod._FAILS.clear()


def key_of(w, name="Matt Kallberg"):
    return M.add(w["conn"], name)


def h(token):
    return {"Authorization": f"Bearer {token}"}


def open_program(w, key, which="dogs"):
    r = w["client"].post(f"/api/admin/programs/{w[which]['org']}/open", headers=h(key))
    assert r.status_code == 201, r.text
    return r.json()


class TestTheDoor:
    def test_the_page_does_not_exist_until_someone_is_a_master_admin(self, w):
        assert w["client"].get("/api/admin/overview", headers=h("anything")).status_code == 404
        assert w["client"].get("/api/admin/me", headers=h("anything")).status_code == 404

    def test_a_master_admin_gets_in_with_their_own_key_and_sees_every_program(self, w):
        made = key_of(w)
        assert made["key"].startswith(M.KEY_PREFIX) and len(made["key"]) > 40
        assert w["client"].get("/api/admin/me", headers=h(made["key"])).json() == {"name": "Matt Kallberg"}
        seen = w["client"].get("/api/admin/overview", headers=h(made["key"])).json()
        assert sorted(p["name"] for p in seen["programs"]) == ["Nashville Dogs", "Other Club"]

    def test_only_a_hash_of_the_key_is_kept(self, w):
        made = key_of(w)
        dump = "\n".join(w["conn"].iterdump())
        assert made["key"] not in dump and made["key"][len(M.KEY_PREFIX):] not in dump
        assert hashlib.sha256(made["key"].encode()).hexdigest() in dump

    def test_a_directors_own_sign_in_is_not_a_key(self, w):
        key_of(w)
        token = w["dogs"]["director"]["token"]
        assert w["client"].get("/api/admin/overview", headers=h(token)).status_code == 401
        assert w["client"].post(f"/api/admin/programs/{w['dogs']['org']}/open", headers=h(token)).status_code == 401

    def test_wrong_keys_are_cut_off(self, w):
        made = key_of(w)
        codes = [w["client"].get("/api/admin/me", headers=h(f"{M.KEY_PREFIX}guess{i:040d}")).status_code for i in range(12)]
        assert codes[0] == 401 and codes[-1] == 429
        assert w["client"].get("/api/admin/me", headers=h(made["key"])).status_code == 429

    def test_a_revoked_key_stops_at_once_and_takes_its_open_programs_with_it(self, w):
        matt, other = key_of(w), key_of(w, "Second Admin")
        opened = open_program(w, matt["key"])
        assert w["client"].get("/api/me", headers=h(opened["token"])).status_code == 200
        assert M.revoke(w["conn"], matt["id"]) is True
        assert w["client"].get("/api/admin/me", headers=h(matt["key"])).status_code == 401
        assert w["client"].get("/api/me", headers=h(opened["token"])).status_code == 401
        assert w["client"].get("/api/admin/me", headers=h(other["key"])).status_code == 200

    def test_the_operator_key_from_the_environment_still_works(self, w, monkeypatch):
        monkeypatch.setenv("OFFDAYS_ADMIN_KEY_SHA256", hashlib.sha256(b"the-operator-key").hexdigest())
        assert w["client"].get("/api/admin/me", headers=h("the-operator-key")).json() == {"name": "Operator"}
        opened = open_program(w, "the-operator-key")
        assert w["client"].get("/api/me", headers=h(opened["token"])).json()["master_admin"]["name"] == "Operator"


class TestLookingAtAProgram:
    def test_they_see_what_its_director_sees(self, w):
        opened = open_program(w, key_of(w)["key"])
        assert opened["program"] == "Nashville Dogs" and opened["token"].startswith(M.PASS_PREFIX)
        me = w["client"].get("/api/me", headers=h(opened["token"])).json()
        assert me["role"] == "director" and me["org_id"] == w["dogs"]["org"]
        assert me["master_admin"]["name"] == "Matt Kallberg" and me["master_admin"]["program"] == "Nashville Dogs"
        fam = w["client"].get("/api/coach/families", headers=h(opened["token"]))
        assert fam.status_code == 200 and fam.json()["total"] == 1
        assert w["client"].get("/api/org/parents", headers=h(opened["token"])).status_code == 200
        assert w["client"].get("/api/coach/admins", headers=h(opened["token"])).status_code == 200

    def test_an_ordinary_director_is_not_marked_as_a_master_admin(self, w):
        me = w["client"].get("/api/me", headers=h(w["dogs"]["director"]["token"])).json()
        assert "master_admin" not in me

    @pytest.mark.parametrize("method,path,body", [
        ("post", "/api/teams", {"name": "New Team"}),
        ("post", "/api/coach/team-link/new", None),
        ("post", "/api/coach/roster/import", {"content": CSV}),
        ("put", "/api/org/season", {"phase": "inseason"}),
        ("post", "/api/coach/admins", {"display_name": "Sneaky", "email": "s@example.com"}),
        ("delete", "/api/teams/1", None),
    ])
    def test_nothing_can_be_changed_while_looking(self, w, method, path, body):
        opened = open_program(w, key_of(w)["key"])
        before = "\n".join(l for l in w["conn"].iterdump() if "master_log" not in l)
        r = getattr(w["client"], method)(path, headers=h(opened["token"]), **({"json": body} if body else {}))
        assert r.status_code == 403 and r.json()["detail"] == M.LOOK_ONLY
        after = "\n".join(l for l in w["conn"].iterdump() if "master_log" not in l)
        assert before == after, "a refused change must change nothing"
        # the same request from the real director is allowed (so the 403 above came from looking, not the route)
        real = getattr(w["client"], method)(path, headers=h(w["dogs"]["director"]["token"]), **({"json": body} if body else {}))
        assert real.status_code != 403

    def test_the_preview_the_dashboard_asks_for_by_itself_is_let_through_and_writes_nothing(self, w):
        matt = key_of(w)
        opened = open_program(w, matt["key"])
        before = "\n".join(w["conn"].iterdump())
        r = w["client"].post("/api/coach/families/invite-preview", json={"intro": "Hello"}, headers=h(opened["token"]))
        assert r.status_code == 200, r.text
        assert before == "\n".join(w["conn"].iterdump()), "a read by POST must write nothing, not even a log line"

    def test_its_neighbour_that_sends_a_test_email_is_refused(self, w):
        opened = open_program(w, key_of(w)["key"])
        r = w["client"].post("/api/coach/families/invite-test", json={"intro": "Hello"}, headers=h(opened["token"]))
        assert r.status_code == 403 and r.json()["detail"] == M.LOOK_ONLY

    def test_the_pass_is_for_one_program_only(self, w):
        """Asking for another program with the same pass still answers for the one that was opened."""
        opened = open_program(w, key_of(w)["key"])
        asked = {**h(opened["token"]), "X-Org-Id": str(w["other"]["org"])}
        assert w["client"].get("/api/me", headers=asked).json()["org_id"] == w["dogs"]["org"]
        mine = w["client"].get("/api/orgs/mine", headers=asked).json()
        assert mine["active_org_id"] == w["dogs"]["org"] and [m["org_id"] for m in mine["memberships"]] == [w["dogs"]["org"]]

    def test_the_pass_runs_out(self, w):
        opened = open_program(w, key_of(w)["key"])
        w["conn"].execute("UPDATE master_passes SET expires_at = ?",
                          ((datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds"),))
        w["conn"].commit()
        assert w["client"].get("/api/me", headers=h(opened["token"])).status_code == 401

    def test_only_a_hash_of_the_pass_is_kept(self, w):
        opened = open_program(w, key_of(w)["key"])
        assert opened["token"] not in "\n".join(w["conn"].iterdump())

    def test_the_directors_own_record_is_not_touched_by_someone_looking(self, w):
        """Looking must not make it seem the director was here today."""
        did = w["dogs"]["director"]["id"]
        w["conn"].execute("UPDATE users SET last_seen_at = NULL WHERE id = ?", (did,))
        w["conn"].commit()
        opened = open_program(w, key_of(w)["key"])
        w["client"].get("/api/me", headers=h(opened["token"]))
        w["client"].get("/api/coach/families", headers=h(opened["token"]))
        assert w["conn"].execute("SELECT last_seen_at FROM users WHERE id = ?", (did,)).fetchone()[0] is None

    def test_a_made_up_pass_is_nothing(self, w):
        key_of(w)
        assert w["client"].get("/api/me", headers=h(M.PASS_PREFIX + "x" * 43)).status_code == 401

    def test_a_program_that_does_not_exist_cannot_be_opened(self, w):
        assert w["client"].post("/api/admin/programs/9999/open", headers=h(key_of(w)["key"])).status_code == 404


class TestItIsWrittenDown:
    def test_every_opening_is_logged_with_who_and_which_program(self, w):
        matt = key_of(w)
        open_program(w, matt["key"], "dogs")
        open_program(w, matt["key"], "other")
        log = w["client"].get("/api/admin/log", headers=h(matt["key"])).json()["log"]
        assert [(e["admin_name"], e["org_name"], e["action"]) for e in log] == [
            ("Matt Kallberg", "Other Club", "opened"), ("Matt Kallberg", "Nashville Dogs", "opened")]

    def test_a_refused_change_is_logged_too(self, w):
        matt = key_of(w)
        opened = open_program(w, matt["key"])
        w["client"].post("/api/teams", json={"name": "New"}, headers=h(opened["token"]))
        first = w["client"].get("/api/admin/log", headers=h(matt["key"])).json()["log"][0]
        assert first["action"] == "refused" and first["detail"] == "POST /api/teams" and first["org_name"] == "Nashville Dogs"

    def test_the_log_is_not_for_directors(self, w):
        key_of(w)
        assert w["client"].get("/api/admin/log", headers=h(w["dogs"]["director"]["token"])).status_code == 401


class TestTheServerScript:
    def run(self, w, capsys, *args):
        spec = importlib.util.spec_from_file_location("master_admin_script", ROOT / "scripts" / "master_admin.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        code = mod.main(["master_admin.py", *args], conn=w["conn"])
        return code, capsys.readouterr().out

    def test_add_shows_the_key_once_then_list_and_revoke(self, w, capsys):
        code, out = self.run(w, capsys, "add", "Matt Kallberg")
        assert code == 0 and "Matt Kallberg is now a master admin (number 1)" in out
        key = next(l.strip() for l in out.splitlines() if l.strip().startswith(M.KEY_PREFIX))
        assert w["client"].get("/api/admin/me", headers=h(key)).status_code == 200
        code, out = self.run(w, capsys, "list")
        assert code == 0 and "Matt Kallberg" in out and "active" in out and key not in out
        code, out = self.run(w, capsys, "revoke", "1")
        assert code == 0 and w["client"].get("/api/admin/me", headers=h(key)).status_code in (401, 404)
        assert self.run(w, capsys, "revoke", "1")[0] == 2
        assert self.run(w, capsys, "nonsense")[0] == 2


class TestAProgramsAdminHasAName:
    def test_the_owner_is_the_director_and_anyone_else_with_that_access_is_an_admin(self, w):
        store, org = w["store"], w["dogs"]["org"]
        second = store.create_user(org, "director", "Dana Park", email="dana.park@example.com")
        coach = store.create_user(org, "coach", "Joel White")
        title = lambda who: w["client"].get("/api/me", headers=h(who["token"])).json().get("title")  # noqa: E731
        assert title(w["dogs"]["director"]) == "director"
        assert title(second) == "admin"
        assert title(coach) == "coach"

    def test_an_admin_does_a_directors_work(self, w):
        second = w["store"].create_user(w["dogs"]["org"], "director", "Dana Park", email="dana.park@example.com")
        assert w["client"].post("/api/teams", json={"name": "2032 Blue"}, headers=h(second["token"])).status_code in (200, 201)
        assert w["client"].get("/api/coach/families", headers=h(second["token"])).status_code == 200


class TestThePages:
    def test_the_master_page_opens_programs_and_shows_the_log(self):
        page = (STATIC / "admin.html").read_text(encoding="utf-8")
        for needle in ("Master admin", "/api/admin/me", "/open", "/api/admin/log", "#master=", "Look at this program"):
            assert needle in page, needle

    def test_the_pass_stays_in_one_tab_and_never_replaces_a_real_sign_in(self):
        js = (STATIC / "api.js").read_text(encoding="utf-8")
        assert "sessionStorage" in js and "offdays.master" in js and "#master=" in js.replace("^#master=", "#master=")
        assert "history.replaceState" in js, "the pass is taken out of the address bar"

    def test_the_dashboard_says_so_for_as_long_as_someone_is_looking(self):
        page = (STATIC / "coach.html").read_text(encoding="utf-8")
        assert 'id="master-banner"' in page and "me.master_admin" in page and "nothing you press here changes anything" in page

    def test_the_privacy_page_says_0ffdays_can_look(self):
        page = (STATIC / "privacy.html").read_text(encoding="utf-8")
        assert "The people who run 0FFDAYS" in page and "recorded" in page
