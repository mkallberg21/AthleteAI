"""The operator's prospect list: imported from a sheet, worked by hand, never lost on a re-import or at launch."""
from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import pilot_wipe
from offdays import prospects as P
from offdays.db import connect
from offdays.store import Store

KEY = "p" * 32
H = {"Authorization": f"Bearer {KEY}"}
ROOT = Path(__file__).resolve().parents[1]

SHEET = (
    "Tier,Program,Ranked teams,States,Director,Director email (published),Website\n"
    '1,Team 91,114,"AZ, CO, CT",Brian Spallina,info@team91lacrosse.com,https://www.team91lacrosse.com\n'
    '1,Mad Dog Lacrosse,59,"CA, ID",,,\n'
    "4,Cityside,5,WA,,,\n"
    "5,CitySide,1,WA,,,\n"
    "4,Dawgs LC,5,PA,,,\n"
    "5,Lax Dawgs,1,CA,,,\n"
    "5,Westward LC,1,NV,,not-an-email,javascript:alert(1)\n"
    ",,3,MD,,,\n"
    '5,"=HYPERLINK(""http://x"")",1,MD,,,\n'
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    api_module._store = Store(connect(tmp_path / "t.db"))
    monkeypatch.setenv("OFFDAYS_ADMIN_KEY_SHA256", hashlib.sha256(KEY.encode()).hexdigest())
    admin_mod._FAILS.clear()
    yield TestClient(api_module.app)
    api_module._store = None
    admin_mod._FAILS.clear()


def load(client, text=SHEET):
    r = client.post("/api/admin/prospects/import", headers=H, json={"content": text, "source": "sheet.csv"})
    assert r.status_code == 200, r.text
    return r.json()


def listing(client):
    r = client.get("/api/admin/prospects", headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def by_name(client, name):
    return next(p for p in listing(client)["prospects"] if p["name"] == name)


class TestImport:
    def test_one_row_per_club_in_tier_order(self, client):
        got = load(client)
        assert got == {"added": 7, "updated": 0, "merged": 1, "skipped": 1,
                       "columns": ["contact_email", "contact_name", "name", "ranked_teams", "states", "tier",
                                   "website"]}
        names = [p["name"] for p in listing(client)["prospects"]]
        assert names[:2] == ["Team 91", "Mad Dog Lacrosse"]
        t91 = by_name(client, "Team 91")
        assert (t91["tier"], t91["ranked_teams"], t91["states"], t91["contact_name"], t91["contact_email"]) == \
            (1, 114, "AZ, CO, CT", "Brian Spallina", "info@team91lacrosse.com")
        assert t91["status"] == "new" and t91["status_label"] == "Not contacted"

    def test_the_same_club_spelled_twice_is_joined(self, client):
        load(client)
        city = [p for p in listing(client)["prospects"] if p["name"].lower() == "cityside"]
        assert len(city) == 1 and city[0]["ranked_teams"] == 6 and city[0]["tier"] == 4

    def test_the_same_name_in_another_state_is_another_club(self, client):
        load(client)
        dawgs = {p["name"]: p["states"] for p in listing(client)["prospects"] if "Dawgs" in p["name"]}
        assert dawgs == {"Dawgs LC": "PA", "Lax Dawgs": "CA"}
        load(client)  # and stays two on the next import
        assert len([p for p in listing(client)["prospects"] if "Dawgs" in p["name"]]) == 2

    def test_a_bad_email_or_unsafe_website_is_left_blank(self, client):
        load(client)
        w = by_name(client, "Westward LC")
        assert w["contact_email"] == "" and w["website"] == ""

    def test_importing_again_keeps_the_operators_work(self, client):
        load(client)
        pid = by_name(client, "Mad Dog Lacrosse")["id"]
        r = client.put(f"/api/admin/prospects/{pid}", headers=H, json={
            "status": "talking", "notes": "Call back after tryouts", "follow_up_on": "2027-01-15",
            "contact_name": "Jamie Ortiz", "contact_email": "jamie@example.com"})
        assert r.status_code == 200, r.text
        again = load(client, SHEET.replace("Mad Dog Lacrosse,59", "Mad Dog Lacrosse,61"))
        assert again["added"] == 0 and again["updated"] == 7
        p = by_name(client, "Mad Dog Lacrosse")
        assert p["ranked_teams"] == 61
        assert (p["status"], p["notes"], p["follow_up_on"], p["contact_name"], p["contact_email"]) == \
            ("talking", "Call back after tryouts", "2027-01-15", "Jamie Ortiz", "jamie@example.com")

    def test_a_file_without_a_name_column_is_refused_in_words(self, client):
        r = client.post("/api/admin/prospects/import", headers=H, json={"content": "Tier,States\n1,MD\n"})
        assert r.status_code == 400 and "name" in r.json()["detail"]


class TestWorkingTheList:
    def test_status_dates_and_contacts_are_checked(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        for body in ({"status": "maybe"}, {"follow_up_on": "next week"}, {"contact_email": "nope"},
                     {"website": "javascript:alert(1)"}):
            assert client.put(f"/api/admin/prospects/{pid}", headers=H, json=body).status_code == 400, body
        assert client.put("/api/admin/prospects/9999", headers=H, json={"status": "new"}).status_code == 404

    def test_the_club_details_can_be_corrected_and_survive_a_reimport(self, client):
        load(client)
        pid = by_name(client, "Westward LC")["id"]
        r = client.put(f"/api/admin/prospects/{pid}", headers=H, json={
            "name": "Westward Lacrosse Club", "states": "nv, ca", "tier": "3", "contact_name": "Sam Lee",
            "contact_phone": "(702) 555-0199", "website": "westwardlax.com", "contact_email": "sam@westwardlax.com"})
        assert r.status_code == 200, r.text
        got = r.json()
        assert (got["name"], got["states"], got["tier"], got["contact_phone"], got["website"]) == \
            ("Westward Lacrosse Club", "CA, NV", 3, "(702) 555-0199", "https://westwardlax.com")
        # the next import of the sheet still finds this club, and keeps what was typed
        assert load(client)["added"] == 0
        p = by_name(client, "Westward Lacrosse Club")
        assert (p["contact_name"], p["contact_phone"], p["website"], p["tier"], p["states"]) == \
            ("Sam Lee", "(702) 555-0199", "https://westwardlax.com", 3, "CA, NV")
        client.put(f"/api/admin/prospects/{pid}", headers=H, json={"tier": ""})
        assert by_name(client, "Westward Lacrosse Club")["tier"] is None
        for body in ({"name": "  "}, {"tier": "12"}, {"tier": "x"}, {"contact_phone": "call me"}):
            assert client.put(f"/api/admin/prospects/{pid}", headers=H, json=body).status_code == 400, body

    def test_follow_ups_due_are_counted(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        client.put(f"/api/admin/prospects/{pid}", headers=H, json={"follow_up_on": "2020-01-01"})
        assert listing(client)["totals"]["follow_up_due"] == 1
        client.put(f"/api/admin/prospects/{pid}", headers=H, json={"status": "not_interested"})
        assert listing(client)["totals"]["follow_up_due"] == 0

    def test_a_club_that_starts_a_program_shows_as_signed_up(self, client):
        load(client)
        made = client.post("/api/orgs", json={"name": "Mad Dog", "sport": "lacrosse", "accept_terms": True,
                                              "director_name": "Dana"})
        assert made.status_code == 201, made.text
        p = by_name(client, "Mad Dog Lacrosse")
        assert p["status"] == "signed_up" and p["program"]["name"] == "Mad Dog"
        assert next(s for s in listing(client)["statuses"] if s["key"] == "signed_up")["count"] == 1

    def test_take_off_the_list(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        assert client.delete(f"/api/admin/prospects/{pid}", headers=H).status_code == 200
        assert all(p["name"] != "Team 91" for p in listing(client)["prospects"])

    def test_the_download_is_safe_to_open_in_a_spreadsheet(self, client):
        load(client)
        r = client.get("/api/admin/prospects.csv", headers=H)
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(r.text)))
        assert rows[0] == list(P.CSV_COLUMNS) and len(rows) == 8
        assert any(row[0].startswith("'=HYPERLINK") for row in rows[1:])


class TestManySports:
    SOCCER = ("Tier,Program,Size signal,States,Boys/Girls,Director,Director email (published),Website,"
              "What the size signal means\n"
              "1,Mad Dog,40,\"CA, ID\",Both,,,,Ranked teams on USA Rank\n"
              "2,Concorde Fire Soccer Club,240,GA,Boys,,,,Ranked teams on USA Rank\n")

    def test_the_same_club_on_two_sports_is_two_prospects(self, client):
        load(client)
        r = client.post("/api/admin/prospects/import", headers=H, json={"content": self.SOCCER, "sport": "Soccer"})
        assert r.status_code == 200 and r.json()["added"] == 2, r.text
        dogs = sorted((p["sport"], p["ranked_teams"]) for p in listing(client)["prospects"]
                      if p["name"].startswith("Mad Dog"))
        assert dogs == [("lacrosse", 59), ("soccer", 40)]
        cf = by_name(client, "Concorde Fire Soccer Club")
        assert (cf["gender"], cf["size_note"], cf["sport_label"]) == ("boys", "Ranked teams on USA Rank", "Soccer")
        assert {s["sport"]: s["count"] for s in listing(client)["sports"]} == {"lacrosse": 7, "soccer": 2}

    def test_boys_and_girls_tabs_stay_separate(self, client):
        for seg, teams in (("boys", 59), ("girls", 12)):
            text = f'Tier,Program,Ranked teams,States\n1,Mad Dog Lacrosse,{teams},"CA, ID"\n'
            r = client.post("/api/admin/prospects/import", headers=H,
                            json={"content": text, "sport": "lacrosse", "segment": seg})
            assert r.json()["added"] == 1
        rows = sorted((p["gender"], p["ranked_teams"]) for p in listing(client)["prospects"])
        assert rows == [("boys", 59), ("girls", 12)]
        # importing the boys tab again refreshes the boys row only
        client.post("/api/admin/prospects/import", headers=H, json={
            "content": 'Tier,Program,Ranked teams,States\n1,Mad Dog Lacrosse,61,"CA, ID"\n', "segment": "boys"})
        assert sorted(p["ranked_teams"] for p in listing(client)["prospects"]) == [12, 61]

    def test_a_soccer_program_does_not_sign_up_the_lacrosse_prospect(self, client):
        load(client)
        client.post("/api/orgs", json={"name": "Mad Dog", "sport": "soccer", "accept_terms": True,
                                       "director_name": "Dana"})
        assert by_name(client, "Mad Dog Lacrosse")["program"] is None

    def test_the_big_list_comes_compressed(self, client):
        load(client)
        r = client.get("/api/admin/prospects", headers={**H, "Accept-Encoding": "gzip"})
        assert r.status_code == 200 and r.headers.get("content-encoding") == "gzip"
        assert len(r.json()["prospects"]) == 7


class TestOnlyTheOperator:
    def test_no_key_or_a_directors_sign_in_is_refused(self, client):
        load(client)
        made = client.post("/api/orgs", json={"name": "Some Club", "sport": "lacrosse", "accept_terms": True,
                                              "director_name": "Dana"}).json()
        dh = {"Authorization": f"Bearer {made['director']['token']}"}
        for h in ({}, dh):
            admin_mod._FAILS.clear()  # each refusal counts toward the lockout; this test is about the 401
            assert client.get("/api/admin/prospects", headers=h).status_code == 401
            assert client.get("/api/admin/prospects.csv", headers=h).status_code == 401
            assert client.post("/api/admin/prospects/import", headers=h, json={"content": SHEET}).status_code == 401
            admin_mod._FAILS.clear()
            assert client.put("/api/admin/prospects/1", headers=h, json={"status": "talking"}).status_code == 401
            assert client.delete("/api/admin/prospects/1", headers=h).status_code == 401

    def test_no_other_module_reads_the_list(self):
        for path in (ROOT / "offdays").rglob("*.py"):
            if path.name in ("prospects.py", "db.py", "pilot_wipe.py", "admin.py"):
                continue
            assert "prospects" not in path.read_text(encoding="utf-8"), path


class TestLinksOnThePage:
    HTML = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")

    def test_web_addresses_in_notes_and_websites_are_links(self):
        assert "function linkify(text)" in self.HTML and "return esc(text).replace(/https?:" in self.HTML
        assert "${linkify(p.notes)}" in self.HTML and "${linkify(n.body)}" in self.HTML
        assert "esc(siteLabel(p.website))" in self.HTML
        assert self.HTML.count('target="_blank" rel="noopener noreferrer"') >= 3

    def test_the_club_name_opens_the_club(self):
        row = self.HTML[self.HTML.index("function prRow(p)"):]
        assert '<a href="#pr-${id}" class="t-name pr-name" data-pr-open="${id}"' in row
        assert "e.preventDefault();" in self.HTML and "row.scrollIntoView(" in self.HTML


class TestTheLaunchWipeKeepsIt:
    def test_prospects_survive_the_wipe(self, client, tmp_path):
        load(client)
        conn = api_module._store.conn
        client.post("/api/orgs", json={"name": "Mad Dog", "sport": "lacrosse", "accept_terms": True,
                                       "director_name": "Dana"})
        assert "prospects" in pilot_wipe.KEEP
        pilot_wipe.wipe(conn, tmp_path / "uploads")
        left = listing(client)["prospects"]
        assert len(left) == 7
        # the program is gone, so the club is a prospect again rather than linked to whoever gets its old id
        assert by_name(client, "Mad Dog Lacrosse")["program"] is None


class TestNameAndEmailChecked:
    """A tick that the director's name and email were checked by hand, before anyone is emailed."""

    def put(self, client, pid, body):
        return client.put(f"/api/admin/prospects/{pid}", headers=H, json=body)

    def test_ticking_records_who_and_when_and_untick_clears(self, client):
        load(client)
        p = by_name(client, "Team 91")
        assert p["contact_verified"] is False
        got = self.put(client, p["id"], {"contact_verified": True}).json()
        assert got["contact_verified"] is True and got["contact_verified_by"] == "Operator"
        assert got["contact_verified_at"][:2] == "20"
        assert listing(client)["totals"]["verified"] == 1
        off = self.put(client, p["id"], {"contact_verified": False}).json()
        assert off["contact_verified"] is False and off["contact_verified_by"] == ""

    def test_it_needs_a_name_and_an_email(self, client):
        load(client)
        p = by_name(client, "Mad Dog Lacrosse")
        assert self.put(client, p["id"], {"contact_verified": True}).status_code == 400
        both = self.put(client, p["id"], {"contact_name": "Pat Doe", "contact_email": "pat@maddog.com",
                                          "contact_verified": True}).json()
        assert both["contact_verified"] is True

    def test_changing_the_name_or_email_clears_the_tick(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"contact_verified": True})
        same = self.put(client, pid, {"contact_email": "info@team91lacrosse.com", "notes": "called"}).json()
        assert same["contact_verified"] is True, "saving the same email is not a change"
        moved = self.put(client, pid, {"contact_email": "new@team91lacrosse.com"}).json()
        assert moved["contact_verified"] is False
        self.put(client, pid, {"contact_verified": True})
        assert self.put(client, pid, {"contact_name": "Someone Else"}).json()["contact_verified"] is False

    def test_a_reimport_keeps_the_tick(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"contact_verified": True})
        load(client)
        assert by_name(client, "Team 91")["contact_verified"] is True

    def test_the_download_says_who_checked(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"contact_verified": True})
        rows = list(csv.DictReader(io.StringIO(client.get("/api/admin/prospects.csv", headers=H).text)))
        team = next(r for r in rows if r["club"] == "Team 91")
        assert team["name_and_email_checked"].endswith("by Operator")

    def test_the_page_has_the_tick_and_the_filter(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        for needle in ('data-pr-verify="${id}"', "contact_verified: c.checked", 'id="pr-verified"',
                       "Name and email checked", "'pr-verified'"):
            assert needle in page, needle
        row = page.split("function prRow(p)")[1].split("function prErr")[0]
        tick = row.index('data-pr-verify="${id}"')
        assert "p.contact_name && p.contact_email ?" not in row[max(0, tick - 400):tick], "the tick is on every prospect"
        assert 'id="pr-verify-form-${id}"' in row and "body.contact_verified = tick.checked" in page


class TestReadyToEmail:
    """'Ready to email' is decided from the row, so nobody ticks thousands of clubs by hand."""

    @pytest.mark.parametrize("name,email,site,verified,shared,want", [
        ("Pat Doe", "pat.doe@gmail.com", "", False, 1, "ready"),
        ("Pat Doe", "pat@maddoglax.com", "https://www.maddoglax.com/about", False, 1, "ready"),
        ("Pat Doe", "pat@mail.maddoglax.com", "maddoglax.com", False, 1, "ready"),
        ("Pat Doe", "pat@otherleague.org", "https://maddoglax.com", False, 1, "needs_look"),
        ("Pat Doe", "pat@maddoglax.com", "", False, 1, "needs_look"),
        ("Pat Doe", "info@maddoglax.com", "https://maddoglax.com", False, 1, "general_inbox"),
        ("Pat Doe", "Registrar2@maddoglax.com", "https://maddoglax.com", False, 1, "general_inbox"),
        ("Pat Doe", "pat.doe@gmail.com", "", False, 3, "needs_look"),
        ("Club Director", "pat.doe@gmail.com", "", False, 1, "needs_look"),
        ("Pat", "pat.doe@gmail.com", "", False, 1, "needs_look"),
        ("Pat Doe", "pat.doe@gmail", "", False, 1, "needs_look"),
        ("", "pat.doe@gmail.com", "", False, 1, "no_contact"),
        ("Pat Doe", "", "", True, 0, "no_contact"),
        ("Pat Doe", "info@maddoglax.com", "", True, 5, "ready"),
    ])
    def test_buckets(self, name, email, site, verified, shared, want):
        got, why = P.readiness(name, email, site, verified, shared)
        assert got == want and why

    def test_listing_counts_and_rows_carry_it(self, client):
        load(client)
        pid = by_name(client, "Mad Dog Lacrosse")["id"]
        client.put(f"/api/admin/prospects/{pid}", headers=H,
                   json={"contact_name": "Pat Doe", "contact_email": "pat.doe@gmail.com"})
        got = listing(client)
        assert by_name(client, "Mad Dog Lacrosse")["readiness"] == "ready"
        assert by_name(client, "Team 91")["readiness"] == "general_inbox"
        assert got["totals"]["ready"] == 1 and got["totals"]["general_inbox"] == 1
        assert sum(got["totals"][k] for k, _ in P.READINESS) == got["totals"]["all"]

    def test_a_person_can_make_any_row_ready_and_a_new_email_undoes_it(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        put = lambda body: client.put(f"/api/admin/prospects/{pid}", headers=H, json=body).json()
        assert put({"contact_verified": True})["readiness"] == "ready"
        assert put({"contact_email": "office@team91lacrosse.com"})["readiness"] == "general_inbox"

    def test_one_email_on_three_clubs_needs_a_look(self, client):
        load(client)
        for club in ("Mad Dog Lacrosse", "Cityside", "Dawgs LC"):
            pid = by_name(client, club)["id"]
            client.put(f"/api/admin/prospects/{pid}", headers=H,
                       json={"contact_name": "Pat Doe", "contact_email": "pat.doe@gmail.com"})
        assert by_name(client, "Cityside")["readiness"] == "needs_look"

    def test_the_download_has_the_column(self, client):
        load(client)
        rows = list(csv.DictReader(io.StringIO(client.get("/api/admin/prospects.csv", headers=H).text)))
        assert next(r for r in rows if r["club"] == "Team 91")["ready_to_email"] == "General inbox only"

    def test_the_page_has_the_tiles_and_the_filter(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        for needle in ('id="pr-ready"', "'Ready to email', 'good', 'ready'", "'Needs a look'", "data-pr-ready-tile",
                       "p.readiness === ready", "'pr-ready'", "data-pr-readiness"):
            assert needle in page, needle


class TestMoreContacts:
    """Other people at a club next to the director: an assistant director, a coach, a registrar."""

    def put(self, client, pid, body):
        return client.put(f"/api/admin/prospects/{pid}", headers=H, json=body)

    def test_added_listed_and_kept_on_a_reimport(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        r = self.put(client, pid, {"more_contacts": [
            {"name": "  Jamie   Fox ", "role": "Assistant director", "email": "Jamie@Team91.com", "phone": "(555) 010-2000"},
            {"name": "", "role": "", "email": "", "phone": ""}]})
        assert r.status_code == 200, r.text
        want = [{"name": "Jamie Fox", "role": "Assistant director", "email": "jamie@team91.com", "phone": "(555) 010-2000"}]
        assert r.json()["more_contacts"] == want
        load(client)
        assert by_name(client, "Team 91")["more_contacts"] == want
        assert by_name(client, "Mad Dog Lacrosse")["more_contacts"] == []

    def test_they_do_not_change_the_director_or_ready_to_email(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"contact_verified": True})
        got = self.put(client, pid, {"more_contacts": [{"name": "Pat Doe", "email": "pat.doe@gmail.com"}]}).json()
        assert got["contact_email"] == "info@team91lacrosse.com" and got["contact_verified"] and got["readiness"] == "ready"

    def test_saving_without_the_field_keeps_them_and_an_empty_list_clears_them(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"more_contacts": [{"name": "Pat Doe"}]})
        assert self.put(client, pid, {"notes": "called"}).json()["more_contacts"][0]["name"] == "Pat Doe"
        assert self.put(client, pid, {"more_contacts": []}).json()["more_contacts"] == []

    def test_bad_ones_are_refused_in_words(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        for c in ({"role": "Coach"}, {"name": "Pat", "email": "pat@"}, {"name": "Pat", "phone": "call me"}):
            r = self.put(client, pid, {"more_contacts": [c]})
            assert r.status_code == 400 and r.json()["detail"], c
        r = self.put(client, pid, {"more_contacts": [{"name": f"P{i}"} for i in range(P.MAX_MORE_CONTACTS + 1)]})
        assert r.status_code == 400

    def test_a_damaged_value_reads_as_nobody(self):
        assert P._more("not json") == [] and P._more('{"a":1}') == [] and P._more(None) == []

    def test_the_download_lists_them(self, client):
        load(client)
        pid = by_name(client, "Team 91")["id"]
        self.put(client, pid, {"more_contacts": [{"name": "Pat Doe", "role": "Coach", "email": "pat@x.com"}, {"name": "Lee Ray"}]})
        rows = list(csv.DictReader(io.StringIO(client.get("/api/admin/prospects.csv", headers=H).text)))
        assert next(r for r in rows if r["club"] == "Team 91")["other_contacts"] == "Pat Doe (Coach) pat@x.com; Lee Ray"

    def test_the_page_can_add_and_remove_them(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        for needle in ("data-pr-mc-add", "data-mc-x", "body.more_contacts", "Other contacts at this club", "data-pr-more"):
            assert needle in page, needle


class TestSocialMedia:
    """Each club's social media accounts: typed, imported from a sheet, or read off its own website."""

    def test_addresses_and_handles_come_out_canonical(self):
        from offdays import socials as S
        assert S.normalize("instagram", "@dawgs.lax") == "https://www.instagram.com/dawgs.lax"
        assert S.normalize("instagram", "instagram.com/dawgslax/?hl=en") == "https://www.instagram.com/dawgslax"
        assert S.normalize("x", "https://twitter.com/DawgsLax") == "https://x.com/DawgsLax"
        assert S.normalize("facebook", "https://m.facebook.com/DawgsLacrosse/") == "https://www.facebook.com/DawgsLacrosse"
        assert S.normalize("facebook", "https://www.facebook.com/profile.php?id=100064") == \
            "https://www.facebook.com/profile.php?id=100064"
        assert S.normalize("tiktok", "tiktok.com/@dawgs") == "https://www.tiktok.com/@dawgs"
        assert S.normalize("youtube", "https://youtube.com/@DawgsTV") == "https://www.youtube.com/@DawgsTV"
        # share buttons, single posts, embeds and the platforms' own pages are not a club's account
        for p, v in (("facebook", "https://www.facebook.com/sharer/sharer.php?u=x"), ("x", "https://twitter.com/intent/tweet"),
                     ("instagram", "https://www.instagram.com/p/Cxyz/"), ("youtube", "https://www.youtube.com/watch?v=1"),
                     ("facebook", "https://www.facebook.com/"), ("instagram", "https://evil.com/instagram.com/x"),
                     ("facebook", "javascript:alert(1)"), ("instagram", "https://www.instagram.com/sportsengine")):
            assert S.normalize(p, v) == "", (p, v)

    def test_a_page_gives_the_clubs_own_accounts(self):
        from offdays import socials as S
        html = """
          <a href="https://www.facebook.com/DawgsLacrosse">FB</a><a href="https://www.facebook.com/DawgsLacrosse/">FB</a>
          <a href="https://www.instagram.com/dawgslax/">IG</a>
          <a href="https://www.facebook.com/sharer/sharer.php?u=https://dawgs.org">Share</a>
          <a href="https://twitter.com/SportsEngine">Powered by</a><a href="https://www.facebook.com/sportsengine">SE</a>
          <a href="/about">About</a>
          <script>var feed = "https://www.tiktok.com/@dawgslax";</script>"""
        assert S.from_html(html, "https://dawgs.org/") == {
            "facebook": "https://www.facebook.com/DawgsLacrosse", "instagram": "https://www.instagram.com/dawgslax",
            "tiktok": "https://www.tiktok.com/@dawgslax"}

    def test_a_sheet_fills_social_columns_and_never_overwrites(self, client):
        load(client, "Program,States,Instagram,Facebook\nDawgs LC,PA,@dawgslax,\n")
        assert by_name(client, "Dawgs LC")["socials"] == {"instagram": "https://www.instagram.com/dawgslax"}
        load(client, "Program,States,Instagram,Facebook\nDawgs LC,PA,@other,facebook.com/DawgsPA\n")
        assert by_name(client, "Dawgs LC")["socials"] == {"instagram": "https://www.instagram.com/dawgslax",
                                                         "facebook": "https://www.facebook.com/DawgsPA"}

    def test_typed_accounts_are_checked_and_can_be_cleared(self, client):
        load(client)
        pid = by_name(client, "Cityside")["id"]
        r = client.put(f"/api/admin/prospects/{pid}", headers=H, json={"socials": {"instagram": "@citysidelax"}})
        assert r.status_code == 200 and r.json()["socials"] == {"instagram": "https://www.instagram.com/citysidelax"}
        bad = client.put(f"/api/admin/prospects/{pid}", headers=H, json={"socials": {"facebook": "https://evil.com/x"}})
        assert bad.status_code == 400 and "Facebook" in bad.json()["detail"]
        r = client.put(f"/api/admin/prospects/{pid}", headers=H, json={"socials": {"instagram": ""}})
        assert r.json()["socials"] == {}

    def test_links_are_read_off_websites_once_and_typed_ones_win(self, client, monkeypatch):
        from offdays import socials as S
        load(client)
        conn = api_module._store.conn
        conn.execute("UPDATE prospects SET website = 'https://www.cityside.org' WHERE name = 'Cityside'")
        conn.commit()
        read = []

        def fake(url):
            read.append(url)
            if "team91" in url:
                return {"instagram": "https://www.instagram.com/team91lax"}
            return {"facebook": "https://www.facebook.com/Cityside", "instagram": "https://www.instagram.com/cityside"}
        monkeypatch.setattr(S, "find_on_site", fake)
        pid = by_name(client, "Cityside")["id"]
        client.put(f"/api/admin/prospects/{pid}", headers=H, json={"socials": {"instagram": "@citysidewa"}})
        r = client.post("/api/admin/prospects/find-socials", headers=H, json={"limit": 40})
        assert r.status_code == 200 and r.json()["left"] == 0 and r.json()["with_links"] == 2
        assert sorted(read) == ["https://www.cityside.org", "https://www.team91lacrosse.com"]
        assert by_name(client, "Cityside")["socials"] == {"facebook": "https://www.facebook.com/Cityside",
                                                          "instagram": "https://www.instagram.com/citysidewa"}
        assert by_name(client, "Team 91")["socials"] == {"instagram": "https://www.instagram.com/team91lax"}
        # read once: a second run reads nothing
        assert client.post("/api/admin/prospects/find-socials", headers=H, json={}).json()["checked"] == 0
        rows = list(csv.DictReader(io.StringIO(client.get("/api/admin/prospects.csv", headers=H).text)))
        assert next(r for r in rows if r["club"] == "Team 91")["instagram"] == "https://www.instagram.com/team91lax"

    def test_an_account_on_many_club_sites_is_not_any_clubs(self, client):
        load(client)
        conn = api_module._store.conn
        for i, name in enumerate(("Team 91", "Mad Dog Lacrosse", "Cityside", "Dawgs LC")):
            conn.execute("UPDATE prospects SET website = ?, socials_checked_at = 'x', socials_found = ? WHERE name = ?",
                         (f"https://club{i}.org", '{"facebook": "https://www.facebook.com/SomeLeagueApp"}', name))
        conn.commit()
        assert by_name(client, "Cityside")["socials"] == {}

    def test_the_server_only_reads_public_web_pages(self):
        from offdays import socials as S
        for url in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/", "https://10.0.0.5/",
                    "http://[::1]/", "https://example.com:8443/", "ftp://example.com/", "file:///etc/passwd"):
            with pytest.raises(S.FetchError):
                S.fetch_page(url)
        assert S.find_on_site("http://127.0.0.1/") == {}

    def test_the_page_has_the_fields_the_filter_and_the_finder(self):
        html = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        assert 'id="pr-has-social"' in html and "pr-soc-${key}-${id}" in html and 'id="pr-find-socials"' in html
        assert "/api/admin/prospects/find-socials" in html and "${socialLinks(p)}" in html
