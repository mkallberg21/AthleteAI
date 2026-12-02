"""A new link every week for the families that are not in yet.

Two halves. A parent who has NOT signed up gets a new invite (offdays/weekly_invites.py). A parent who HAS signed up
but whose athlete has never signed in gets a new sign-in link for the athlete inside their weekly email
(offdays/parent_weekly.py). Both retire the link before, so what these tests hold in place is mostly when a new one
must NOT be made: it would leave a family holding a dead link and no new one.
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import contacts as C
from offdays import guardians as G
from offdays import invites, mailer
from offdays import parent_weekly as W
from offdays import weekly_invites as R
from offdays.config import CONFIG
from offdays.db import connect
from offdays.store import Store

MONDAY = date(2026, 11, 30)


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, to_email, subject, html, text, headers):
        self.sent.append({"to": to_email, "subject": subject, "html": html, "text": text})
        return mailer.SendResult(ok=True)


@pytest.fixture
def w(tmp_path, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(mailer, "default_transport", lambda: rec)
    patched = replace(CONFIG, smtp_host="smtp.test", app_base_url="https://app.0ffdays.com",
                      smtp_from="0FFDAYS <no-reply@mail.0ffdays.com>")
    import offdays.config as config_module

    for mod in (mailer, invites, G, api_module, config_module):   # some read it at import, some at call time
        if hasattr(mod, "CONFIG"):
            monkeypatch.setattr(mod, "CONFIG", patched)
    store = Store(connect(tmp_path / "wl.db"))
    api_module._store = store
    org = store.create_org("Nashville Dogs", sport="lacrosse")
    director = store.create_user(org, "director", "Matt Kallberg", email="matt@example.com")
    coach = store.create_user(org, "coach", "Joel White", email="joel@example.com")
    team = store.create_team(org, "2031 Red", "2026")
    kids = {}
    for name in ("Ava Stone", "Ben Rivers", "Cal Flint", "Dee Marsh", "Eli Marsh", "Fay Vale"):
        kids[name.split()[0].lower()] = store.create_user(org, "athlete", name, birth_year=2013, dominant_hand="right")
        store.join_team(team["join_code"], kids[name.split()[0].lower()]["id"])
    store.conn.execute("UPDATE organizations SET mail_hold = 0 WHERE id = ?", (org,))
    store.conn.commit()
    out = {"store": store, "conn": store.conn, "org": org, "director": director, "coach": coach, "rec": rec,
           "client": TestClient(api_module.app), **kids}
    yield out
    api_module._store = None


def on_file(w, kid, email):
    C.upsert(w["conn"], org_id=w["org"], athlete_id=w[kid]["id"], name="", email=email)
    w["conn"].commit()


def invited(w, kid, email, days_ago, by="director"):
    """An invite sent `days_ago` days back, the way a director's own invite would have left it."""
    on_file(w, kid, email)
    invite = G.create_invite(w["conn"], w[kid]["id"], w[by]["id"], email)
    old = G._iso(G._now() - timedelta(days=days_ago))
    w["conn"].execute("UPDATE guardian_invites SET created_at = ? WHERE id = ?", (old, invite["invite_id"]))
    w["conn"].commit()
    return invite


def remind(w, **more):
    stats = R.send(w["conn"], **more)
    mailer.flush(w["conn"])
    return stats


def live(w, email):
    return w["conn"].execute("SELECT COUNT(*) FROM guardian_invites WHERE lower(email) = ? AND redeemed_at IS NULL AND revoked_at IS NULL",
                             (email,)).fetchone()[0]


def code_in(mail):
    return re.search(r"invite code ([A-Z0-9-]+)", mail["text"]).group(1)


