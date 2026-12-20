#!/usr/bin/env python3
"""Wipe the pilot (offdays/pilot_wipe.py). Previews unless --go.

    python scripts/wipe_pilot.py                      # what would go, changes nothing
    python scripts/wipe_pilot.py --email              # the same, emailed to the master admins' alert addresses
    python scripts/wipe_pilot.py --on 2027-01-01 --go # the scheduled run: does nothing on any other UTC day

Scheduled in infra/crontab.offdays, right after a backup. Runs once: a second --go refuses.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from html import escape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from offdays import enrollment, mailer, pilot_wipe  # noqa: E402
from offdays.config import CONFIG  # noqa: E402
from offdays.db import connect  # noqa: E402


def _email(conn, subject: str, text: str) -> None:
    html = "<div style=\"font-family:Arial,sans-serif;font-size:15px\">" + "".join(
        f"<p>{escape(p)}</p>" for p in text.split("\n\n")) + "</div>"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    ids = []
    for r in enrollment.recipients(conn):
        made = mailer.enqueue(conn, to_email=r["email"], subject=subject, html=html, text=text,
                              kind=mailer.Kind.TRANSACTIONAL, dedupe_key=f"pilot_wipe:{stamp}:{r['email']}",
                              from_name="0FFDAYS")
        if made is not None:
            ids.append(made)
    if ids:
        print("mail:", mailer.flush(conn, only_ids=ids))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=None)
    ap.add_argument("--on", default=None, help="only act on this UTC date (YYYY-MM-DD)")
    ap.add_argument("--go", action="store_true", help="actually wipe")
    ap.add_argument("--email", action="store_true", help="email the preview or the result to the operator")
    args = ap.parse_args()

    today = datetime.now(timezone.utc).date().isoformat()
    if args.on and args.on != today:
        print(f"{today}: not {args.on}, nothing to do")
        return 0
    conn = connect(Path(args.db) if args.db else None)
    conn.execute("PRAGMA busy_timeout = 30000")
    if not args.go:
        p = pilot_wipe.preview(conn)
        print(json.dumps(p, indent=1))
        if args.email:
            _email(conn, *pilot_wipe.summary_text(p, preview_only=True))
        return 0 if not p["unclassified"] else 1
    if pilot_wipe.done_at(conn):
        print(f"already wiped at {pilot_wipe.done_at(conn)}; nothing to do")
        return 0
    try:
        result = pilot_wipe.wipe(conn, CONFIG.uploads_dir)
    except pilot_wipe.WipeError as exc:
        print(f"WIPE REFUSED: {exc}")
        if args.email:
            _email(conn, "0FFDAYS: the pilot wipe did not run", f"Nothing was changed. Reason: {exc}")
        return 1
    print(json.dumps({k: v for k, v in result.items() if k != "before"}, indent=1))
    if args.email:
        _email(conn, *pilot_wipe.summary_text(result, preview_only=False))
    return 0 if result["integrity"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
