"""The operator's prospect list: clubs that have not signed up yet, to work through one call at a time.

Built for the operator only, on the master admin page beside the customer list. A list comes in as a CSV (a sheet
exported from Google Sheets or Excel) and lands as one row per club. The operator then keeps a status, a note, the
day they last reached out and a day to follow up. Nothing here contacts anyone: there is no send button, and no
director, coach, parent or athlete route reads this table.

Rules:

* **Operator only.** Every route sits behind the master admin door.
* **Importing again never loses work.** A club already on the list is matched by the name it was imported under
  (renaming it by hand does not break the match) and gets its size number refreshed. Status, notes, dates, tier,
  states and every contact already on the row are kept; the sheet only fills what is blank.
* **One row per club, per sport.** A club on the soccer list and the hockey list is two prospects, because each sport
  is its own sale. A sheet tab can also carry a segment (Lacrosse Boys and Lacrosse Girls are separate programs at
  most clubs), and the same name in two segments stays two rows.
* **The same club spelled twice in a file ("Cityside" and "CitySide") is merged: the ranked
  teams added up, the better tier kept, the states joined.
* **A prospect that signs up is spotted by itself.** When a program on the customer list has the same name, the
  prospect shows as signed up and names the program. The link is worked out on every read, never stored, so the
  launch wipe (which empties programs and restarts their numbers) can never point a prospect at the wrong club.
* **The list survives the launch wipe** (`pilot_wipe.KEEP`).
* **Every CSV cell going out passes through `csv_safe.cell`.**
"""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
import re
import sqlite3
from typing import Any

from . import clock
from . import crm as crm_mod
from . import csv_safe
from . import socials as socials_mod
from . import sports as sports_mod

STATUSES = (
    ("new", "Not contacted"),
    ("contacted", "Reached out"),
    ("talking", "In conversation"),
    ("signed_up", "Signed up"),
    ("not_interested", "Not interested"),
)
STATUS_LABEL = dict(STATUSES)

#: Words that say what a club is rather than which club it is, left out when matching names.
_FILLER = {"the", "lacrosse", "lax", "club", "lc", "lcc", "inc", "llc", "and"}

#: Header aliases, normalised (lowercase, letters and digits only).
_HEADERS = {
    "name": ("program", "club", "organization", "organisation", "name", "programname", "clubname", "team"),
    "tier": ("tier", "priority"),
    "ranked_teams": ("rankedteams", "sizesignal", "size", "teams", "teamcount", "numberofteams"),
    "size_note": ("whatthesizesignalmeans", "sizesignalmeans", "sizenote", "sizesource"),
    "gender": ("boysgirls", "boysorgirls", "gender"),
    "states": ("states", "state", "location", "region"),
    "contact_name": ("director", "contact", "contactname", "directorname", "owner"),
    "contact_email": ("directoremailpublished", "directoremail", "email", "contactemail", "emailpublished"),
    "contact_phone": ("phone", "directorphone", "contactphone"),
    "website": ("website", "url", "site", "web"),
    "sport": ("sport",),
    "soc_facebook": ("facebook", "facebookpage", "facebookurl", "fb"),
    "soc_instagram": ("instagram", "instagramhandle", "instagramurl", "ig"),
    "soc_x": ("x", "twitter", "xtwitter", "twitterx", "twitterhandle", "xhandle"),
    "soc_tiktok": ("tiktok", "tiktokhandle"),
    "soc_youtube": ("youtube", "youtubechannel"),
    "soc_linkedin": ("linkedin",),
}
MAX_ROWS = 5000
MAX_BYTES = 2_000_000
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})?$")


class ProspectError(ValueError):
    """A file or an edit the list cannot take, said in words."""


