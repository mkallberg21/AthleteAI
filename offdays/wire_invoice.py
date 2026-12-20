"""Season invoices paid by wire: made, stored and emailed the moment a director confirms every team.

The operator's Stripe invoices (admin.py) need a button press and a Stripe account. A program that pays by wire does
not need either, so when a director confirms every team they are enrolling (enrollment.py), this module:

1. makes the season invoice from the confirmed rosters (athletes x season days x the per athlete per day rate);
2. writes it as a PDF and keeps that PDF, unchanged, under the program (the operator's customer list shows it);
3. emails it to the program's director, with a copy to the operator.

Rules:

* **Nothing goes out until the operator has entered the wire instructions** on the admin page. Until then a
  confirmation only emails the operator, who invoices by hand as before.
* **One season invoice per program.** A second confirmation (after a team was added, say) does not invoice again;
  players added later are a catch-up invoice on the Money tab.
* **Wire fraud.** The email body carries no bank details: they are only on the attached invoice. Both say to call
  the operator's number before sending a wire and that the instructions are never changed by email.
* **Kept as sent.** The PDF stored is the one that was emailed. Changing the wire instructions later does not
  change an invoice already sent.
* The director is the only person outside the operator who gets anything here. Never a coach or parent.
"""
from __future__ import annotations

import base64
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from html import escape
from typing import Any

from . import billing as billing_mod
from . import clock
from . import mailer

logger = logging.getLogger(__name__)

PREFIX = "invoice:"
MIME = "application/pdf"
FIELDS = ("beneficiary_name", "beneficiary_address", "bank_name", "bank_address", "routing_number",
          "account_number", "swift", "verify_phone", "due_days")
REQUIRED = ("beneficiary_name", "beneficiary_address", "bank_name", "routing_number", "account_number",
            "verify_phone")