class TestAParentWhoHasNotSignedUp:
    def test_gets_a_new_invite_and_the_old_one_is_retired(self, w):
        first = invited(w, "ava", "dana@example.com", 10)
        assert remind(w)["sent"] == 1
        mail = w["rec"].sent[-1]
        assert mail["to"] == "dana@example.com" and mail["subject"] == "Reminder: Nashville Dogs: set up Ava's training app"
        assert "This is a new link. It replaces any link sent before." in mail["text"]
        new = code_in(mail)
        assert new != first["code"] and live(w, "dana@example.com") == 1
        link = invites.invite_link(new)
        assert f'href="{link}"' in mail["html"], "the link is a real link"
        with pytest.raises(G.GuardianError):
            G.redeem_invite(w["conn"], first["code"], "Dana Stone", email="dana@example.com")
        made = G.redeem_invite(w["conn"], new, "Dana Stone", email="dana@example.com")
        assert G.guards(w["conn"], made["guardian_id"], w["ava"]["id"])

    def test_it_goes_out_under_the_name_of_whoever_invited_them(self, w):
        invited(w, "ava", "dana@example.com", 10, by="coach")
        remind(w)
        assert "Joel White at Nashville Dogs" in w["rec"].sent[-1]["text"]

    def test_brothers_and_sisters_under_one_address_get_one(self, w):
        on_file(w, "eli", "marsh@example.com")
        invited(w, "dee", "marsh@example.com", 10)
        assert remind(w) == {"sent": 1, "held": 0, "too_recent": 0, "never_invited": 0, "stopped": 0} and len(w["rec"].sent) == 1
        assert "Dee" in w["rec"].sent[0]["subject"] + w["rec"].sent[0]["text"] and "Eli" in w["rec"].sent[0]["text"]
        assert live(w, "marsh@example.com") == 1

    def test_a_family_that_was_never_invited_is_not_started_by_a_timer(self, w):
        on_file(w, "ben", "rivers@example.com")
        assert remind(w) == {"sent": 0, "held": 0, "too_recent": 0, "never_invited": 1, "stopped": 0}
        assert w["rec"].sent == [] and live(w, "rivers@example.com") == 0

    def test_one_invited_this_week_is_left_alone_and_keeps_its_link(self, w):
        recent = invited(w, "cal", "flint@example.com", 2)
        assert remind(w)["too_recent"] == 1 and w["rec"].sent == []
        assert G.redeem_invite(w["conn"], recent["code"], "Pat Flint", email="flint@example.com")["guardian_id"]

    def test_a_second_run_in_the_same_week_sends_nothing(self, w):
        invited(w, "ava", "dana@example.com", 10)
        remind(w)
        working = code_in(w["rec"].sent[-1])
        assert remind(w)["sent"] == 0 and len(w["rec"].sent) == 1
        assert G.redeem_invite(w["conn"], working, "Dana Stone", email="dana@example.com")["guardian_id"], "and the link sent still works"

    def test_it_stops_once_a_parent_signs_the_child_up(self, w):
        first = invited(w, "fay", "vale@example.com", 10)
        invited(w, "fay", "other@example.com", 10)
        G.redeem_invite(w["conn"], first["code"], "Kim Vale", email="vale@example.com")
        assert remind(w)["sent"] == 0 and w["rec"].sent == [], "not to that parent, and not to the other one on file"

    def test_nothing_goes_and_nothing_is_retired_while_email_is_held(self, w):
        first = invited(w, "ava", "dana@example.com", 10)
        w["conn"].execute("UPDATE organizations SET mail_hold = 1 WHERE id = ?", (w["org"],))
        w["conn"].commit()
        assert remind(w)["held"] == 1 and w["rec"].sent == []
        assert G.redeem_invite(w["conn"], first["code"], "Dana Stone", email="dana@example.com")["guardian_id"]

    def test_a_dry_run_changes_nothing(self, w):
        first = invited(w, "ava", "dana@example.com", 10)
        assert remind(w, dry_run=True)["sent"] == 0 and w["rec"].sent == []
        assert G.redeem_invite(w["conn"], first["code"], "Dana Stone", email="dana@example.com")["guardian_id"]

    def test_an_address_that_bounced_is_left_alone_and_keeps_its_link(self, w):
        first = invited(w, "ava", "dana@example.com", 10)
        mailer.suppress(w["conn"], "dana@example.com", "bounced")
        assert remind(w)["stopped"] == 1 and w["rec"].sent == []
        mailer.unsuppress(w["conn"], "dana@example.com")
        assert G.redeem_invite(w["conn"], first["code"], "Dana Stone", email="dana@example.com")["guardian_id"], "the old link was not retired"


class TestStoppingTheReminders:
    def test_every_reminder_carries_a_way_to_stop_and_it_works(self, w):
        invited(w, "ava", "dana@example.com", 10)
        remind(w)
        mail = w["rec"].sent[-1]
        url = mailer.stop_url("dana@example.com")
        assert f'href="{url}"' in mail["html"] and url in mail["text"]
        r = w["client"].get(url.replace("https://app.0ffdays.com", ""))
        assert r.status_code == 200 and "will not email this address again" in r.text
        assert mailer.is_suppressed(w["conn"], "dana@example.com")
        w["conn"].execute("UPDATE guardian_invites SET created_at = ?", (G._iso(G._now() - timedelta(days=10)),))
        w["conn"].commit()
        assert remind(w)["sent"] == 0 and len(w["rec"].sent) == 1

    def test_a_forged_link_stops_nobody(self, w):
        token = mailer.stop_token("dana@example.com")
        forged = mailer.stop_token("victim@example.com").split(".")[0] + "." + token.split(".")[1]
        for bad in (forged, "nonsense", token[:-2] + "zz"):
            assert "not valid" in w["client"].get("/api/email/stop", params={"token": bad}).text
        assert not mailer.is_suppressed(w["conn"], "victim@example.com") and not mailer.is_suppressed(w["conn"], "dana@example.com")


# ---------------------------------------------------------------------------
# The athlete's sign-in link, inside the weekly email of a parent who has signed up.
# ---------------------------------------------------------------------------

