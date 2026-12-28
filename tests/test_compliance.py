"""Children's privacy promises that the code must keep, checked on every push.

Each test here pins one line of `ops/compliance/REGISTER.md` (COPPA, the state privacy laws, the store rules). They
do not decide what the law requires; they make sure what the privacy page says stays true as the code changes, and
that a retention window written down somewhere is actually enforced by a job that runs.
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "offdays" / "web" / "static"
REGISTER = ROOT / "ops" / "compliance" / "REGISTER.md"


def words(name: str) -> str:
    return " ".join((STATIC / name).read_text(encoding="utf-8").split())


class TestEveryRetentionWindowIsEnforced:
    """A window on the policy page is a promise. A prune nobody calls breaks it silently (it happened twice)."""

    def test_every_prune_function_has_a_scheduled_caller(self):
        from offdays import access_log, mailer, notifications, staple
        from offdays.store import Store

        hourly = (ROOT / "scripts" / "run_notifications.py").read_text(encoding="utf-8")
        staples = (ROOT / "scripts" / "refresh_staples.py").read_text(encoding="utf-8")
        cron = (ROOT / "infra" / "crontab.offdays").read_text(encoding="utf-8")
        assert "run_notifications.py" in cron and "refresh_staples.py" in (cron + hourly + staples)
        calls = {
            "Store.prune_rep_events": "prune_rep_events()" in hourly,
            "notifications.purge_old_wellness": "purge_old_wellness(" in hourly,
            "access_log.prune": "access_log.prune(" in hourly,
            "mailer.prune": "mailer_prune.prune(" in hourly,
            "staple.prune": "staple_mod.prune(" in staples,
        }
        assert all(calls.values()), {k: v for k, v in calls.items() if not v}
        # A new prune or purge function anywhere in offdays/ must be added above, with its caller.
        found = set()
        for mod, label in ((access_log, "access_log"), (mailer, "mailer"), (notifications, "notifications"),
                           (staple, "staple")):
            for name, fn in inspect.getmembers(mod, inspect.isfunction):
                if fn.__module__ == mod.__name__ and re.match(r"(prune|purge)", name):
                    found.add(f"{label}.{name}")
        found |= {f"Store.{n}" for n, _ in inspect.getmembers(Store, inspect.isfunction) if re.match(r"(prune|purge)", n)}
        # Run at once on a parent's request, not on a timer: withdrawing retention consent (offdays/api.py).
        found -= {"Store.purge_rep_detail"}
        assert found <= set(calls), f"a retention function with no scheduled caller here: {sorted(found - set(calls))}"

    def test_the_policy_page_states_each_window_the_code_enforces(self):
        from offdays import access_log, mailer, wellness
        from offdays.config import CONFIG

        page = words("privacy.html")
        mail_days = inspect.signature(mailer.prune).parameters["days"].default
        backup = (ROOT / "infra" / "backup.sh").read_text(encoding="utf-8")
        m = re.search(r'KEEP_DAYS="\$\{KEEP_DAYS:-(\d+)\}"', backup)
        assert m, "infra/backup.sh sets KEEP_DAYS"
        backup_days = int(m.group(1))
        for needle in (f"pruned after {CONFIG.rep_event_retention_days} days",
                       f"deleted {wellness.RETENTION_DAYS} days after they are marked better",
                       f"kept {access_log.KEEP_DAYS} days",
                       f"deleted {mail_days} days after sending",
                       f"at most {backup_days} days"):
            assert needle in page, needle


class TestTheNoticeListsWhatIsCollected:
    def test_health_reports_and_the_camera_are_on_the_notice(self):
        page = words("privacy.html")
        assert "Soreness or pain an athlete reports" in page
        assert "The camera picture" in page and "is not recorded or sent" in page

    def test_persistent_identifiers_are_on_the_notice(self):
        # COPPA counts a persistent identifier (a sign-in key, an internet address) as personal information.
        # The app keeps a sign-in key on the device and reads the address to throttle guessing
        # (offdays/throttle.py, offdays/access_requests.py), so the notice must say so and say why.
        page = words("privacy.html")
        assert "A sign-in key saved on the phone or computer, and the internet address it connects from" in page
        assert "Never used for advertising" in page

    def test_no_page_loads_tracking_or_advertising_code(self):
        bad = re.compile(r"google-analytics|googletagmanager|gtag\(|connect\.facebook\.net|fbq\(|segment\.(com|io)|"
                         r"mixpanel|hotjar|amplitude|clarity\.ms|doubleclick|adsbygoogle|tiktok\.com/i18n|branch\.io",
                         re.I)
        for page in sorted(STATIC.glob("*.html")) + sorted(STATIC.glob("*.js")):
            text = page.read_text(encoding="utf-8", errors="replace")
            assert not bad.search(text), page.name
            for src in re.findall(r"<script[^>]+src=[\"']([^\"']+)", text):
                assert not src.startswith(("http:", "https:", "//")) or "youtube.com" in src, (page.name, src)

    def test_the_phone_app_carries_no_ads_or_analytics_sdk(self):
        pkg = json.loads((ROOT / "mobile-expo" / "package.json").read_text(encoding="utf-8"))
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        bad = [d for d in deps if re.search(r"analytics|admob|ads|mixpanel|segment|amplitude|branch|appsflyer|"
                                             r"adjust|facebook|tracking-transparency", d, re.I)]
        assert not bad, bad


class TestTheRegisterStaysTrue:
    def test_every_file_the_register_cites_exists(self):
        text = REGISTER.read_text(encoding="utf-8")
        cited = set(re.findall(r"`((?:offdays|tests|scripts|infra|mobile-expo|ops)/[\w./-]+\.(?:py|html|md|json|sh))`", text))
        assert len(cited) >= 15, "the register should point at the code and the tests"
        missing = sorted(c for c in cited if not (ROOT / c).exists())
        assert not missing, missing

    def test_the_register_has_a_review_date(self):
        text = REGISTER.read_text(encoding="utf-8")
        assert re.search(r"Last reviewed: \d{4}-\d{2}-\d{2}", text)
