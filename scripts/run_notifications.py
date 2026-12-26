#!/usr/bin/env python3
"""Generate and deliver notifications. Run this on a schedule.

    # once an hour is plenty -- every generator dedupes, so extra runs are free
    0 * * * *  cd /srv/offdays && python scripts/run_notifications.py

Safe to run as often as you like: every rule carries a dedupe key, so an
athlete gets one "streak at risk" per day no matter how many times this fires.

Web Push activates only when OFFDAYS_VAPID_PUBLIC_KEY and
OFFDAYS_VAPID_PRIVATE_KEY are set and `pywebpush` is installed. Without them
notifications still generate and appear in the in-app feed -- nothing about the
product depends on a third-party service being configured.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from offdays import notifications as notify  # noqa: E402
from offdays.config import CONFIG  # noqa: E402
from offdays.db import connect, init_db  # noqa: E402


def build_channels(quiet: bool) -> list[notify.Channel]:
    channels: list[notify.Channel] = []
    if CONFIG.vapid_private_key and CONFIG.vapid_public_key:
        channels.append(
            notify.WebPushChannel(CONFIG.vapid_private_key, CONFIG.vapid_email)
        )
    if not quiet:
        # Always last, so it records what push could not deliver.
        channels.append(notify.LogChannel())
    return channels


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=None, help="database path (defaults to config)")
    parser.add_argument(
        "--generate-only", action="store_true", help="create notifications but do not deliver"
    )
    parser.add_argument("--quiet", action="store_true", help="suppress the log channel")
    parser.add_argument(
        "--digest", action="store_true",
        help="send the weekly coach digest now, whatever day it is",
    )
    parser.add_argument(
        "--no-email", action="store_true",
        help="compose digests and post them in-app without queueing or sending mail",
    )
    parser.add_argument(
        "--flush-only", action="store_true",
        help="skip generation; only attempt delivery of what is already queued",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(levelname)s %(message)s",
    )

    conn = connect(Path(args.db) if args.db else None)
    # Applies any pending migrations: a database created by an older
    # release will not have the tables this job reads.
    init_db(conn)

    if args.flush_only:
        from offdays import mailer

        stats = mailer.flush(conn)
        print(
            f"mail: {stats['sent']} sent, {stats['retrying']} retrying, "
            f"{stats['failed']} failed, {stats['suppressed']} suppressed"
        )
        return 0

    made = notify.run_all(conn)
    total = sum(made.values())
    print(f"generated {total}: " + ", ".join(f"{k}={v}" for k, v in made.items()))

    # Health data about a child is not kept because it might be interesting
    # later. Only resolved reports are eligible; an open one is a live thing
    # about a body that still hurts.
    purged = notify.purge_old_wellness(conn)
    if purged:
        print(f"purged {purged} wellness rows past the retention window")

    # Per-rep timings are only needed to review a session's integrity, and
    # the privacy policy says they go after 45 days. The method existed and
    # nothing ever called it, so the promise was not being kept.
    from offdays.store import Store

    pruned = Store(conn).prune_rep_events()
    if pruned:
        print(f"pruned {pruned} per-rep timings past the retention window")

    # The weekly report goes out on Monday morning by the program's clock, and on a later day of the week if
    # Monday's run did not happen (notify.coach_digests_due). One scheduled job to configure, and deduped by week
    # so running it twice is harmless.
    if args.digest or notify.coach_digests_due(conn):
        result = notify.send_coach_digests(conn, dry_run=args.no_email)
        print(
            f"digests: {result['composed']} composed, {result['queued']} queued, "
            f"{result['not_queued']} not queued"
        )
        # Each parent's email about their own child's week goes with it: same morning, same week. Its own try, so
        # a fault in one family's email never costs the coaches theirs; deduped, so the next run picks it up.
        try:
            from offdays import parent_weekly

            sent = parent_weekly.send(conn, dry_run=args.no_email)
            print(f"parent weeks: {sent['composed']} composed, {sent['queued']} queued, {sent['not_queued']} not queued")
        except Exception as exc:  # noqa: BLE001
            print(f"parent weeks failed: {exc!r}")
        # And a new invite for every family that has still not signed up (offdays/weekly_invites.py).
        try:
            from offdays import weekly_invites

            again = weekly_invites.send(conn, dry_run=args.no_email)
            print("weekly invites: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in again.items()))
        except Exception as exc:  # noqa: BLE001
            print(f"weekly invites failed: {exc!r}")

    # The weekly challenge, each team's weekly goal and anything earned and not yet handed over (offdays/challenges.py).
    # Every tick, not only Monday: it is deduped by week, and a team made on a Wednesday gets its week then.
    try:
        from offdays import challenges

        swept = challenges.sweep(conn)
        if any(swept.values()):
            print("challenges: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in swept.items()))
    except Exception as exc:  # noqa: BLE001
        print(f"challenges failed: {exc!r}")

    # Game of the week (offdays/game_watch.py): reads the TV schedule, picks, tells the directors, sends. Does
    # nothing at all while no program or team has it on.
    try:
        from offdays import game_watch

        watched = game_watch.sweep(conn)
        if any(watched.values()):
            print("game of the week: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in watched.items()))
    except Exception as exc:  # noqa: BLE001
        print(f"game of the week failed: {exc!r}")

    # The operator's morning email: programs whose director confirmed every team, to invoice (offdays/enrollment.py).
    # Queued here, once a day per admin, and sent by the flush just below.
    try:
        from offdays import enrollment

        from offdays import wire_invoice

        late = wire_invoice.mark_overdue(conn)
        if late:
            print(f"wire invoices now overdue: {late}")
        ready = enrollment.daily(conn, dry_run=args.no_email)
        if ready["queued"]:
            print(f"ready to invoice: {ready['programs']} programs, emailed {ready['queued']} admins")
    except Exception as exc:  # noqa: BLE001
        print(f"ready to invoice failed: {exc!r}")

    # Delivery runs on every tick, not just Monday. Queueing and sending are
    # separate steps so a retry does not have to wait a week for the next
    # scheduled composition.
    if not args.no_email:
        from offdays import mailer

        stats = mailer.flush(conn)
        if any(stats.values()):
            print(
                f"mail: {stats['sent']} sent, {stats['retrying']} retrying, "
                f"{stats['failed']} failed, {stats['suppressed']} suppressed"
            )

    # Copies of sent email name parents and children. The policy page says they go after 90 days; like the
    # per-rep timings, the method existed and nothing called it (tests/test_compliance.py pins a caller now).
    try:
        from offdays import mailer as mailer_prune

        dropped = mailer_prune.prune(conn)
        if dropped:
            print(f"pruned {dropped} sent emails past the retention window")
    except Exception as exc:  # noqa: BLE001
        print(f"mail prune failed: {exc!r}")

    try:
        from offdays import access_log

        access_log.prune(conn)
    except Exception as exc:  # noqa: BLE001
        print(f"access log prune failed: {exc!r}")

    # Alerts to phones that have the app (offdays/app_push.py). Daytime only; what is held goes in the morning.
    try:
        from offdays import app_push

        pushed = app_push.dispatch(conn)
        if any(pushed.values()):
            print("app push: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in pushed.items()))
    except Exception as exc:  # noqa: BLE001
        print(f"app push failed: {exc!r}")

    if args.generate_only:
        return 0

    channels = build_channels(args.quiet)
    if not channels:
        print("no delivery channels configured; notifications remain in the in-app feed")
        return 0

    sent = notify.dispatch(conn, channels)
    pushed = "web push + log" if len(channels) > 1 else type(channels[0]).__name__
    print(f"delivered {sent} via {pushed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