def name_key(name: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", (name or "").lower().replace("&", " and ")).split()
    kept = [w for w in words if w not in _FILLER]
    return " ".join(kept or words)


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def _columns(header: list[str]) -> dict[str, int]:
    seen = [_norm(h) for h in header]
    out: dict[str, int] = {}
    for field, aliases in _HEADERS.items():
        for a in aliases:
            if a in seen and seen.index(a) not in out.values():
                out[field] = seen.index(a)
                break
    return out


def _gender(v: str) -> str:
    v = (v or "").lower()
    boys, girls = "boy" in v or "men" in v, "girl" in v or "women" in v
    return "both" if "both" in v or (boys and girls) else "boys" if boys else "girls" if girls else ""


def sport_key(raw: str) -> str:
    s = sports_mod.normalize(raw)
    return s.key if s else re.sub(r"[^a-z0-9]+", "_", (raw or "").lower()).strip("_")[:40] or "lacrosse"


def _key(sport: str, segment: str, name: str) -> str:
    return f"{sport}::{segment}::{name_key(name)}"


def _int(v: str) -> int:
    m = re.search(r"\d+", v or "")
    return int(m.group()) if m else 0


def _states(v: str) -> list[str]:
    return [s for s in (p.strip().upper() for p in re.split(r"[,/;]+", v or "")) if s]


def _website(v: str) -> str:
    v = (v or "").strip()
    if not v:
        return ""
    if re.match(r"^[a-z][a-z0-9+.-]*:", v, re.I) and not re.match(r"^https?://", v, re.I):
        return ""  # mailto:, javascript: and the like are not a website
    if not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    return v if re.match(r"^https?://[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?([/?#][^\s<>\"']*)?$", v, re.I) else ""


def parse(text: str, sport: str = "lacrosse", segment: str = "", size_note: str = "") -> dict[str, Any]:
    """Read a prospect CSV into one entry per club. Returns {rows, merged, skipped, columns}."""
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ProspectError("That file is over 2 MB. Split it and import each part.")
    reader = csv.reader(io.StringIO(text.lstrip("\ufeff")))
    try:
        header = next(reader)
    except StopIteration:
        raise ProspectError("That file is empty.") from None
    cols = _columns(header)
    if "name" not in cols:
        raise ProspectError("No column for the club's name. Call it Program, Club or Name.")
    groups: dict[str, list[dict[str, Any]]] = {}
    merged = skipped = 0
    for n, raw in enumerate(reader):
        if n >= MAX_ROWS:
            raise ProspectError(f"More than {MAX_ROWS} rows. Split the file and import each part.")

        def get(f: str) -> str:
            i = cols.get(f)
            return raw[i].strip() if i is not None and i < len(raw) else ""

        name = re.sub(r"\s+", " ", get("name"))[:120]
        if not name_key(name):
            skipped += 1
            continue
        row_sport = sport_key(get("sport")) if get("sport") else sport
        key = _key(row_sport, segment, name)
        email = get("contact_email").lower()
        row = {
            "name": name, "key": key, "sport": row_sport, "gender": _gender(get("gender")) or segment,
            "size_note": (get("size_note") or size_note)[:300],
            "tier": _int(get("tier")) or None, "ranked_teams": _int(get("ranked_teams")),
            "states": _states(get("states")), "contact_name": get("contact_name")[:120],
            "contact_email": email if _EMAIL.match(email) else "", "contact_phone": get("contact_phone")[:40],
            "website": _website(get("website"))[:300],
            "socials": {k: v for k in socials_mod.PLATFORMS if (v := socials_mod.normalize(k, get("soc_" + k)))},
        }
        # The same name in states that do not overlap is two clubs ("Lax Dawgs" in CA, "Dawgs" in PA).
        same = groups.setdefault(key, [])
        have = next((h for h in same if not h["states"] or not row["states"]
                     or set(h["states"]) & set(row["states"])), None)
        if have is None:
            same.append(row)
            continue
        merged += 1
        have["ranked_teams"] += row["ranked_teams"]
        tiers = [t for t in (have["tier"], row["tier"]) if t]
        have["tier"] = min(tiers) if tiers else None
        have["states"] += [s for s in row["states"] if s not in have["states"]]
        if have["gender"] != row["gender"] and row["gender"]:
            have["gender"] = "both" if have["gender"] else row["gender"]
        for f in ("contact_name", "contact_email", "contact_phone", "website"):
            have[f] = have[f] or row[f]
        have["socials"] = {**row["socials"], **have["socials"]}
    out = [r for same in groups.values() for r in same]
    return {"rows": out, "merged": merged, "skipped": skipped, "columns": sorted(cols)}


def _listed(conn: sqlite3.Connection, key: str, states: list[str]) -> sqlite3.Row | None:
    """The club already on the list under this name: the one whose states overlap, or either has none."""
    for old in conn.execute("SELECT id, states, socials FROM prospects WHERE name_key = ? OR name_key LIKE ? ORDER BY id",
                            (key, key.replace("%", "").replace("_", "") + " | %")):
        have = _states(old["states"])
        if not have or not states or set(have) & set(states):
            return old
    return None


def import_csv(conn: sqlite3.Connection, text: str, sport: str = "lacrosse", source: str = "", segment: str = "",
               size_note: str = "") -> dict[str, Any]:
    """Add new clubs and refresh the ones already listed. Status, notes and dates are never touched."""
    got = parse(text, sport_key(sport), _gender(segment), size_note)
    now = clock.now_utc().isoformat()
    added = updated = 0
    with conn:
        for r in got["rows"]:
            states = ", ".join(sorted(r["states"]))
            old = _listed(conn, r["key"], r["states"])
            if old is None:
                taken = conn.execute("SELECT 1 FROM prospects WHERE name_key = ?", (r["key"],)).fetchone()
                if taken:  # same name, somewhere else: a second club, told apart by where it plays
                    r["key"] = f"{r['key']} | {min(r['states']) if r['states'] else '-'}"
                conn.execute(
                    "INSERT INTO prospects (name, name_key, sport, gender, size_note, tier, ranked_teams, states, "
                    "contact_name, contact_email, contact_phone, website, socials, source, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (r["name"], r["key"], r["sport"], r["gender"], r["size_note"], r["tier"], r["ranked_teams"],
                     states, r["contact_name"],
                     r["contact_email"], r["contact_phone"], r["website"], json.dumps(r["socials"]), source[:200],
                     now, now))
                added += 1
            else:
                conn.execute(
                    "UPDATE prospects SET gender = ?, size_note = ?, tier = COALESCE(tier, ?), ranked_teams = ?, "
                    "states = CASE WHEN states <> '' THEN states ELSE ? END, "
                    "contact_name = CASE WHEN contact_name = '' THEN ? ELSE contact_name END, "
                    "contact_email = CASE WHEN contact_email = '' THEN ? ELSE contact_email END, "
                    "contact_phone = CASE WHEN contact_phone = '' THEN ? ELSE contact_phone END, "
                    "website = CASE WHEN website = '' THEN ? ELSE website END, socials = ?, updated_at = ? WHERE id = ?",
                    (r["gender"], r["size_note"], r["tier"], r["ranked_teams"], states, r["contact_name"],
                     r["contact_email"], r["contact_phone"], r["website"],
                     # a sheet only fills platforms with nothing on the row, not even a deliberate "none"
                     json.dumps({**r["socials"], **_socials(old["socials"])}), now, old["id"]))
                updated += 1
    return {"added": added, "updated": updated, "merged": got["merged"], "skipped": got["skipped"],
            "columns": got["columns"]}


