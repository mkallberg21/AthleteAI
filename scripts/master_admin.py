#!/usr/bin/env python3
"""Make, list or revoke a 0FFDAYS master admin. Run on the server; the key is shown once and never stored.

    podman exec -it offdays_app_1 python scripts/master_admin.py add "Matt Kallberg"
    podman exec -it offdays_app_1 python scripts/master_admin.py invite "Finn Kallberg" finn@example.com
    podman exec -it offdays_app_1 python scripts/master_admin.py reinvite 3
    podman exec -it offdays_app_1 python scripts/master_admin.py list
    podman exec -it offdays_app_1 python scripts/master_admin.py revoke 2

A master admin can open https://app.0ffdays.com/app/admin.html with their key and look at every program on the
platform (see offdays/master.py). There is no sign-up page and no reset by email on purpose: a lost key is revoked
here and a new one made.

`invite` makes a master admin who signs in with an email and a password instead of a key (offdays/master_login.py):
they are emailed a link that works once for 72 hours to choose their password, and every new device asks for a code
sent to the same email. The link is never printed. `reinvite` sends a fresh one, for a forgotten password. Revoking ends that person's access at once, including any program they have open.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from offdays import master  # noqa: E402
from offdays import master_login  # noqa: E402
from offdays import passwords  # noqa: E402


def _send_invite(conn, made) -> int:
    link = master_login.invite_link(made["token"])
    sent = master_login.send(conn, made["email"], master_login.compose_invite(made["name"], link), "master_invite")
    if sent:
        print(f"Emailed {made['email']} a link to choose a password. It works once, for "
              f"{master_login.INVITE_HOURS} hours.")
        return 0
    print(f"The email to {made['email']} did not go. Send a fresh link with: master_admin.py reinvite {made['id']}")
    return 1


def main(argv: list[str], conn=None) -> int:
    if conn is None:
        from offdays.config import CONFIG
        from offdays.db import connect

        conn = connect(CONFIG.db_path)
        conn.execute("PRAGMA busy_timeout = 30000")
    args = argv[1:]
    if len(args) == 2 and args[0] == "add":
        try:
            made = master.add(conn, args[1])
        except master.MasterError as exc:
            print(exc)
            return 2
        print(f"{made['name']} is now a master admin (number {made['id']}).")
        print("Their key, shown this once. Keep it in a password manager; it cannot be shown again:")
        print()
        print(f"    {made['key']}")
        print()
        print("They sign in at /app/admin.html. To end their access: master_admin.py revoke", made["id"])
        return 0
    if len(args) == 3 and args[0] == "invite":
        try:
            made = master_login.invite(conn, args[1], args[2])
        except (master.MasterError, master_login.LoginError, passwords.PasswordError) as exc:
            print(exc)
            return 2
        print(f"{made['name']} is now a master admin (number {made['id']}), signing in as {made['email']}.")
        return _send_invite(conn, made)
    if len(args) == 2 and args[0] == "reinvite" and args[1].isdigit():
        try:
            made = master_login.reinvite(conn, int(args[1]))
        except master_login.LoginError as exc:
            print(exc)
            return 2
        return _send_invite(conn, made)
    if args == ["list"]:
        rows = master.everyone(conn)
        if not rows:
            print("No master admins yet.")
        for r in rows:
            state = f"revoked {r['revoked_at'][:10]}" if r["revoked_at"] else "active"
            used = f", last used {r['last_used_at'][:10]}" if r["last_used_at"] else ", never used"
            login = conn.execute("SELECT email, pw_hash FROM master_logins WHERE admin_id = ?", (r["id"],)).fetchone()
            how = (f", signs in as {login['email']}" + ("" if login["pw_hash"] else " (invited, no password yet)")
                   if login else ", key")
            print(f"{r['id']:>3}  {r['name']}  ({state}, made {r['created_at'][:10]}{used}{how})")
        return 0
    if len(args) == 2 and args[0] == "revoke" and args[1].isdigit():
        if master.revoke(conn, int(args[1])):
            print(f"Master admin {args[1]} is revoked. Their key and anything they had open stopped working.")
            return 0
        print(f"No active master admin with number {args[1]}. Use: master_admin.py list")
        return 2
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
