"""The director confirms every team is in; the operator is emailed each morning to invoice."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import clock
from offdays import enrollment
from offdays import master as master_mod

ROOT = Path(__file__).resolve().parents[1]
ROSTER = ("First Name,Last Name,Birth Year,Jersey,Parent Name,Parent Email\n"
          "Ava,Reed,2013,7,Pat Reed,pat.reed@example.com\n"
          "Ben,Cole,2013,12,Sam Cole,sam.cole@example.com\n")


@pytest.fixture
def client():
    admin_mod._FAILS.clear()
    yield TestClient(api_module.app)
    admin_mod._FAILS.clear()


def conn():
    return api_module._store.conn


def program(client, name="Riverside Lacrosse", teams=("2031 Red",), rosters=True, season=True):
    made = client.post("/api/orgs", json={"name": name, "sport": "lacrosse", "accept_terms": True,
                                          "director_name": "Dana Director"}).json()
    h = {"Authorization": f"Bearer {made['director']['token']}"}
    p = {"org": made["org_id"], "h": h, "teams": []}
    if season:
        today = clock.today()
        r = client.put("/api/org/season", headers=h, json={"starts_on": (today - timedelta(days=3)).isoformat(),
                                                           "ends_on": (today + timedelta(days=96)).isoformat()})
        assert r.status_code == 200, r.text
    for t in teams:
        team = client.post("/api/teams", headers=h, json={"name": t}).json()
        p["teams"].append(team["id"])
        if rosters:
            n = len(p["teams"])
            add_roster(client, p, team["id"], ROSTER.replace("Reed", f"Reed{n}").replace("Cole", f"Cole{n}"))
    return p


def add_roster(client, p, team_id, content=ROSTER):
    r = client.post("/api/coach/roster/import", headers=p["h"], json={"content": content, "team_id": team_id})
    assert r.status_code == 201, r.text


def confirm(client, p):
    return client.post("/api/org/enrollment/confirm", headers=p["h"])


def operator(email="matt@example.com"):
    made = master_mod.add(conn(), "Matt Kallberg")
    if email:
        enrollment.set_alert_email(conn(), made["id"], email)
    return made


def outbox():
    return conn().execute("SELECT to_email, subject, text_body, html_body, dedupe_key FROM email_outbox "
                          "WHERE dedupe_key LIKE 'operator_invoice:%' ORDER BY id").fetchall()


def confirm_yesterday(client, p):
    """Confirmed before today: today's instant email has already been and gone, so the morning reminder lists it."""
    assert confirm(client, p).status_code == 200
    when = (clock.now_utc() - timedelta(days=1)).isoformat(timespec="seconds")
    conn().execute("UPDATE organizations SET teams_confirmed_at = ? WHERE id = ?", (when, p["org"]))
    conn().commit()


def instant():
    return conn().execute("SELECT to_email, subject, text_body, html_body, status FROM email_outbox "
                          "WHERE dedupe_key LIKE 'operator_confirmed:%' ORDER BY id").fetchall()


def morning(hour=9, days=0):
    local = datetime.combine(clock.today() + timedelta(days=days), datetime.min.time()).replace(
        hour=hour, tzinfo=clock.zone())
    return local.astimezone(timezone.utc)