# "Ready to email": enough to write to the director today, decided from the row itself so nobody has to tick
# thousands of clubs by hand. A person's tick ("Name and email checked") always counts as ready.
READINESS = (("ready", "Ready to email"), ("needs_look", "Needs a look"), ("general_inbox", "General inbox only"),
             ("no_contact", "No name and email yet"))
_GENERIC_INBOX = re.compile(
    r"^(info|contact|contactus|admin|office|hello|hi|support|registrar|registration|register|club|team|general|mail|"
    r"inquir\w*|enquir\w*|questions|help|webmaster|board|staff|media|marketing|accounts?|billing|treasurer|"
    r"secretary|events|tryouts?|director|directors|president|coach|coaches|members?|membership|programs?|sales|"
    r"noreply|no-reply|donotreply)[0-9]*$")
_FREE_MAIL = frozenset((
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.ca", "hotmail.com", "hotmail.ca", "outlook.com", "live.com",
    "live.ca", "msn.com", "aol.com", "icloud.com", "me.com", "mac.com", "comcast.net", "verizon.net", "att.net",
    "sbcglobal.net", "bellsouth.net", "charter.net", "cox.net", "protonmail.com", "proton.me", "ymail.com",
    "rogers.com", "shaw.ca", "sympatico.ca", "telus.net", "videotron.ca"))
