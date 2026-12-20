# Security: what is in place and what is still open

Read this with `ops/PRODUCTION_CHECKLIST.md`. Each item names the code that does it and the test that holds it.

## In place

| What | Where | Test |
|---|---|---|
| Wrong sign-in codes are slowed, then blocked, per address and per code | `offdays/throttle.py` | `tests/test_throttle.py` |
| Coaches see only their teams; parents only their child; programs are walled off | `Store.staff_can_see_athlete`, `guardians.require_guardianship` | many, on every release |
| Browser protections on every response (no framing by other sites, video players are told the site's name only, camera and microphone for these pages only) | `SECURITY_HEADERS` in `offdays/api.py` | `tests/test_security_headers.py` |
| No public list of routes on the server | `OFFDAYS_API_DOCS=0` in `infra/compose.prod.yaml` | `tests/test_security_headers.py` |
| A sign-in nobody uses stops working after 90 days | `offdays/signin_life.py` | `tests/test_signin_life.py` |
| Staff with a password cannot be reached through their old short code | `offdays/signin_life.py` | `tests/test_signin_life.py` |
| Sign out everywhere, for parents and staff | `offdays/signin_life.py` | `tests/test_signin_life.py` |
| A code by email when staff sign in on a device they have not used before | `offdays/second_step.py` | `tests/test_second_step_and_access_log.py` |
| A record of who opened each player's record, readable by the parent and the director | `offdays/access_log.py` | `tests/test_second_step_and_access_log.py` |
| A weekly check for known-vulnerable libraries | `.github/workflows/security.yml` | runs Mondays |
| A coach cannot remove another team's clip | `retire_clip` in `offdays/api.py` | `tests/test_clip_share.py` |

## Still open

- **Backups off the server.** `OFFSITE` in the crontab line for `infra/backup.sh`, and one restore drill. Needs a
  storage target (see the checklist, section 4). Until then a lost or ransomed server loses the data too.
- **Coaches without a password.** A coach who has never made an email and password still signs in with a short
  code alone, with no second step. The 90 day rule and the guess limits apply. The fix is for each coach to make a
  login (Settings, "Sign in with an email and password"); after that the code stops working.
- **The second step depends on email.** If the mail provider is down at that moment, staff get in on the password
  alone (logged). An authenticator app would remove that dependency; not built.
- **No script rule in the Content-Security-Policy.** The pages carry their scripts inline, so a rule strict enough
  to matter would stop them working. Moving the scripts into files comes first.
- **The phone app's build tools** show 3 moderate advisories (`minimatch`, through Expo's fingerprint tool). They
  are not in the code that ships to a phone. They clear when Expo updates.
- **Nobody outside has tried to break in.** Before going past the pilot, pay for a penetration test by someone who
  did not write this.
- **No written plan for a breach.** One page: who is called, what families are told and when. Children's data
  usually carries notification duties; this belongs with the lawyer's privacy review.
- **The other apps on the same server** were not reviewed. A way in through one of them could reach this data.
- **The firewall** was not checked (needs admin rights on the server).