class TestTheDirectorConfirms:
    def test_the_card_lists_every_team_with_its_players(self, client):
        p = program(client, teams=("2031 Red", "2030 Blue"))
        st = client.get("/api/org/enrollment", headers=p["h"]).json()
        assert [(t["name"], t["players"]) for t in st["teams"]] == [("2030 Blue", 2), ("2031 Red", 2)]
        assert st["players"] == 4 and st["can_confirm"] and not st["confirmed"]

    def test_confirming_is_kept(self, client):
        p = program(client)
        r = confirm(client, p)
        assert r.status_code == 200 and r.json()["confirmed"] and r.json()["confirmed_at"]
        assert client.get("/api/org/enrollment", headers=p["h"]).json()["confirmed"]

    def test_a_team_with_no_players_cannot_be_confirmed(self, client):
        p = program(client, teams=("2031 Red",))
        client.post("/api/teams", headers=p["h"], json={"name": "2029 Gold"})
        st = client.get("/api/org/enrollment", headers=p["h"]).json()
        assert not st["can_confirm"] and "2029 Gold" in st["blockers"][0]
        r = confirm(client, p)
        assert r.status_code == 409 and "2029 Gold" in r.json()["detail"]

    def test_no_teams_or_no_season_cannot_be_confirmed(self, client):
        p = program(client, teams=())
        assert confirm(client, p).status_code == 409
        q = program(client, name="No Dates", season=False, teams=("A",), rosters=False)
        assert "season" in client.get("/api/org/enrollment", headers=q["h"]).json()["blockers"][0]

    def test_a_coach_may_not_confirm(self, client):
        p = program(client)
        tok = api_module._store.create_user(p["org"], "coach", "Casey Coach")["token"]
        assert client.post("/api/org/enrollment/confirm", headers={"Authorization": f"Bearer {tok}"}).status_code == 403

    def test_a_new_team_afterwards_undoes_it_and_says_so(self, client):
        p = program(client)
        confirm(client, p)
        client.post("/api/teams", headers=p["h"], json={"name": "2029 Gold"})
        st = client.get("/api/org/enrollment", headers=p["h"]).json()
        assert not st["confirmed"] and st["added_since"] == ["2029 Gold"]

    def test_deleting_a_team_does_not_undo_it(self, client):
        p = program(client, teams=("2031 Red", "2030 Blue"))
        confirm(client, p)
        conn().execute("DELETE FROM team_members WHERE team_id = ?", (p["teams"][1],))
        conn().execute("DELETE FROM teams WHERE id = ?", (p["teams"][1],))
        conn().commit()
        assert client.get("/api/org/enrollment", headers=p["h"]).json()["confirmed"]

    def test_more_teams_to_add_takes_it_back(self, client):
        p = program(client)
        confirm(client, p)
        r = client.delete("/api/org/enrollment/confirm", headers=p["h"])
        assert r.status_code == 200 and not r.json()["confirmed"]


class TestTheMorningEmail:
    def test_nothing_until_a_director_confirms(self, client):
        program(client)
        operator()
        assert enrollment.daily(conn(), morning()) == {"queued": 0, "programs": 0}
        assert outbox() == []

    def test_once_confirmed_the_operator_is_emailed_with_a_link(self, client):
        p = program(client, teams=("2031 Red", "2030 Blue"))
        operator()
        confirm_yesterday(client, p)
        assert enrollment.daily(conn(), morning()) == {"queued": 1, "programs": 1}
        [m] = outbox()
        assert m["to_email"] == "matt@example.com"
        assert m["subject"] == "0FFDAYS: 1 program ready to invoice"
        assert "Riverside Lacrosse" in m["text_body"] and "Season invoice: 4 athletes on 2 teams" in m["text_body"]
        assert 'href="' in m["html_body"] and "/app/admin.html" in m["html_body"]

    def test_once_a_day_however_often_the_job_runs(self, client):
        p = program(client)
        operator()
        confirm_yesterday(client, p)
        for hour in (9, 10, 11, 17):
            enrollment.daily(conn(), morning(hour))
        assert len(outbox()) == 1
        enrollment.daily(conn(), morning(9, days=1))
        assert len(outbox()) == 2, "it reminds again the next morning while still not invoiced"

    def test_not_before_eight(self, client):
        p = program(client)
        operator()
        confirm_yesterday(client, p)
        assert enrollment.daily(conn(), morning(7))["queued"] == 0

    def test_only_operators_who_gave_an_address_and_never_anyone_else(self, client):
        p = program(client)
        operator(email="")
        operator(email="ops@example.com")
        gone = operator(email="old@example.com")
        master_mod.revoke(conn(), gone["id"])
        confirm_yesterday(client, p)
        enrollment.daily(conn(), morning())
        assert [m["to_email"] for m in outbox()] == ["ops@example.com"]

    def test_a_made_but_unsent_invoice_says_send_it_and_a_sent_one_stops_the_email(self, client):
        p = program(client)
        operator()
        confirm(client, p)
        now = datetime.now(timezone.utc).isoformat()
        cur = conn().execute("INSERT INTO org_invoices(org_id, kind, stripe_invoice_id, status, athletes, created_at) "
                             "VALUES (?, 'season', 'in_1', 'draft', 2, ?)", (p["org"], now))
        for (aid,) in conn().execute("SELECT id FROM users WHERE org_id = ? AND role = 'athlete'", (p["org"],)):
            conn().execute("INSERT INTO invoiced_athletes(invoice_id, athlete_id) VALUES (?, ?)", (cur.lastrowid, aid))
        conn().commit()
        assert [d["what"] for d in enrollment.due(conn())] == ["send"]
        conn().execute("UPDATE org_invoices SET status = 'sent'")
        conn().commit()
        assert enrollment.due(conn()) == []

    def test_players_added_after_the_invoice_are_a_catch_up(self, client):
        p = program(client)
        confirm(client, p)
        now = datetime.now(timezone.utc).isoformat()
        cur = conn().execute("INSERT INTO org_invoices(org_id, kind, stripe_invoice_id, status, athletes, created_at) "
                             "VALUES (?, 'season', 'in_1', 'sent', 2, ?)", (p["org"], now))
        for (aid,) in conn().execute("SELECT id FROM users WHERE org_id = ? AND role = 'athlete'", (p["org"],)):
            conn().execute("INSERT INTO invoiced_athletes(invoice_id, athlete_id) VALUES (?, ?)", (cur.lastrowid, aid))
        conn().commit()
        add_roster(client, p, p["teams"][0], "First Name,Last Name\nCy,Young\n")
        [d] = enrollment.due(conn())
        assert d["what"] == "catch_up" and d["catch_up_athletes"] == 1

    def test_test_programs_are_never_listed(self, client):
        p = program(client, name="UI health check 9")
        confirm(client, p)
        assert enrollment.due(conn()) == []