_NOT_A_PERSON = re.compile(r"(?i)\b(director|president|coach|club|team|staff|board|contact|info|title|name|"
                           r"association|league|academy|fc|sc|office|admin)\b|[@0-9]")


def _host(url: str) -> str:
    m = re.match(r"(?i)^(?:https?://)?([^/:?#]+)", (url or "").strip())
    host = (m.group(1) if m else "").lower()
    return host[4:] if host.startswith("www.") else host


def readiness(name: str, email: str, website: str, verified: bool, shared: int) -> tuple[str, str]:
    """(bucket, why) for one prospect. `shared` is how many clubs on the list carry this email."""
    name, email = (name or "").strip(), (email or "").strip().lower()
    if not name or not email:
        return "no_contact", "Needs both a director's name and an email."
    if verified:
        return "ready", "Checked by a person."
    if not _EMAIL.match(email) or any(c in email for c in ",; "):
        return "needs_look", "The email does not look complete."
    if shared >= 3:
        return "needs_look", f"The same email is on {shared} clubs, so it may be a league or platform address."
    local, domain = email.split("@", 1)
    if _GENERIC_INBOX.match(local):
        return "general_inbox", "The email is a club inbox, not the director's own."
    if _NOT_A_PERSON.search(name) or len(name.split()) < 2 or len(name) > 40:
        return "needs_look", "The name may be a title or first name only."
    if domain in _FREE_MAIL:
        return "ready", "The director's own address."
    site = _host(website)
    if site and (domain == site or domain.endswith("." + site) or site.endswith("." + domain)):
        return "ready", "The email matches the club's website."
    return "needs_look", ("The email is on a different domain from the club's website." if site
                          else "No website on file to match the email against.")


def _email_counts(conn: sqlite3.Connection, email: str | None = None) -> Counter:
    if email is not None:
        n = conn.execute("SELECT COUNT(*) FROM prospects WHERE LOWER(TRIM(contact_email)) = ?",
                         ((email or "").strip().lower(),)).fetchone()[0]
        return Counter({(email or "").strip().lower(): n})
    return Counter((e or "").strip().lower() for (e,) in conn.execute(
        "SELECT contact_email FROM prospects WHERE contact_email <> ''"))


def _signed_up(conn: sqlite3.Connection) -> dict[tuple[str, str], dict[str, Any]]:
    """Programs on the customer list, by (sport, name): a soccer club that signs up is not the hockey prospect."""
    return {(o["sport"] or "", name_key(o["name"])): {"org_id": int(o["id"]), "name": o["name"]}
            for o in crm_mod._customers(conn)}


MAX_MORE_CONTACTS = 10


def _more(raw: str | None) -> list[dict[str, str]]:
    """The other people at a club, as stored. A bad value reads as nobody rather than breaking the whole list."""
    try:
        got = json.loads(raw or "[]")
    except ValueError:
        return []
    return [{k: str(c.get(k) or "") for k in ("name", "role", "email", "phone")}
            for c in got if isinstance(c, dict)] if isinstance(got, list) else []


def clean_contacts(items: Any) -> list[dict[str, str]]:
    """Check the other contacts a master admin typed. Rows left completely blank are dropped; each kept one needs a
    name or an email, and an email or phone that is there has to look right."""
    out: list[dict[str, str]] = []
    for c in items or []:
        if not isinstance(c, dict):
            raise ProspectError("Each contact needs a name, an email or a phone.")
        c = {k: re.sub(r"\s+", " ", str(c.get(k) or "")).strip() for k in ("name", "role", "email", "phone")}
        c["email"] = c["email"].lower()
        if not any(c.values()):
            continue
        if not c["name"] and not c["email"]:
            raise ProspectError("Each extra contact needs a name or an email.")
        if c["email"] and not _EMAIL.match(c["email"]):
            raise ProspectError(f"The email for {c['name'] or 'the extra contact'} does not look complete.")
        if c["phone"] and not re.fullmatch(r"[0-9+().\- x]{7,40}", c["phone"], re.I):
            raise ProspectError(f"The phone for {c['name'] or c['email']} does not look right.")
        out.append({"name": c["name"][:120], "role": c["role"][:80], "email": c["email"][:200], "phone": c["phone"][:40]})
    if len(out) > MAX_MORE_CONTACTS:
        raise ProspectError(f"Up to {MAX_MORE_CONTACTS} extra contacts per club.")
    return out


