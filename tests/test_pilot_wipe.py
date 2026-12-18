"""The pilot wipe: every program and person gone, the platform and the operator untouched, and the app still works."""
from __future__ import annotations

import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import clock
from offdays import enrollment
from offdays import master as master_mod
from offdays import pilot_wipe

ROOT = Path(__file__).resolve().parent.parent
ROSTER = ("First Name,Last Name,Birth Year,Jersey,Parent Name,Parent Email\n"
          "Ava,Reed,2013,7,Pat Reed,pat.reed@example.com\n"
          "Ben,Cole,2013,12,Sam Cole,sam.cole@example.com\n")
WIRE = {"beneficiary_name": "K6 Labs LLC", "beneficiary_address": "100 Main St\nNashville TN 37201",
        "bank_name": "Example Bank", "routing_number": "021000021", "account_number": "123456789012",
        "verify_phone": "615 555 0100", "due_days": 30}


@pytest.fixture
def client():
    admin_mod._FAILS.clear()
    yield TestClient(api_module.app)
    admin_mod._FAILS.clear()


def conn():
    return api_module._store.conn


def program(client, name="Nashville Dogs", email="director@dogs.example"):
    made = client.post("/api/orgs", json={"name": name, "sport": "lacrosse", "accept_terms": True,
                                          "director_name": "Dana Director"}).json()
    h = {"Authorization": f"Bearer {made['director']['token']}"}
    today = clock.today()
    client.put("/api/org/season", headers=h, json={"starts_on": today.isoformat(),
                                                   "ends_on": (today + timedelta(days=40)).isoformat()})
    team = client.post("/api/teams", headers=h, json={"name": "2031 Red"}).json()
    r = client.post("/api/coach/roster/import", headers=h, json={"content": ROSTER, "team_id": team["id"]})
    assert r.status_code == 201, r.text
    conn().execute("UPDATE users SET email = ? WHERE org_id = ? AND role = 'director'", (email, made["org_id"]))
    conn().commit()
    return {"org": made["org_id"], "h": h}


def operator(client):
    made = master_mod.add(conn(), "Matt Kallberg")
    enrollment.set_alert_email(conn(), made["id"], "mkallberg@k6-labs.com")
    h = {"Authorization": f"Bearer {made['key']}"}
    assert client.put("/api/admin/wire", headers=h, json=WIRE).status_code == 200
    return h


def pilot(client, tmp_path):
    """A pilot as it stands: programs, people, an invoice, CRM notes, a badge file, platform rows."""
    h = operator(client)
    dogs = program(client)
    program(client, "UI health 123", "ui@health.example")
    assert client.post("/api/org/enrollment/confirm", headers=dogs["h"]).status_code == 200
    client.post(f"/api/admin/crm/programs/{dogs['org']}/notes", headers=h, json={"body": "Called Dana"})
    conn().execute("INSERT INTO video_suggestions(video_id, title, channel, seconds, min_age, concept, reason, "
                   "found_at) VALUES ('abc', 'Dodging', 'Chan', 60, 10, 'dodge', 'good', '2026-12-01')")
    conn().execute("INSERT INTO email_suppressions(email, reason, created_at) VALUES ('gone@example.com', 'bounce', "
                   "'2026-12-01')")
    conn().execute("INSERT INTO meta(key, value) VALUES ('iq_shelf:1', 'x')")
    conn().commit()
    up = tmp_path / "uploads"
    up.mkdir()
    (up / f"org-{dogs['org']}.webp").write_bytes(b"RIFF")
    (up / "keep-me.txt").write_text("not a badge")
    return {"h": h, "dogs": dogs, "uploads": up}


def test_every_table_is_decided():
    c = conn()
    assert pilot_wipe.unclassified(c) == []
    assert not (pilot_wipe.KEEP & pilot_wipe.WIPE)
    assert set(pilot_wipe.tables(c)) == pilot_wipe.KEEP | pilot_wipe.WIPE, "a table named that no longer exists"


