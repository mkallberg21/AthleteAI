"""A director confirms every team: the season invoice is made, kept under the program and emailed with wire details."""
from __future__ import annotations

import io
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

import offdays.api as api_module
from offdays import admin as admin_mod
from offdays import billing
from offdays import clock
from offdays import enrollment
from offdays import mailer
from offdays import master as master_mod
from offdays import wire_invoice

ROSTER = ("First Name,Last Name,Birth Year,Jersey,Parent Name,Parent Email\n"
          "Ava,Reed,2013,7,Pat Reed,pat.reed@example.com\n"
          "Ben,Cole,2013,12,Sam Cole,sam.cole@example.com\n")
WIRE = {"beneficiary_name": "K6 Labs LLC", "beneficiary_address": "100 Main St\nNashville TN 37201",
        "bank_name": "Example Bank", "bank_address": "1 Bank Plaza, Nashville TN", "routing_number": "021000021",
        "account_number": "123456789012", "swift": "", "verify_phone": "615 555 0100", "due_days": 30}


@pytest.fixture
def client():
    admin_mod._FAILS.clear()
    yield TestClient(api_module.app)
    admin_mod._FAILS.clear()


def conn():
    return api_module._store.conn


def program(client, name="Riverside Lacrosse", director_email="dana@riverside.example"):
    made = client.post("/api/orgs", json={"name": name, "sport": "lacrosse", "accept_terms": True,
                                          "director_name": "Dana Director"}).json()
    h = {"Authorization": f"Bearer {made['director']['token']}"}
    today = clock.today()
    client.put("/api/org/season", headers=h, json={"starts_on": today.isoformat(),
                                                   "ends_on": (today + timedelta(days=99)).isoformat()})
    team = client.post("/api/teams", headers=h, json={"name": "2031 Red"}).json()
    r = client.post("/api/coach/roster/import", headers=h, json={"content": ROSTER, "team_id": team["id"]})
    assert r.status_code == 201, r.text
    conn().execute("UPDATE users SET email = ? WHERE org_id = ? AND role = 'director'", (director_email, made["org_id"]))
    conn().commit()
    return {"org": made["org_id"], "h": h, "team": team["id"]}


def operator():
    made = master_mod.add(conn(), "Matt Kallberg")
    enrollment.set_alert_email(conn(), made["id"], "mkallberg@k6-labs.com")
    return {"Authorization": f"Bearer {made['key']}"}


def mail(where=""):
    return conn().execute("SELECT to_email, subject, text_body, html_body, attachment, status, reply_to FROM email_outbox "
                          + (f"WHERE {where} " if where else "") + "ORDER BY id").fetchall()


def invoices(org):
    return conn().execute("SELECT * FROM org_invoices WHERE org_id = ?", (org,)).fetchall()


