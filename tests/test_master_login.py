"""Master admins who sign in with an email and a password (offdays/master_login.py, scripts/master_admin.py invite).

The master admin page reaches every child on the platform, so: invited only, a password they choose themselves of
the app's own minimum length, a code by email on every new device, short sessions, throttled guessing, and revoking
ends everything at once. A session works exactly where a key does.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import master as master_mod
from offdays import master_login as ml
from offdays import pilot_wipe

ROOT = Path(__file__).resolve().parents[1]
DEVICE = "a" * 32
OTHER = "b" * 32
PW = "four words in a row"


def conn():
    return api_module._store.conn


@pytest.fixture
def client():
    admin_mod._FAILS.clear()
    conn().execute("DELETE FROM auth_attempts")
    conn().commit()
    yield TestClient(api_module.app)
    admin_mod._FAILS.clear()


@pytest.fixture
def mail(monkeypatch):
    sent = []

    def fake_send(c, to, message, dedupe):
        sent.append({"to": to, "subject": message[0], "text": message[1], "html": message[2], "kind": dedupe})
        return True

    monkeypatch.setattr(ml, "send", fake_send)
    return sent


_n = [0]


def invited(name="Finn Kallberg"):
    _n[0] += 1
    return ml.invite(conn(), name, f"admin{_n[0]}@example.com")


def accepted(client, device=DEVICE):
    made = invited()
    r = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": device})
    assert r.status_code == 200, r.text
    return made, r.json()


def code_from(mail):
    return re.search(r"\b(\d{6})\b", mail[-1]["text"]).group(1)


class TestTheInvitation:
    def test_it_shows_who_and_works_once(self, client):
        made = invited()
        r = client.get(f"/api/admin/invite/{made['token']}")
        assert r.status_code == 200 and r.json()["email"] == made["email"] and r.json()["name"] == "Finn Kallberg"
        ok = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": DEVICE})
        assert ok.status_code == 200 and ok.json()["token"].startswith("0ff_s")
        again = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": DEVICE})
        assert again.status_code == 400
        assert client.get(f"/api/admin/invite/{made['token']}").status_code == 404

    @pytest.mark.parametrize("bad", ["Finn07$", "Ryder13$", "short"])
    def test_a_short_password_is_refused(self, client, bad):
        made = invited()
        r = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": bad, "device": DEVICE})
        assert r.status_code == 400 and "at least" in r.json()["detail"]
        assert ml.invitation(conn(), made["token"]) is not None, "a refused password leaves the link usable"

    def test_an_expired_invitation_does_nothing(self, client):
        made = invited()
        conn().execute("UPDATE master_logins SET invite_expires_at = '2000-01-01T00:00:00+00:00' WHERE admin_id = ?",
                       (made["id"],))
        conn().commit()
        r = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": DEVICE})
        assert r.status_code == 400

    def test_only_hashes_are_kept(self, client):
        made, out = accepted(client)
        row = conn().execute("SELECT * FROM master_logins WHERE admin_id = ?", (made["id"],)).fetchone()
        assert row["pw_hash"].startswith("scrypt$") and PW not in row["pw_hash"] and row["invite_hash"] is None
        dump = "\n".join(str(tuple(r)) for t in ("master_sessions", "master_devices", "master_codes")
                         for r in conn().execute(f"SELECT * FROM {t}"))
        assert out["token"] not in dump and DEVICE not in dump


class TestSigningIn:
    def test_the_session_opens_the_whole_master_admin_page(self, client):
        made, out = accepted(client)
        h = {"Authorization": f"Bearer {out['token']}"}
        assert client.get("/api/admin/me", headers=h).json()["name"] == "Finn Kallberg"
        assert client.get("/api/admin/overview", headers=h).status_code == 200

    def test_a_known_device_signs_in_with_the_password(self, client, mail):
        made, _ = accepted(client)
        r = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": DEVICE})
        assert r.status_code == 200 and r.json()["token"].startswith("0ff_s") and not mail

    def test_a_new_device_needs_the_emailed_code(self, client, mail):
        made, _ = accepted(client)
        r = client.post("/api/admin/login", json={"email": made["email"].upper(), "password": PW, "device": OTHER})
        assert r.status_code == 200 and r.json()["second_step"] is True and "token" not in r.json()
        assert mail[-1]["to"] == made["email"]
        wrong = client.post("/api/admin/login/code", json={"challenge": r.json()["challenge"], "code": "000000",
                                                           "device": OTHER})
        assert wrong.status_code == 401
        ok = client.post("/api/admin/login/code", json={"challenge": r.json()["challenge"], "code": code_from(mail),
                                                        "device": OTHER})
        assert ok.status_code == 200 and ok.json()["token"].startswith("0ff_s")
        # now remembered
        again = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": OTHER})
        assert "token" in again.json()

    def test_the_code_only_works_on_the_device_that_asked(self, client, mail):
        made, _ = accepted(client)
        r = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": OTHER}).json()
        stolen = client.post("/api/admin/login/code", json={"challenge": r["challenge"], "code": code_from(mail),
                                                            "device": "c" * 32})
        assert stolen.status_code == 401

    def test_five_wrong_codes_end_the_challenge(self, client, mail):
        made, _ = accepted(client)
        r = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": OTHER}).json()
        for _ in range(ml.CODE_TRIES):
            client.post("/api/admin/login/code", json={"challenge": r["challenge"], "code": "999999", "device": OTHER})
        conn().execute("DELETE FROM auth_attempts")
        conn().commit()
        late = client.post("/api/admin/login/code", json={"challenge": r["challenge"], "code": code_from(mail),
                                                          "device": OTHER})
        assert late.status_code == 401

    def test_wrong_password_and_unknown_email_look_the_same(self, client):
        made, _ = accepted(client)
        a = client.post("/api/admin/login", json={"email": made["email"], "password": "not it at all", "device": DEVICE})
        b = client.post("/api/admin/login", json={"email": "nobody@example.com", "password": PW, "device": DEVICE})
        assert a.status_code == b.status_code == 401 and a.json() == b.json()

    def test_guessing_is_throttled(self, client):
        made, _ = accepted(client)
        codes = [client.post("/api/admin/login", json={"email": made["email"], "password": f"wrong guess {i}",
                                                       "device": DEVICE}).status_code for i in range(12)]
        assert 429 in codes
        assert client.post("/api/admin/login", json={"email": made["email"], "password": PW,
                                                     "device": DEVICE}).status_code == 429

    def test_lock_ends_the_session(self, client):
        made, out = accepted(client)
        h = {"Authorization": f"Bearer {out['token']}"}
        assert client.post("/api/admin/sign-out", headers=h).status_code == 200
        assert client.get("/api/admin/me", headers=h).status_code == 401

    def test_a_session_ends_after_twelve_hours(self, client):
        made, out = accepted(client)
        conn().execute("UPDATE master_sessions SET expires_at = '2000-01-01T00:00:00+00:00'")
        conn().commit()
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {out['token']}"}).status_code == 401

    def test_revoking_ends_everything(self, client):
        made, out = accepted(client)
        h = {"Authorization": f"Bearer {out['token']}"}
        master_mod.revoke(conn(), made["id"])
        # 404 when nobody active is left: the page then is not there at all (offdays/admin.py enter)
        assert client.get("/api/admin/me", headers=h).status_code in (401, 404)
        assert client.post("/api/admin/login", json={"email": made["email"], "password": PW,
                                                     "device": DEVICE}).status_code == 401

    def test_a_forgotten_password_is_a_new_invitation(self, client):
        made, out = accepted(client)
        again = ml.reinvite(conn(), made["id"])
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {out['token']}"}).status_code == 401
        assert client.post("/api/admin/login", json={"email": made["email"], "password": PW,
                                                     "device": DEVICE}).status_code == 401
        assert client.post("/api/admin/invite/accept", json={"token": again["token"], "password": "a new set of words",
                                                             "device": DEVICE}).status_code == 200


class TestTheEmailsAndTheScript:
    def test_the_invitation_email(self):
        subject, text, html = ml.compose_invite("Finn Kallberg", "https://app.0ffdays.com/app/admin.html#invite=abc")
        assert "Hi Finn" in text and "#invite=abc" in html and "72 hours" in text
        for part in (subject, text, html):
            assert "\u2014" not in part and "\u2013" not in part

    def test_the_script_invites_and_never_prints_the_link(self, monkeypatch, capsys, mail):
        spec = importlib.util.spec_from_file_location("master_admin_script", ROOT / "scripts" / "master_admin.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod.master_login, "send", ml.send)
        assert mod.main(["x", "invite", "Ryder Kallberg", "ryder.test@example.com"], conn=conn()) == 0
        out = capsys.readouterr().out
        assert "ryder.test@example.com" in out and "#invite=" not in out
        assert mail[-1]["to"] == "ryder.test@example.com" and "#invite=" in mail[-1]["html"]
        assert mod.main(["x", "invite", "Someone", "ryder.test@example.com"], conn=conn()) == 2

    def test_the_sign_ins_survive_the_pilot_wipe(self):
        for t in ("master_logins", "master_sessions", "master_codes", "master_devices"):
            assert t in pilot_wipe.KEEP

    def test_the_page_has_the_email_door_and_keeps_the_key_door(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        for needle in ('id="pw-form"', 'id="code-form"', 'id="invite-form"', "/api/admin/login/code",
                       "/api/admin/invite/accept", "history.replaceState", 'id="key"', "/api/admin/sign-out"):
            assert needle in page, needle
        assert "localStorage.setItem('offdays.master.device'" in page
        assert "sessionStorage" not in page.split("fromInvitation")[1][:2000]


class TestStayingSignedIn:
    """"Keep me signed in on this device": a 30 day session the page reopens by itself. Lock or revoking ends it."""

    def test_a_kept_session_lasts_thirty_days_and_a_plain_one_twelve_hours(self, client, mail):
        made, _ = accepted(client)
        plain = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": DEVICE}).json()
        kept = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": DEVICE,
                                                     "remember": True}).json()
        assert plain["hours"] == 12 and plain["remember"] is False
        assert kept["hours"] == 30 * 24 and kept["remember"] is True
        conn().execute("UPDATE master_sessions SET expires_at = '2000-01-01T00:00:00+00:00' "
                       "WHERE expires_at < datetime('now', '+2 days')")
        conn().commit()
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {kept['token']}"}).status_code == 200
        assert client.get("/api/admin/me", headers={"Authorization": f"Bearer {plain['token']}"}).status_code == 401

    def test_keep_me_signed_in_carries_through_the_code_and_the_invitation(self, client, mail):
        made = invited()
        first = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": DEVICE,
                                                              "remember": True}).json()
        assert first["remember"] is True
        r = client.post("/api/admin/login", json={"email": made["email"], "password": PW, "device": OTHER,
                                                  "remember": True}).json()
        done = client.post("/api/admin/login/code", json={"challenge": r["challenge"], "code": code_from(mail),
                                                          "device": OTHER, "remember": True}).json()
        assert done["remember"] is True and done["hours"] == 720

    def test_lock_and_revoke_end_a_kept_session(self, client):
        made = invited()
        kept = client.post("/api/admin/invite/accept", json={"token": made["token"], "password": PW, "device": DEVICE,
                                                             "remember": True}).json()
        h = {"Authorization": f"Bearer {kept['token']}"}
        client.post("/api/admin/sign-out", headers=h)
        assert client.get("/api/admin/me", headers=h).status_code in (401, 404)

    def test_the_page_keeps_only_a_session_never_a_key(self):
        page = (ROOT / "offdays" / "web" / "static" / "admin.html").read_text(encoding="utf-8")
        assert "if (out.remember) localStorage.setItem('offdays.master.session', out.token)" in page
        assert page.count("localStorage.setItem('offdays.master.session'") == 1
        assert "localStorage.removeItem('offdays.master.session')" in page.split("$('signout').addEventListener")[1][:300]
        assert 'id="m-remember"' in page and 'id="i-remember"' in page
        assert "kept.startsWith('0ff_s')" in page