class TestTheWipe:
    def test_everyone_goes_and_the_platform_stays(self, client, tmp_path):
        p = pilot(client, tmp_path)
        before = pilot_wipe.preview(conn())
        assert before["programs"] == 2 and before["people"]["players"] == 4 and before["people"]["parents"] >= 0
        assert before["wipe"]["org_invoices"] == 1 and before["wipe"]["crm_notes"] == 1

        r = pilot_wipe.wipe(conn(), p["uploads"])
        assert r["integrity"] == "ok"
        for t in pilot_wipe.WIPE:
            assert conn().execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] == 0, t
        assert conn().execute("SELECT COUNT(*) FROM video_suggestions").fetchone()[0] == 1
        assert conn().execute("SELECT COUNT(*) FROM email_suppressions").fetchone()[0] == 1
        assert conn().execute("SELECT COUNT(*) FROM meta WHERE key LIKE 'iq_shelf:%'").fetchone()[0] == 0
        assert conn().execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone() is not None
        assert conn().execute("PRAGMA foreign_key_check").fetchall() == []
        assert sorted(f.name for f in p["uploads"].iterdir()) == ["keep-me.txt"]
        assert r["badge_files_removed"] == [f"org-{p['dogs']['org']}.webp"]

        # The operator still gets in, with the alert email and wire instructions as they were; the CRM is empty.
        me = client.get("/api/admin/me", headers=p["h"]).json()
        assert me["alert_email"] == "mkallberg@k6-labs.com"
        assert client.get("/api/admin/wire", headers=p["h"]).json()["complete"]
        crm = client.get("/api/admin/crm", headers=p["h"]).json()
        assert crm["programs"] == [] and crm["totals"]["programs"] == 0
        assert client.get("/api/admin/ready-to-invoice", headers=p["h"]).status_code == 200

        # A pilot phone still signed in is simply signed out.
        assert client.get("/api/org/enrollment", headers=p["dogs"]["h"]).status_code == 401

    def test_the_app_works_for_the_first_real_customer_afterwards(self, client, tmp_path):
        p = pilot(client, tmp_path)
        old_tokens = [p["dogs"]["h"]]
        pilot_wipe.wipe(conn(), p["uploads"])
        new = program(client, "First Customer LC", "first@customer.example")
        # The new program may get an old id; a pilot phone's token must still open nothing.
        for h in old_tokens:
            assert client.get("/api/org/enrollment", headers=h).status_code == 401
        assert client.post("/api/org/enrollment/confirm", headers=new["h"]).status_code == 200
        [inv] = conn().execute("SELECT number, email FROM org_invoices").fetchall()
        assert inv["number"].endswith("-0001") and inv["email"] == "first@customer.example"
        crm = client.get("/api/admin/crm", headers=p["h"]).json()
        assert [x["name"] for x in crm["programs"]] == ["First Customer LC"]
        assert conn().execute("SELECT COUNT(*) FROM clips WHERE org_id = ?", (new["org"],)).fetchone()[0] >= 0

    def test_it_runs_once(self, client, tmp_path):
        p = pilot(client, tmp_path)
        pilot_wipe.wipe(conn(), p["uploads"])
        program(client, "First Customer LC", "first@customer.example")
        with pytest.raises(pilot_wipe.WipeError, match="already wiped"):
            pilot_wipe.wipe(conn(), p["uploads"])
        assert conn().execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 1

    def test_a_table_nobody_decided_about_stops_it(self, client, tmp_path):
        p = pilot(client, tmp_path)
        conn().execute("CREATE TABLE brand_new (id INTEGER PRIMARY KEY)")
        conn().commit()
        try:
            with pytest.raises(pilot_wipe.WipeError, match="brand_new"):
                pilot_wipe.wipe(conn(), p["uploads"])
            assert conn().execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 2
        finally:
            conn().execute("DROP TABLE brand_new")
            conn().commit()

    def test_a_failed_check_rolls_everything_back(self, client, tmp_path, monkeypatch):
        p = pilot(client, tmp_path)
        # Keep users but empty what they hang off: the foreign key check must refuse and change nothing.
        monkeypatch.setattr(pilot_wipe, "KEEP", pilot_wipe.KEEP | {"users"})
        monkeypatch.setattr(pilot_wipe, "WIPE", pilot_wipe.WIPE - {"users"})
        users = conn().execute("SELECT COUNT(*) FROM users").fetchone()[0]
        with pytest.raises(pilot_wipe.WipeError, match="checks failed"):
            pilot_wipe.wipe(conn(), p["uploads"])
        assert conn().execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 2
        assert conn().execute("SELECT COUNT(*) FROM users").fetchone()[0] == users
        assert pilot_wipe.done_at(conn()) == ""
        assert (p["uploads"] / f"org-{p['dogs']['org']}.webp").exists()


class TestTheScript:
    def run(self, db, *args):
        return subprocess.run([sys.executable, "scripts/wipe_pilot.py", "--db", str(db), *args], cwd=ROOT,
                              capture_output=True, text=True, timeout=120)

    def make_db(self, client, tmp_path):
        pilot(client, tmp_path)
        conn().commit()
        db = tmp_path / "copy.db"
        conn().execute(f"VACUUM INTO '{db.as_posix()}'")
        return db

    def test_on_another_day_it_does_nothing(self, client, tmp_path):
        db = self.make_db(client, tmp_path)
        r = self.run(db, "--on", "1999-01-01", "--go")
        assert r.returncode == 0 and "nothing to do" in r.stdout
        import sqlite3
        assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 2

    def test_preview_changes_nothing_then_go_wipes(self, client, tmp_path):
        import sqlite3
        db = self.make_db(client, tmp_path)
        r = self.run(db)
        assert r.returncode == 0 and '"programs": 2' in r.stdout
        assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 2
        r = self.run(db, "--go")
        assert r.returncode == 0, r.stdout + r.stderr
        c = sqlite3.connect(db)
        assert c.execute("SELECT COUNT(*) FROM organizations").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM master_admins").fetchone()[0] == 1
        assert "already wiped" in self.run(db, "--go").stdout


def test_it_is_scheduled_for_new_years_once():
    cron = (ROOT / "infra" / "crontab.offdays").read_text()
    block = cron.split("# BEGIN offdays")[1].split("# END offdays")[0]
    wipe = [l for l in block.splitlines() if "wipe_pilot.py" in l and not l.startswith("#")]
    go = [l for l in wipe if "--go" in l]
    assert len(go) == 1 and go[0].startswith("30 6 1 1 * ") and "--on 2027-01-01" in go[0]
    assert "backup.sh" in go[0] and go[0].index("backup.sh") < go[0].index("wipe_pilot.py") and "&&" in go[0]
    assert any(l.startswith("0 15 30 12 * ") and "--email" in l and "--go" not in l for l in wipe)
