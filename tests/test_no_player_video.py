"""No video from a player, to anyone, with no exception.

A player could once send a coach one clip they chose, where a parent had turned that on. The owner took it out: the
home page said the video never leaves the phone, and the product should mean it. These tests keep it out. A coach
adding film for a team (a link, or the coach's own file) is a different thing and is still there.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays import guardians, i18n
from offdays.api import app
from offdays.db import connect
from offdays.entitlements import FEATURES
from offdays.store import Store

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "offdays" / "web" / "static"


def page(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def words(name: str) -> str:
    """The page as a reader sees it: no tags, no scripts, one space between words."""
    html = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", page(name))
    text = re.sub(r"<[^>]+>", " ", html)
    for entity, char in (("&rsquo;", "'"), ("&nbsp;", " "), ("&amp;", "&")):
        text = text.replace(entity, char)
    return " ".join(text.split())


@pytest.fixture
def client(tmp_path):
    api_module._store = Store(connect(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    api_module._store = None


class TestNothingTakesAPlayersVideo:
    #: The only routes that take a file: a program's logo, and a coach's own film for a team.
    FILES_ALLOWED = {("post", "/api/org/logo"), ("post", "/api/coach/clips/file")}

    def test_the_routes_that_carried_a_clip_are_gone(self, client):
        every = {r.path for r in app.routes}
        for gone in ("/api/clips", "/api/clips/{clip_id}", "/api/coach/clips-shared",
                     "/api/coach/clips-shared/{clip_id}/video", "/api/parent/athletes/{athlete_id}/clips",
                     "/api/parent/athletes/{athlete_id}/clips/{clip_id}/video"):
            assert gone not in every, gone

    def test_sending_one_anyway_is_refused(self, client):
        r = client.post("/api/clips", json={"data": "AAAA", "mime": "video/webm"})
        assert r.status_code in (404, 405)
        assert client.get("/api/coach/clips-shared").status_code in (404, 405)

    def test_only_staff_routes_take_a_file(self):
        source = (ROOT / "offdays" / "api.py").read_text(encoding="utf-8")
        taking = []
        for block in source.split("\n@app.")[1:]:
            route = re.match(r'(\w+)\("([^"]+)"', block)
            if route and "UploadFile = File(" in block:
                taking.append((route.group(1), route.group(2)))
        assert set(taking) == self.FILES_ALLOWED, taking
        assert source.count("UploadFile = File(") == len(self.FILES_ALLOWED), "a new route takes a file"
        for _, path in taking:
            block = source[source.index(f'"{path}"'):][:1500]
            assert "Depends(_staff)" in block or "Depends(_director)" in block, f"{path} is not staff only"

    def test_no_table_holds_one(self, client):
        conn = api_module._store.conn
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not {"shared_clips", "shared_clip_views"} & tables

    def test_a_database_that_had_clips_loses_them(self, tmp_path):
        path = tmp_path / "old.db"
        old = Store(connect(path)).conn
        old.execute("CREATE TABLE shared_clips (id INTEGER PRIMARY KEY, athlete_id INTEGER, bytes BLOB NOT NULL)")
        old.execute("CREATE TABLE shared_clip_views (id INTEGER PRIMARY KEY, clip_id INTEGER)")
        old.execute("INSERT INTO shared_clips(athlete_id, bytes) VALUES (1, ?)", (b"\x1aE\xdf\xa3" + b"x" * 64,))
        old.commit()
        old.close()
        conn = Store(connect(path)).conn
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert not {"shared_clips", "shared_clip_views"} & tables


def family(store):
    """(athlete id, guardian id) for one player with one parent."""
    org = store.create_org("Northshore")
    athlete = store.create_user(org, "athlete", "Riley Park")["id"]
    invite = guardians.create_invite(store.conn, athlete, created_by=athlete)
    person = guardians.redeem_invite(store.conn, invite["code"], "A Parent")
    store.conn.commit()
    return athlete, person["guardian_id"]


class TestThereIsNoPermissionForIt:
    def test_a_parent_is_not_asked(self):
        for kind in ("program", "family"):
            for locale in ("en", "es"):
                for key, label, why in guardians.scopes_for(kind, locale):
                    assert key != "coach_video"
                    assert "clip" not in (label + why).lower() and "enviar" not in (label + why).lower(), key
        assert not [k for k in i18n.STRINGS if "coach_video" in k]

    def test_it_cannot_be_granted(self, tmp_path):
        store = Store(connect(tmp_path / "g.db"))
        athlete, parent = family(store)
        with pytest.raises(guardians.GuardianError):
            guardians.set_consent(store.conn, athlete, parent, "coach_video", True)
        assert "coach_video" not in guardians.current_consents(store.conn, athlete)

    def test_an_old_yes_gives_nothing(self, tmp_path):
        """One family said yes while the feature existed. That row is history, and it opens nothing."""
        store = Store(connect(tmp_path / "h.db"))
        athlete, parent = family(store)
        store.conn.execute(
            "INSERT INTO consents(athlete_id, guardian_id, scope, granted, granted_at, policy_version, method) "
            "VALUES (?,?,?,?,?,?,?)", (athlete, parent, "coach_video", 1, "2026-10-01T00:00:00+00:00", "1", "portal"))
        store.conn.commit()
        assert "coach_video" not in guardians.current_consents(store.conn, athlete)
        assert not [d for d in guardians.consent_detail(store.conn, athlete) if d["scope"] == "coach_video"]

    def test_it_is_not_something_a_family_buys(self):
        assert "shared_clips" not in {f.key for f in FEATURES}


class TestNoScreenOffersIt:
    def test_the_training_screen_has_no_send_button(self):
        capture = page("capture.html")
        assert "review-send" not in capture and "/api/clips" not in capture
        assert "Send this one to my coach" not in capture

    def test_a_player_cannot_keep_a_video_of_themselves_either(self):
        """Self-review was removed: no recording is made, so none can be saved or sent."""
        capture = page("capture.html")
        assert "Save to my phone" not in capture and "new SessionRecorder" not in capture
        review = page("review.js")
        assert "fetch(" not in review and "api(" not in review, "review.js stays off the network"

    def test_the_dashboard_has_no_clips_from_players(self):
        coach = page("coach.html")
        assert "clips-shared" not in coach and "shared-clips" not in coach and "Clips sent to you" not in coach

    def test_a_coach_can_still_add_film_for_a_team(self):
        coach = page("coach.html")
        assert "/api/coach/clips'" in coach and "/api/coach/clips/file" in coach

    def test_the_parent_page_has_no_clips_panel(self):
        parent = page("parent.html")
        assert "data-clips" not in parent and "Clips they have sent" not in parent and "/clips" not in parent


class TestThePagesSayTheSame:
    def test_the_privacy_policy_has_no_exception(self):
        text = words("privacy.html")
        assert "An athlete's video is not uploaded." in text
        assert "There is no way in the app for an athlete to send video to a coach." in text
        assert "They never see an athlete's video." in text
        for gone in ("One exception", "clip sharing", "Shared clips", "A short video clip", "unless a clip"):
            assert gone.lower() not in text.lower(), gone

    def test_the_privacy_policy_still_tells_the_truth_about_a_coachs_film(self):
        text = words("privacy.html")
        assert "A video a coach chooses to upload for film study" in text
        assert "YouTube" in text

    def test_the_help_page_has_no_exception(self):
        text = words("support.html")
        assert "Athletes cannot record or send video of themselves" in text
        assert "exception" not in text

    @pytest.mark.parametrize("rel", ["mobile/STORE_LISTING.md", "mobile/APP_STORE_ANSWERS.md", "mobile/REVIEWER_NOTES.md",
                                     "scripts/pilot_brochure.py", "offdays/portability.py"])
    def test_nothing_else_we_hand_out_describes_it(self, rel):
        text = (ROOT / rel).read_text(encoding="utf-8").lower()
        for gone in ("clip sharing", "one exception", "single exception", "chooses to send", "chose to send",
                     "whether a clip may be sent"):
            assert gone not in text, (rel, gone)


class TestTheCameraNeverRecords:
    """No video of a child is made at all, not even one kept on the phone.

    The training page once recorded each session to memory so the athlete
    could watch it back and save the file. A saved file is a video of a child
    that can be sent anywhere, and every page says the camera never records,
    so the recording is gone. review.js keeps only the pose helpers.
    """

    def test_the_training_page_makes_no_recording(self):
        html = page("capture.html")
        for banned in ("new SessionRecorder", "new MediaRecorder", "Save to my phone", "review-save"):
            assert banned not in html, banned
        assert "link.download" not in html

    def test_no_athlete_page_can_record(self):
        for name in ("capture.html", "index.html", "parent.html", "help.html"):
            assert "MediaRecorder" not in page(name).replace("browser without MediaRecorder", ""), name

    def test_the_old_promise_is_gone_everywhere_a_family_reads(self):
        old = re.compile(r"video (never leaves|stays on)", re.I)
        for name in ("index.html", "parent.html", "capture.html", "support.html", "help-menu.json",
                     "manifest.webmanifest"):
            assert not old.search(page(name)), name
        for rel in ("offdays/invites.py", "offdays/onboarding.py", "offdays/i18n.py",
                    "offdays/assets/parent_guide/guide.html", "ops/help-menu.md",
                    "mobile/STORE_LISTING.md", "mobile/APP_STORE_ANSWERS.md", "mobile-expo/app.json"):
            assert not old.search((ROOT / rel).read_text(encoding="utf-8")), rel