class TestTheEmailAtOnce:
    def test_confirming_emails_the_operator_straight_away(self, client):
        p = program(client, teams=("2031 Red", "2030 Blue"))
        operator()
        confirm(client, p)
        [m] = instant()
        assert m["to_email"] == "matt@example.com"
        assert m["subject"] == "0FFDAYS: Riverside Lacrosse confirmed every team, ready to invoice"
        assert "Season invoice: 4 athletes on 2 teams" in m["text_body"] and "/app/admin.html" in m["html_body"]
        assert m["status"] == "sent", "handed to the mail service at once, not left for the hourly run"

    def test_not_again_for_the_same_confirmation_but_again_after_a_reconfirm(self, client):
        p = program(client)
        operator()
        confirm(client, p)
        confirm(client, p)
        assert len(instant()) == 1
        client.delete("/api/org/enrollment/confirm", headers=p["h"])
        conn().execute("UPDATE organizations SET teams_confirmed_at = '' WHERE id = ?", (p["org"],))
        conn().commit()
        import time
        time.sleep(1.1)
        confirm(client, p)
        assert len(instant()) == 2

    def test_todays_confirmation_is_not_repeated_in_todays_reminder(self, client):
        p = program(client)
        operator()
        confirm(client, p)
        assert enrollment.daily(conn(), morning(23)) == {"queued": 0, "programs": 0}
        assert enrollment.daily(conn(), morning(9, days=1))["queued"] == 1

    def test_no_address_no_email_and_the_director_still_confirms(self, client):
        p = program(client)
        operator(email="")
        r = confirm(client, p)
        assert r.status_code == 200 and r.json()["confirmed"] and instant() == []


class TestTheOperatorPage:
    def test_the_operator_sets_where_the_email_goes(self, client):
        made = master_mod.add(conn(), "Matt Kallberg")
        h = {"Authorization": f"Bearer {made['key']}"}
        assert client.get("/api/admin/me", headers=h).json()["alert_email"] == ""
        assert client.put("/api/admin/me/alert-email", headers=h, json={"email": "nope"}).status_code == 400
        r = client.put("/api/admin/me/alert-email", headers=h, json={"email": "matt@example.com"})
        assert r.status_code == 200 and client.get("/api/admin/me", headers=h).json()["alert_email"] == "matt@example.com"

    def test_ready_to_invoice_and_the_customer_list_show_it(self, client):
        p = program(client)
        made = master_mod.add(conn(), "Matt Kallberg")
        h = {"Authorization": f"Bearer {made['key']}"}
        confirm(client, p)
        assert [x["name"] for x in client.get("/api/admin/ready-to-invoice", headers=h).json()["programs"]] == \
            ["Riverside Lacrosse"]
        row = next(x for x in client.get("/api/admin/crm", headers=h).json()["programs"] if x["org_id"] == p["org"])
        assert row["teams_confirmed"] and row["flags"][0]["key"] == "invoice"

    def test_a_director_cannot_reach_it(self, client):
        p = program(client)
        master_mod.add(conn(), "Matt Kallberg")
        for url in ("/api/admin/ready-to-invoice", "/api/admin/me"):
            assert client.get(url, headers=p["h"]).status_code == 401

    def test_the_hourly_job_runs_it_before_it_sends(self):
        job = (ROOT / "scripts" / "run_notifications.py").read_text(encoding="utf-8")
        assert job.index("enrollment.daily(") < job.index("stats = mailer.flush(conn)\n        if any")


class TestTheDashboard:
    def test_the_card_is_on_the_walkthrough_and_the_teams_tab(self):
        page = (ROOT / "offdays" / "web" / "static" / "coach.html").read_text(encoding="utf-8")
        assert 'id="enroll-card"' in page and "key: 'enroll', card: 'enroll-card'" in page
        assert "'enroll-card': 'teams'" in page