def text_of(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


class TestTheWireInstructions:
    def test_a_routing_number_that_fails_the_checksum_is_refused(self, client):
        h = operator()
        r = client.put("/api/admin/wire", headers=h, json={**WIRE, "routing_number": "021000022"})
        assert r.status_code == 400 and "routing number" in r.json()["detail"]

    def test_the_account_number_never_comes_back_and_blank_keeps_it(self, client):
        h = operator()
        r = client.put("/api/admin/wire", headers=h, json=WIRE)
        assert r.status_code == 200 and r.json()["complete"]
        got = client.get("/api/admin/wire", headers=h).json()
        assert "account_number" not in got and got["account_last4"] == "9012"
        client.put("/api/admin/wire", headers=h, json={**WIRE, "account_number": "", "bank_name": "New Bank"})
        assert wire_invoice.settings(conn())["account_number"] == "123456789012"

    def test_a_director_cannot_read_or_change_them(self, client):
        p = program(client)
        operator()
        assert client.get("/api/admin/wire", headers=p["h"]).status_code == 401
        assert client.put("/api/admin/wire", headers=p["h"], json=WIRE).status_code == 401


class TestConfirmingSendsTheInvoice:
    def setup_wire(self, client):
        h = operator()
        assert client.put("/api/admin/wire", headers=h, json=WIRE).status_code == 200
        return h

    def test_the_invoice_is_made_kept_and_emailed_to_the_director_with_a_copy_to_the_operator(self, client):
        h = self.setup_wire(client)
        p = program(client)
        assert client.post("/api/org/enrollment/confirm", headers=p["h"]).status_code == 200
        [inv] = invoices(p["org"])
        year = clock.today().year
        assert inv["number"] == f"OFD-{year}-0001" and inv["method"] == "wire" and inv["status"] == "sent"
        assert inv["athletes"] == 2 and inv["days"] == 100 and inv["email"] == "dana@riverside.example"
        assert inv["due_on"] == (clock.today() + timedelta(days=30)).isoformat()
        rate = billing.get_plan("club_roster").per_athlete_day_cents
        assert inv["amount_cents"] == 2 * 100 * rate

        pdf = wire_invoice.document(conn(), inv["id"])["pdf"]
        assert pdf.startswith(b"%PDF")
        words = text_of(pdf)
        for needle in ("INVOICE", f"OFD-{year}-0001", "Riverside Lacrosse", "Dana Director", "K6 Labs LLC",
                       "021000021", "123456789012", "call 615 555 0100", "never change wire instructions by email"):
            assert needle in words, needle

        to_director = mail("to_email = 'dana@riverside.example'")
        assert len(to_director) == 1
        m = to_director[0]
        assert m["attachment"] == f"invoice:{inv['id']}" and m["status"] == "sent"
        assert m["reply_to"] == "mkallberg@k6-labs.com"
        assert "123456789012" not in m["text_body"] + m["html_body"], "bank details only on the invoice, not the email"
        assert "021000021" not in m["text_body"] + m["html_body"]
        copies = mail("to_email = 'mkallberg@k6-labs.com' AND attachment <> ''")
        assert len(copies) == 1 and copies[0]["subject"].startswith("Copy: ")
        [told] = mail("to_email = 'mkallberg@k6-labs.com' AND attachment = ''")
        assert told["subject"] == f"0FFDAYS: Riverside Lacrosse confirmed every team, invoice OFD-{year}-0001 sent"
        assert "dana@riverside.example" in told["text_body"]

    def test_the_attachment_goes_out_with_the_email(self, client, monkeypatch):
        self.setup_wire(client)
        p = program(client)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        [row] = conn().execute("SELECT * FROM email_outbox WHERE to_email = 'dana@riverside.example'").fetchall()
        [(name, mime, data)] = mailer._attachments(conn(), row)
        assert name.endswith(".pdf") and mime == "application/pdf" and data.startswith(b"%PDF")

    def test_it_is_kept_under_the_program_on_the_customer_list(self, client):
        h = self.setup_wire(client)
        p = program(client)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        d = client.get(f"/api/admin/crm/programs/{p['org']}", headers=h).json()
        [inv] = d["invoices"]
        assert inv["has_pdf"] and inv["method"] == "wire" and inv["status"] == "sent"
        assert any(e["what"].startswith("Invoice sent") for e in d["timeline"])
        r = client.get(f"/api/admin/invoices/{inv['id']}/pdf", headers=h)
        assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["content-type"] == "application/pdf"
        assert client.get(f"/api/admin/invoices/{inv['id']}/pdf", headers=p["h"]).status_code == 401

    def test_confirming_again_never_invoices_twice(self, client):
        self.setup_wire(client)
        p = program(client)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        client.delete("/api/org/enrollment/confirm", headers=p["h"])
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        assert len(invoices(p["org"])) == 1
        assert len(mail("to_email = 'dana@riverside.example'")) == 1
        again = wire_invoice.issue_season(conn(), p["org"])
        assert again == {"issued": False, "why": "this program already has a season invoice"}
        assert len(invoices(p["org"])) == 1

    def test_numbers_count_up_across_programs(self, client):
        self.setup_wire(client)
        a, b = program(client, "A Club", "a@a.example"), program(client, "B Club", "b@b.example")
        for p in (a, b):
            client.post("/api/org/enrollment/confirm", headers=p["h"])
        year = clock.today().year
        assert [invoices(a["org"])[0]["number"], invoices(b["org"])[0]["number"]] == [f"OFD-{year}-0001",
                                                                                        f"OFD-{year}-0002"]

    def test_wire_invoices_are_marked_paid_voided_and_resent_without_stripe(self, client, monkeypatch):
        monkeypatch.delenv("OFFDAYS_STRIPE_SECRET_KEY", raising=False)
        h = self.setup_wire(client)
        p = program(client)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        [inv] = invoices(p["org"])
        r = client.post(f"/api/admin/invoices/{inv['id']}/send", headers=h)
        assert r.status_code == 200 and r.json()["resent_to"] == "dana@riverside.example"
        assert len(mail("to_email = 'dana@riverside.example'")) == 2
        assert client.post(f"/api/admin/invoices/{inv['id']}/mark-paid", headers=h, json={"note": "wire in"}).status_code == 200
        assert invoices(p["org"])[0]["status"] == "paid"

    def test_unpaid_past_the_due_day_shows_overdue(self, client):
        self.setup_wire(client)
        p = program(client)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        assert wire_invoice.mark_overdue(conn(), clock.today() + timedelta(days=30)) == 0
        assert wire_invoice.mark_overdue(conn(), clock.today() + timedelta(days=31)) == 1
        assert invoices(p["org"])[0]["status"] == "overdue"


class TestWhenItCannotBeSent:
    def test_no_wire_instructions_no_invoice_and_the_operator_is_told(self, client):
        operator()
        p = program(client)
        assert client.post("/api/org/enrollment/confirm", headers=p["h"]).status_code == 200
        assert invoices(p["org"]) == [] and mail("to_email = 'dana@riverside.example'") == []
        [told] = mail("to_email = 'mkallberg@k6-labs.com'")
        assert "No invoice was sent: the wire instructions are not set up" in told["text_body"]

    def test_no_director_email_no_invoice(self, client):
        h = operator()
        client.put("/api/admin/wire", headers=h, json=WIRE)
        p = program(client, director_email=None)
        client.post("/api/org/enrollment/confirm", headers=p["h"])
        assert invoices(p["org"]) == []
        [told] = mail("to_email = 'mkallberg@k6-labs.com'")
        assert "the director has no email address on file" in told["text_body"]

    def test_a_broken_invoice_never_breaks_the_directors_confirmation(self, client, monkeypatch):
        h = operator()
        client.put("/api/admin/wire", headers=h, json=WIRE)
        p = program(client)
        monkeypatch.setattr(wire_invoice, "render", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        r = client.post("/api/org/enrollment/confirm", headers=p["h"])
        assert r.status_code == 200 and r.json()["confirmed"]
        assert invoices(p["org"]) == []
