"""Clean the contact search results and write them into prospects.

Only blank fields are filled, never anything typed by hand; each club gets one dated note naming what was found and
where. Safe to run again: a club whose blanks are already filled is skipped.
Usage: python ct_apply.py <results.jsonl> [db path]   (no db path = the live database, run inside the container)
"""
import collections, json, re, sqlite3, sys
from datetime import date

rows = [json.loads(l) for l in open(sys.argv[1], encoding="utf-8") if l.strip()]
if len(sys.argv) > 2:
    path = sys.argv[2]
else:
    from offdays.config import CONFIG
    path = CONFIG.db_path

BAD_NAME = {"usa prime", "olympic coach", "rebellion contacts", "section cif semifinal", "ultimate clt", "former wnba",
            "profile page", "patty ann", "title name", "first last", "full name", "your name", "john doe", "jane doe"}
NOT_A_NAME = re.compile(r"\b(committee|board|directors?|president|staff|coach(es)?|team|club|association|league|hockey|soccer|"
                        r"lacrosse|volleyball|basketball|baseball|softball|football|cheer|gymnastics|dance|studio|academy|"
                        r"program|contact|email|phone|office|admin|registration|tryouts?|elite|united|fc|sc|inc|llc|title|name|"
                        r"director|owner|founder|member|at large|vice|secretary|treasurer|juniors?|jrs|athletics|sports|"
                        r"region(al)?|national|select|travel|youth|girls|boys|home|about|welcome|news)\b", re.I)
PLATFORM_EMAIL = re.compile(r"@(tagup|sportngin|sportsengine|leagueapps|teamsnap|wix|squarespace|godaddy|bluesombrero|"
                            r"stacksports|jerseywatch|demosphere|siplay|ezfacility|playmetrics|gotsport|sentry|example)\.", re.I)


def clean_director(raw):
    if not raw:
        return ""
    name = re.split(r"[\n\t]+", raw.strip())[-1].strip(" ,.-|:")
    if name.isupper():
        name = " ".join(w.capitalize() for w in name.split())
        name = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), name)
        name = re.sub(r"\bO'([a-z])", lambda m: "O'" + m.group(1).upper(), name)
    words = name.split()
    if not 2 <= len(words) <= 4 or name.lower() in BAD_NAME or NOT_A_NAME.search(name):
        return ""
    if not all(re.fullmatch(r"[A-Z][A-Za-z'’.-]*", w) for w in words):
        return ""
    return name


# An address that turns up on many unrelated clubs is a vendor or a template, not the club's.
email_clubs = collections.Counter(e for e, _ in {(r.get("email", "").lower(), r["id"]) for r in rows if r.get("email")})

c = sqlite3.connect(path)
c.row_factory = sqlite3.Row
c.execute("PRAGMA busy_timeout = 10000")
today = date.today().isoformat()
stats = collections.Counter()
with c:
    for r in rows:
        if r.get("status") != "read" or not r.get("website"):
            stats["no_site"] += 1
            continue
        cur = c.execute("SELECT * FROM prospects WHERE id = ?", (r["id"],)).fetchone()
        if cur is None or cur["name"] != r["name"]:
            stats["club_changed"] += 1
            continue  # the list changed under us: never write to a different club
        email = (r.get("email") or "").lower()
        if email and (PLATFORM_EMAIL.search(email) or email_clubs[email] > 2):
            email = ""
        phone = r.get("phone") or ""
        digits = "".join(ch for ch in phone if ch.isdigit())
        if digits and (digits[3:] in ("0000000", "1234567") or digits[3:6] == "555" or len(set(digits)) <= 2 or digits[-4:] == "0000"):
            phone = ""
        new = {"website": "" if r.get("engine") == "known site" else r["website"], "contact_name": clean_director(r.get("director")),
               "contact_email": email, "contact_phone": phone}
        sets = {k: v for k, v in new.items() if v and not cur[k]}
        if not sets:
            stats["nothing_new"] += 1
            continue
        for k in sets:
            stats[k] += 1
        stats["clubs"] += 1
        role = f" ({r['director_role']})" if sets.get("contact_name") and r.get("director_role") else ""
        found = ", ".join(f"{label}{role if k == 'contact_name' else ''}" for k, label in
                          (("website", "website"), ("contact_name", "director"), ("contact_email", "email"), ("contact_phone", "phone")) if k in sets)
        how = ("read from the website already on file" if r.get("engine") == "known site"
               else "read again, deeper, from the club's own website" if r.get("engine") == "reread"
               else f"found by web search ({r.get('engine')})")
        maybe = " The site's address does not carry the full club name, so confirm it is the same club." if r.get("confidence") == "medium" else ""
        src = " ".join(r.get("sources", [])[:4])
        note = f"[{today}] Found by web search: {found}, {how}.{maybe} Check before contacting. Source: {src}"
        sets["notes"] = (cur["notes"] + "\n" if cur["notes"] else "") + note
        sets["updated_at"] = today
        c.execute(f"UPDATE prospects SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), r["id"]))
print(dict(stats))
tot = c.execute("SELECT COUNT(*), SUM(contact_name <> ''), SUM(contact_email <> ''), SUM(contact_phone <> ''), SUM(website <> '') FROM prospects").fetchone()
print("prospects", tot[0], "| director", tot[1], "| email", tot[2], "| phone", tot[3], "| website", tot[4])