def _socials(raw: str | None) -> dict[str, str]:
    """A stored {platform: address} map. A bad value reads as none rather than breaking the whole list."""
    try:
        got = json.loads(raw or "{}")
    except ValueError:
        return {}
    return {k: str(v) for k, v in got.items() if k in socials_mod.PLATFORMS} if isinstance(got, dict) else {}


#: A found account that turns up on this many different club websites is the site builder's or a league's, not the
#: club's, even if it is not on the list of known ones in offdays/socials.py.
SHARED_ACCOUNT = 4


def _found_shared(conn: sqlite3.Connection) -> Counter:
    """How many different club websites each found account was read from."""
    hosts: dict[str, set[str]] = {}
    for site, raw in conn.execute("SELECT website, socials_found FROM prospects WHERE socials_found NOT IN ('', '{}')"):
        for url in _socials(raw).values():
            hosts.setdefault(url, set()).add(_host(site))
    return Counter({u: len(h) for u, h in hosts.items()})


def socials_of(r: sqlite3.Row, shared_found: Counter) -> dict[str, str]:
    """What the list shows: what a person typed or a sheet held wins (an empty string there means "none", on purpose);
    otherwise what was read off the club's own website, unless that account is on several clubs' sites."""
    typed, found = _socials(r["socials"]), _socials(r["socials_found"])
    out = {}
    for k in socials_mod.PLATFORMS:
        v = typed[k] if k in typed else found.get(k, "")
        if k not in typed and v and shared_found[v] >= SHARED_ACCOUNT:
            v = ""
        if v:
            out[k] = v
    return out


def _row(r: sqlite3.Row, programs: dict[tuple[str, str], dict[str, Any]], shared: Counter,
         shared_found: Counter | None = None) -> dict[str, Any]:
    prog = programs.get((r["sport"], name_key(r["name"])))
    status = "signed_up" if prog else r["status"]
    ready, why = readiness(r["contact_name"], r["contact_email"], r["website"], bool(r["contact_verified_at"]),
                           shared[(r["contact_email"] or "").strip().lower()])
    return {"id": r["id"], "name": r["name"], "sport": r["sport"], "sport_label": crm_mod.sport_label(r["sport"]),
            "tier": r["tier"], "ranked_teams": r["ranked_teams"], "size_note": r["size_note"],
            "gender": r["gender"], "states": r["states"],
            "contact_name": r["contact_name"], "contact_email": r["contact_email"],
            "contact_phone": r["contact_phone"], "website": r["website"], "status": status,
            "status_label": STATUS_LABEL.get(status, status), "notes": r["notes"],
            "last_contacted_on": r["last_contacted_on"], "follow_up_on": r["follow_up_on"],
            "program": prog, "source": r["source"],
            "contact_verified": bool(r["contact_verified_at"]), "contact_verified_at": r["contact_verified_at"],
            "contact_verified_by": r["contact_verified_by"], "readiness": ready, "readiness_why": why,
            "more_contacts": _more(r["more_contacts"]),
            "socials": socials_of(r, shared_found if shared_found is not None else Counter()),
            "socials_checked": bool(r["socials_checked_at"])}