class WireError(Exception):
    """Instructions that cannot be saved; the message says why."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------- the settings
def settings(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM wire_settings WHERE id = 1").fetchone()
    out: dict[str, Any] = {k: "" for k in FIELDS}
    out["due_days"] = 30
    if row is not None:
        for k in FIELDS:
            out[k] = row[k]
    return out


def missing(conn: sqlite3.Connection) -> list[str]:
    s = settings(conn)
    return [k for k in REQUIRED if not str(s[k]).strip()]


def public(conn: sqlite3.Connection) -> dict[str, Any]:
    """For the admin page: everything but the full account number, which only goes on invoices."""
    s = settings(conn)
    acct = str(s.pop("account_number") or "")
    return {**s, "account_last4": acct[-4:] if acct else "", "complete": not missing(conn)}


def aba_ok(routing: str) -> bool:
    """A US routing number: nine digits that pass the ABA checksum. Catches a typo before money goes astray."""
    if not re.fullmatch(r"\d{9}", routing or ""):
        return False
    d = [int(c) for c in routing]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def save(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    """Save the wire instructions. A blank account number keeps the one on file."""
    cur = settings(conn)
    new = {k: (str(data.get(k, cur[k]) or "").strip() if k != "due_days" else data.get(k, cur[k])) for k in FIELDS}
    if not new["account_number"]:
        new["account_number"] = cur["account_number"]
    new["routing_number"] = re.sub(r"\s", "", new["routing_number"])
    new["account_number"] = re.sub(r"\s", "", new["account_number"])
    if new["routing_number"] and not aba_ok(new["routing_number"]):
        raise WireError("That routing number is not a valid nine digit ABA number. Check it against your bank.")
    if new["account_number"] and not re.fullmatch(r"[0-9A-Za-z]{4,34}", new["account_number"]):
        raise WireError("The account number should be 4 to 34 letters or digits.")
    try:
        new["due_days"] = int(new["due_days"] or 30)
    except (TypeError, ValueError):
        raise WireError("Days to pay should be a number.") from None
    if not 1 <= new["due_days"] <= 120:
        raise WireError("Days to pay should be between 1 and 120.")
    for k in FIELDS:
        if k != "due_days" and not str(new[k]).isascii():
            raise WireError("Use plain letters and digits; the invoice is printed in a standard font.")
    conn.execute(
        "INSERT INTO wire_settings(id, beneficiary_name, beneficiary_address, bank_name, bank_address, routing_number, "
        "account_number, swift, verify_phone, due_days, updated_at) VALUES (1,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET beneficiary_name = excluded.beneficiary_name, "
        "beneficiary_address = excluded.beneficiary_address, bank_name = excluded.bank_name, "
        "bank_address = excluded.bank_address, routing_number = excluded.routing_number, "
        "account_number = excluded.account_number, swift = excluded.swift, verify_phone = excluded.verify_phone, "
        "due_days = excluded.due_days, updated_at = excluded.updated_at",
        tuple(new[k] for k in FIELDS) + (_now(),))
    conn.commit()
    return public(conn)


# ---------------------------------------------------------------- the PDF
def _pdf_text(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf(ops: list[tuple]) -> bytes:
    """A one page Letter PDF from ("t", x, y, size, bold, text) and ("l", x1, y1, x2, y2) operations.

    Hand made because the app carries no PDF drawing library; two standard fonts need no embedding.
    """
    stream = []
    for op in ops:
        if op[0] == "t":
            _, x, y, size, bold, text = op
            stream.append(f"BT /{'F2' if bold else 'F1'} {size} Tf {x} {y} Td ({_pdf_text(text)}) Tj ET")
        else:
            _, x1, y1, x2, y2 = op
            stream.append(f"0.8 G 0.75 w {x1} {y1} m {x2} {y2} l S")
    content = "\n".join(stream).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _money(cents: int) -> str:
    return f"${int(cents) / 100:,.2f}"


def _long(d: date) -> str:
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def render(inv: dict[str, Any], wire: dict[str, Any]) -> bytes:
    ops: list[tuple] = []
    y = 740

    def t(x, size, text, bold=False):
        ops.append(("t", x, y, size, bold, text))

    t(54, 24, "INVOICE", True)
    t(400, 10, f"Invoice {inv['number']}", True)
    y -= 16
    t(400, 10, f"Issued {_long(inv['issued_on'])}")
    y -= 14
    t(400, 10, f"Due {_long(inv['due_on'])}", True)
    y -= 34
    t(54, 9, "FROM", True)
    t(320, 9, "BILL TO", True)
    y -= 14
    left = [wire["beneficiary_name"], *wire["beneficiary_address"].splitlines()]
    if inv.get("reply_to"):
        left.append(inv["reply_to"])
    right = [inv["program"], inv["director"], inv["director_email"]]
    for i in range(max(len(left), len(right))):
        if i < len(left):
            t(54, 10, left[i], i == 0)
        if i < len(right) and right[i]:
            t(320, 10, right[i], i == 0)
        y -= 14
    y -= 20
    ops.append(("l", 54, y + 12, 558, y + 12))
    t(54, 9, "DESCRIPTION", True)
    t(470, 9, "AMOUNT", True)
    y -= 20
    t(54, 10, f"0FFDAYS season, {_long(inv['starts'])} to {_long(inv['ends'])}")
    t(470, 10, _money(inv["amount_cents"]))
    y -= 14
    t(54, 9, f"{inv['athletes']} athletes x {inv['days']} days at {_money(inv['rate_cents'])} per athlete per day")
    y -= 14
    t(54, 9, f"{inv['teams']} team{'s' if inv['teams'] != 1 else ''}: {inv['team_names']}"[:110])
    y -= 22
    ops.append(("l", 54, y + 12, 558, y + 12))
    t(380, 12, "Total due", True)
    t(470, 12, _money(inv["amount_cents"]), True)
    y -= 44
    t(54, 12, "Pay by wire transfer", True)
    y -= 18
    rows = [("Beneficiary", wire["beneficiary_name"]),
            ("Beneficiary address", ", ".join(wire["beneficiary_address"].splitlines())),
            ("Bank", wire["bank_name"])]
    if wire["bank_address"]:
        rows.append(("Bank address", ", ".join(wire["bank_address"].splitlines())))
    rows += [("Routing number (ABA)", wire["routing_number"]), ("Account number", wire["account_number"])]
    if wire["swift"]:
        rows.append(("SWIFT", wire["swift"]))
    rows.append(("Reference", f"{inv['number']}, {inv['program']}"))
    for k, v in rows:
        t(54, 10, k)
        t(200, 10, v[:70], True)
        y -= 15
    y -= 16
    t(54, 10, f"Before you send a wire, call {wire['verify_phone']} to confirm these details.", True)
    y -= 14
    t(54, 10, "We never change wire instructions by email. If an email says they have changed, call us first.")
    y -= 30
    t(54, 9, "Please put the invoice number in the wire reference so the payment is matched to this invoice.")
    y -= 13
    t(54, 9, "Thank you for bringing 0FFDAYS to your athletes.")
    return _pdf(ops)


# ------------------------------------------------------------- the invoice
def _next_number(conn: sqlite3.Connection, year: int) -> str:
    n = conn.execute("SELECT COUNT(*) FROM org_invoices WHERE number LIKE ?", (f"OFD-{year}-%",)).fetchone()[0]
    return f"OFD-{year}-{int(n) + 1:04d}"


def issue_season(conn: sqlite3.Connection, org_id: int, *, reply_to: str = "") -> dict[str, Any]:
    """Make, store and queue the season invoice. Returns what happened; never raises for an ordinary refusal.

    `{"issued": True, "invoice_id", "number", "amount_cents", "to", "queued": [ids]}` or
    `{"issued": False, "why": "<a sentence for the operator>"}`.
    """
    from . import admin as admin_mod

    gaps = missing(conn)
    if gaps:
        return {"issued": False, "why": "the wire instructions are not set up on the admin page yet"}
    org = conn.execute("SELECT id, name FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if org is None:
        return {"issued": False, "why": "unknown program"}
    if admin_mod._season_invoice(conn, org_id) is not None:
        return {"issued": False, "why": "this program already has a season invoice"}
    row = admin_mod._program_row(conn, org)
    if row["status"] != "ready":
        return {"issued": False, "why": "the program is not ready to invoice"}
    if not mailer.looks_like_email(row["director_email"]):
        return {"issued": False, "why": "the director has no email address on file"}
    wire = settings(conn)
    ids = admin_mod._uninvoiced_athletes(conn, org_id)
    starts, ends = billing_mod.season_window(conn, org_id)
    days, rate = row["season_days"], row["rate_cents"]
    amount = len(ids) * days * rate
    if amount <= 0:
        return {"issued": False, "why": "the invoice would be for nothing"}
    teams = [r[0] for r in conn.execute("SELECT name FROM teams WHERE org_id = ? ORDER BY name", (org_id,))]
    today = clock.today()
    due_on = today + timedelta(days=int(wire["due_days"] or 30))
    number = _next_number(conn, today.year)
    inv = {"number": number, "issued_on": today, "due_on": due_on, "program": org["name"],
           "director": row["director"], "director_email": row["director_email"], "reply_to": reply_to,
           "starts": starts, "ends": ends, "athletes": len(ids), "days": days, "rate_cents": rate,
           "amount_cents": amount, "teams": len(teams), "team_names": ", ".join(teams)}
    pdf = render(inv, wire)
    now = _now()
    cur = conn.execute(
        "INSERT INTO org_invoices(org_id, kind, stripe_invoice_id, status, athletes, days, amount_cents, email, "
        "note, created_at, sent_at, number, due_on, method) VALUES (?, 'season', ?, 'sent', ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "'wire')",
        (org_id, f"wire:{number}", len(ids), days, amount, row["director_email"],
         "Sent automatically when the director confirmed every team", now, now, number, due_on.isoformat()))
    invoice_id = int(cur.lastrowid)
    for aid in ids:
        conn.execute("INSERT OR IGNORE INTO invoiced_athletes(invoice_id, athlete_id, days) VALUES (?,?,?)",
                     (invoice_id, aid, days))
    conn.execute("INSERT INTO invoice_documents(invoice_id, filename, pdf_b64, created_at) VALUES (?,?,?,?)",
                 (invoice_id, f"0FFDAYS-invoice-{number}.pdf", base64.b64encode(pdf).decode("ascii"), now))
    conn.commit()
    queued = _email(conn, invoice_id, inv, wire, reply_to)
    return {"issued": True, "invoice_id": invoice_id, "number": number, "amount_cents": amount,
            "due_on": due_on.isoformat(), "to": row["director_email"], "queued": queued}


def _email(conn: sqlite3.Connection, invoice_id: int, inv: dict[str, Any], wire: dict[str, Any],
           reply_to: str) -> list[int]:
    first = (inv["director"] or "").split(" ")[0] or "there"
    subject = f"0FFDAYS invoice {inv['number']} for {inv['program']}"
    lines = [
        f"Hi {first},",
        f"Thank you for confirming {inv['program']}'s teams. Your invoice for the 0FFDAYS season is attached: "
        f"{_money(inv['amount_cents'])} for {inv['athletes']} athletes from {_long(inv['starts'])} to "
        f"{_long(inv['ends'])}, due {_long(inv['due_on'])}.",
        f"Please pay by wire using the instructions on the attached invoice, with {inv['number']} as the reference.",
        f"Before you send a wire, call {wire['verify_phone']} to confirm the details. We never change wire "
        "instructions by email.",
        "Questions about the invoice? Reply to this email.",
    ]
    text = "\n\n".join(lines)
    html = ("<div style=\"font-family:Arial,sans-serif;font-size:15px;color:#111;max-width:560px\">"
            + "".join(f"<p>{escape(p)}</p>" for p in lines) + "</div>")
    queued = []
    for to, uid in [(inv["director_email"], None)] + [(r, None) for r in _operators(conn)]:
        copy = to != inv["director_email"]
        made = mailer.enqueue(
            conn, to_email=to, subject=("Copy: " if copy else "") + subject, html=html, text=text,
            kind=mailer.Kind.TRANSACTIONAL, dedupe_key=f"wire_invoice:{invoice_id}:{to.lower()}",
            user_id=uid, from_name="0FFDAYS", reply_to=reply_to, attachment=f"{PREFIX}{invoice_id}")
        if made is not None:
            queued.append(made)
    return queued


def resend(conn: sqlite3.Connection, invoice_id: int) -> str:
    """Email the kept PDF to the director again (a lost email, a new director). The same PDF, never a new one."""
    row = conn.execute("SELECT i.*, o.name AS program FROM org_invoices i JOIN organizations o ON o.id = i.org_id "
                       "WHERE i.id = ?", (invoice_id,)).fetchone()
    if row is None or document(conn, invoice_id) is None:
        return ""
    to = row["email"]
    ops = _operators(conn)
    wire = settings(conn)
    lines = [f"Here is invoice {row['number']} for {row['program']} again: {_money(row['amount_cents'])}, due "
             f"{_long(date.fromisoformat(row['due_on']))}.",
             f"Please pay by wire using the instructions on the attached invoice, with {row['number']} as the reference.",
             f"Before you send a wire, call {wire['verify_phone']} to confirm the details. We never change wire "
             "instructions by email."]
    made = mailer.enqueue(
        conn, to_email=to, subject=f"0FFDAYS invoice {row['number']} for {row['program']}",
        html="<div style=\"font-family:Arial,sans-serif;font-size:15px\">" + "".join(f"<p>{escape(p)}</p>" for p in lines)
        + "</div>", text="\n\n".join(lines), kind=mailer.Kind.TRANSACTIONAL,
        dedupe_key=f"wire_invoice_again:{invoice_id}:{_now()}", from_name="0FFDAYS",
        reply_to=ops[0] if ops else "", attachment=f"{PREFIX}{invoice_id}")
    if made is not None:
        mailer.flush(conn, only_ids=[made])
    return to if made is not None else ""


def _operators(conn: sqlite3.Connection) -> list[str]:
    from . import enrollment
    return [r["email"] for r in enrollment.recipients(conn)]


# ---------------------------------------------------------------- reading
def attachments_for(conn: sqlite3.Connection, attachment: str) -> list[tuple[str, str, bytes]]:
    try:
        invoice_id = int(attachment[len(PREFIX):])
    except ValueError:
        return []
    doc = document(conn, invoice_id)
    return [(doc["filename"], MIME, doc["pdf"])] if doc else []


def document(conn: sqlite3.Connection, invoice_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT filename, pdf_b64 FROM invoice_documents WHERE invoice_id = ?", (invoice_id,)).fetchone()
    return {"filename": row["filename"], "pdf": base64.b64decode(row["pdf_b64"])} if row else None


def for_program(conn: sqlite3.Connection, org_id: int) -> list[dict[str, Any]]:
    return [{"id": int(r["id"]), "number": r["number"] or "", "kind": r["kind"], "status": r["status"],
             "amount_cents": int(r["amount_cents"]), "athletes": int(r["athletes"]), "days": int(r["days"]),
             "email": r["email"] or "", "created_at": r["created_at"] or "", "sent_at": r["sent_at"] or "",
             "due_on": r["due_on"] or "", "paid_at": r["paid_at"] or "", "method": r["method"] or "stripe",
             "has_pdf": bool(r["has_pdf"])}
            for r in conn.execute(
                "SELECT i.*, EXISTS (SELECT 1 FROM invoice_documents d WHERE d.invoice_id = i.id) AS has_pdf "
                "FROM org_invoices i WHERE i.org_id = ? ORDER BY i.id DESC", (org_id,))]


def mark_overdue(conn: sqlite3.Connection, today: date | None = None) -> int:
    """A wire invoice past its due day and not paid shows as overdue. Stripe invoices are told by Stripe."""
    today = today or clock.today()
    cur = conn.execute("UPDATE org_invoices SET status = 'overdue', updated_at = ? WHERE method = 'wire' "
                       "AND status = 'sent' AND due_on <> '' AND due_on < ?", (_now(), today.isoformat()))
    conn.commit()
    return cur.rowcount