def signed_up(w, kid, email, yes=True, name="Dana Stone"):
    invite = G.create_invite(w["conn"], w[kid]["id"], w["director"]["id"], email)
    made = G.redeem_invite(w["conn"], invite["code"], name, email=email)
    if yes:
        G.set_consent(w["conn"], w[kid]["id"], made["guardian_id"], G.Scope.PARTICIPATION, True)
    return made


def weekly(w):
    W.send(w["conn"], MONDAY)
    mailer.flush(w["conn"])
    return [m for m in w["rec"].sent if "week in 0FFDAYS" in m["subject"]]


def link_in(mail):
    found = re.search(r"https://app\.0ffdays\.com/app/index\.html\?code=([A-Za-z0-9_-]+)", mail["text"])
    return found.group(1) if found else None


def gets_in(w, code):
    return w["client"].get("/api/me", headers={"Authorization": f"Bearer {code}"}).status_code == 200


def token_hash(w, kid):
    return w["conn"].execute("SELECT token_hash FROM users WHERE id = ?", (w[kid]["id"],)).fetchone()[0]


class TestAParentWhoHasNotPassedTheLinkOn:
    def test_the_weekly_email_carries_a_new_link_that_signs_the_athlete_in(self, w):
        parent = signed_up(w, "ava", "dana@example.com")
        earlier = G.athlete_signin_link(w["conn"], parent["guardian_id"], w["ava"]["id"])["code"]
        w["conn"].execute("UPDATE users SET link_sent_at = NULL, last_seen_at = NULL WHERE id = ?", (w["ava"]["id"],))
        w["conn"].commit()
        (mail,) = weekly(w)
        code = link_in(mail)
        assert code and code != earlier
        assert f'href="https://app.0ffdays.com/app/index.html?code={code}"' in mail["html"], "the link is a real link"
        assert "any sign-in link you were given before no longer works" in mail["text"]
        assert not gets_in(w, earlier) and gets_in(w, code)

    def test_the_families_board_does_not_call_that_the_parent_sending_it(self, w):
        signed_up(w, "ava", "dana@example.com")
        weekly(w)
        assert w["conn"].execute("SELECT link_sent_at FROM users WHERE id = ?", (w["ava"]["id"],)).fetchone()[0] is None

    def test_a_second_run_does_not_kill_the_link_just_sent(self, w):
        signed_up(w, "ava", "dana@example.com")
        code = link_in(weekly(w)[0])
        before = token_hash(w, "ava")
        assert len(weekly(w)) == 1 and token_hash(w, "ava") == before
        assert gets_in(w, code)

    def test_an_athlete_who_is_already_in_is_never_signed_out(self, w):
        parent = signed_up(w, "ava", "dana@example.com")
        code = G.athlete_signin_link(w["conn"], parent["guardian_id"], w["ava"]["id"])["code"]
        assert gets_in(w, code)                                   # the athlete opens it: now signed in
        (mail,) = weekly(w)
        assert link_in(mail) is None and gets_in(w, code)

    def test_no_link_before_a_parent_has_said_yes(self, w):
        signed_up(w, "ava", "dana@example.com", yes=False)
        before = token_hash(w, "ava")
        (mail,) = weekly(w)
        assert link_in(mail) is None and token_hash(w, "ava") == before
        assert "Ava cannot sign in until you say yes to training." in mail["text"]

    def test_two_parents_of_one_athlete_get_one_link_between_them(self, w):
        signed_up(w, "ava", "dana@example.com")
        signed_up(w, "ava", "pat@example.com", yes=False, name="Pat Stone")
        mails = weekly(w)
        codes = [link_in(m) for m in mails if link_in(m)]
        assert len(mails) == 2 and len(codes) == 1 and gets_in(w, codes[0])

    def test_no_link_is_made_for_an_email_that_will_not_go(self, w):
        parent = signed_up(w, "ava", "dana@example.com")
        code = G.athlete_signin_link(w["conn"], parent["guardian_id"], w["ava"]["id"])["code"]
        before = token_hash(w, "ava")
        mailer.set_preference(w["conn"], parent["guardian_id"], mailer.Kind.GUARDIAN_DIGEST, False)
        w["conn"].commit()
        assert weekly(w) == [] and token_hash(w, "ava") == before, "they switched it off: the link they hold must still work"
        mailer.set_preference(w["conn"], parent["guardian_id"], mailer.Kind.GUARDIAN_DIGEST, True)
        w["conn"].execute("UPDATE organizations SET mail_hold = 1 WHERE id = ?", (w["org"],))
        w["conn"].commit()
        assert weekly(w) == [] and token_hash(w, "ava") == before, "email held"
        assert code

    def test_looking_at_the_email_never_makes_a_link(self, w):
        parent = signed_up(w, "ava", "dana@example.com")
        before = token_hash(w, "ava")
        r = w["client"].get(f"/api/parent/athletes/{w['ava']['id']}/week", headers={"Authorization": f"Bearer {parent['token']}"})
        assert r.status_code == 200 and "index.html?code=" not in r.json()["html"] and token_hash(w, "ava") == before
        assert "Each Monday's email brings a new sign-in link" in r.json()["html"]