def listing(conn: sqlite3.Connection) -> dict[str, Any]:
    programs, shared, found = _signed_up(conn), _email_counts(conn), _found_shared(conn)
    rows = [_row(r, programs, shared, found) for r in conn.execute(
        "SELECT * FROM prospects ORDER BY COALESCE(tier, 99), ranked_teams DESC, name COLLATE NOCASE, sport")]
    today = clock.now_utc().date().isoformat()
    counts = {k: 0 for k, _ in STATUSES}
    for p in rows:
        counts[p["status"]] = counts.get(p["status"], 0) + 1
    return {
        "prospects": rows,
        "statuses": [{"key": k, "label": v, "count": counts.get(k, 0)} for k, v in STATUSES],
        "tiers": sorted({p["tier"] for p in rows if p["tier"]}),
        "sports": [{"sport": k, "label": crm_mod.sport_label(k), "count": n}
                   for k, n in sorted(Counter(p["sport"] for p in rows).items(), key=lambda kv: -kv[1])],
        "states": sorted({s for p in rows for s in _states(p["states"])}),
        "readiness": [{"key": k, "label": v} for k, v in READINESS],
        "social_platforms": [{"key": k, "label": socials_mod.LABELS[k]} for k in socials_mod.PLATFORMS],
        "totals": {"all": len(rows), "with_contact": sum(1 for p in rows if p["contact_email"]),
                   "verified": sum(1 for p in rows if p["contact_verified"]),
                   "with_social": sum(1 for p in rows if p["socials"]),
                   "socials_to_check": sum(1 for p in rows if p["website"] and not p["socials_checked"]),
                   **{k: sum(1 for p in rows if p["readiness"] == k) for k, _ in READINESS},
                   "follow_up_due": sum(1 for p in rows if p["follow_up_on"] and p["follow_up_on"] <= today
                                        and p["status"] not in ("signed_up", "not_interested"))},
    }


EDITABLE = ("status", "notes", "last_contacted_on", "follow_up_on", "contact_name", "contact_email",
            "contact_phone", "website", "name", "states", "tier")


def update(conn: sqlite3.Connection, prospect_id: int, changes: dict[str, Any], by: str = "") -> dict[str, Any] | None:
    """Change what the operator typed. `contact_verified` True ticks "Name and email checked" (by this admin, now),
    False clears it; changing the director's name or email clears it too, unless the same save ticks it again."""
    before = conn.execute("SELECT contact_name, contact_email, socials FROM prospects WHERE id = ?",
                          (prospect_id,)).fetchone()
    if before is None:
        return None
    verify = changes.pop("contact_verified", None)
    more = changes.pop("more_contacts", None)
    socials = changes.pop("socials", None)
    sets: dict[str, Any] = {}
    if more is not None:
        sets["more_contacts"] = json.dumps(clean_contacts(more))
    if socials is not None:
        typed = _socials(before["socials"])
        for k, v in (socials or {}).items():
            if k not in socials_mod.PLATFORMS or v is None:
                continue
            v = str(v).strip()
            if v and not socials_mod.normalize(k, v):
                raise ProspectError(f"That {socials_mod.LABELS[k]} address does not look like a club's account.")
            typed[k] = socials_mod.normalize(k, v) if v else ""
        sets["socials"] = json.dumps(typed)
    for k, v in changes.items():
        if k not in EDITABLE or v is None:
            continue
        v = str(v).strip()
        if k == "status" and v not in STATUS_LABEL:
            raise ProspectError("Pick a status from the list.")
        if k in ("last_contacted_on", "follow_up_on") and not _DATE.match(v):
            raise ProspectError("Dates are written 2027-01-15.")
        if k == "contact_email":
            v = v.lower()
            if v and not _EMAIL.match(v):
                raise ProspectError("That email address does not look complete.")
        if k == "name":
            v = re.sub(r"\s+", " ", v)
            if not name_key(v):
                raise ProspectError("The club needs a name.")
            v = v[:120]
        if k == "states":
            v = ", ".join(sorted(set(_states(v))))
        if k == "tier":
            if v and not (v.isdigit() and 1 <= int(v) <= 9):
                raise ProspectError("Tier is a number from 1 to 9, or blank.")
            sets[k] = int(v) if v else None
            continue
        if k == "contact_phone" and v and not re.fullmatch(r"[0-9+().\- x]{7,40}", v, re.I):
            raise ProspectError("That phone number does not look right.")
        if k == "website" and v:
            v = _website(v)
            if not v:
                raise ProspectError("That website address does not look right.")
        sets[k] = v[:4000] if k == "notes" else v[:300]
    changed_contact = any(k in sets and sets[k] != before[k] for k in ("contact_name", "contact_email"))
    if verify is True:
        name = sets.get("contact_name", before["contact_name"])
        email = sets.get("contact_email", before["contact_email"])
        if not name or not email:
            raise ProspectError("Add the director's name and email before checking them off.")
        sets["contact_verified_at"] = clock.now_utc().isoformat(timespec="seconds")
        sets["contact_verified_by"] = (by or "")[:120]
    elif verify is False or changed_contact:
        sets["contact_verified_at"] = ""
        sets["contact_verified_by"] = ""
    if sets:
        sets["updated_at"] = clock.now_utc().isoformat()
        with conn:
            conn.execute(f"UPDATE prospects SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?",  # noqa: S608 - keys from EDITABLE
                         (*sets.values(), prospect_id))
    r = conn.execute("SELECT * FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
    return _row(r, _signed_up(conn), _email_counts(conn, r["contact_email"]), _found_shared(conn))


FIND_BATCH = 40


def find_socials(conn: sqlite3.Connection, limit: int = FIND_BATCH, workers: int = 16,
                 find: Any = None) -> dict[str, Any]:
    """Read the social media links off the next clubs' own websites, best prospects first, and remember them.

    Each club is read once (`socials_checked_at`); a website shared by several rows (one club on two sports' lists) is
    read once and its result copied. Found accounts sit in `socials_found`, apart from what a person typed, so they
    never overwrite anything and a wrong one can be cleared by hand. The pages are read in parallel threads that touch
    no database; the results are written here, on the request's own connection."""
    find = find or socials_mod.find_on_site
    limit = max(1, min(int(limit), 200))
    rows = conn.execute(
        "SELECT id, website FROM prospects WHERE website <> '' AND socials_checked_at = '' "
        "ORDER BY COALESCE(tier, 99), ranked_teams DESC, id LIMIT ?", (limit,)).fetchall()
    now = clock.now_utc().isoformat(timespec="seconds")
    results: dict[str, dict[str, str]] = {}
    to_read = []
    for r in rows:
        site = r["website"]
        if site in results:
            continue
        done = conn.execute("SELECT socials_found FROM prospects WHERE website = ? AND socials_checked_at <> '' LIMIT 1",
                            (site,)).fetchone()
        if done is not None:
            results[site] = _socials(done["socials_found"])
        else:
            results[site] = {}
            to_read.append(site)
    if to_read:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(to_read)))) as pool:
            for site, got in zip(to_read, pool.map(find, to_read)):
                results[site] = got or {}
    found = 0
    with conn:
        for r in rows:
            got = results.get(r["website"], {})
            found += bool(got)
            conn.execute("UPDATE prospects SET socials_found = ?, socials_checked_at = ? WHERE id = ?",
                         (json.dumps(got), now, r["id"]))
    left = conn.execute("SELECT COUNT(*) FROM prospects WHERE website <> '' AND socials_checked_at = ''").fetchone()[0]
    return {"checked": len(rows), "read": len(to_read), "with_links": found, "left": left}


def remove(conn: sqlite3.Connection, prospect_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM prospects WHERE id = ?", (prospect_id,)).rowcount > 0


CSV_COLUMNS = ("club", "sport", "boys_girls", "tier", "size", "size_means", "states", "contact", "email",
               "ready_to_email", "name_and_email_checked", "phone", "website", "status",
               "last_contacted", "follow_up", "signed_up_as", "other_contacts",
               *socials_mod.PLATFORMS, "notes")


def to_csv(conn: sqlite3.Connection) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for p in listing(conn)["prospects"]:
        w.writerow([csv_safe.cell(v) for v in (
            p["name"], p["sport_label"], p["gender"], p["tier"] or "", p["ranked_teams"], p["size_note"], p["states"],
            p["contact_name"],
            p["contact_email"],
            dict(READINESS)[p["readiness"]],
            (f"{p['contact_verified_at'][:10]} by {p['contact_verified_by']}".strip() if p["contact_verified"] else ""),
            p["contact_phone"], p["website"], p["status_label"], p["last_contacted_on"],
            p["follow_up_on"], (p["program"] or {}).get("name", ""),
            "; ".join(" ".join(x for x in (c["name"], f"({c['role']})" if c["role"] else "", c["email"], c["phone"]) if x)
                      for c in p["more_contacts"]),
            *(p["socials"].get(k, "") for k in socials_mod.PLATFORMS),
            p["notes"])])
    return buf.getvalue()
