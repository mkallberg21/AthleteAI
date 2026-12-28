# Children's privacy register: COPPA, state laws, app stores

Last reviewed: 2026-12-22

One row per obligation: where 0FFDAYS meets it in code, and the test that keeps it met. A weekly watch (below)
reads the rule makers' own pages and opens this file again when one of them changes. This is an engineering
register, not legal advice: every line marked **Counsel** needs a lawyer's answer before it is called done.

Status: **Met** (code and test), **Gap** (we know what to build), **Counsel** (a legal judgement we cannot make).

## COPPA (16 CFR Part 312, as amended in 2025; compliance date April 22, 2026)

| Obligation | Status | Where | Test |
|---|---|---|---|
| A parent agrees before a child under 13 uses the app; a coach cannot agree for them | Met | `offdays/guardians.py` (participation consent) | `tests/test_guardians.py`, `tests/test_family_onboarding.py` |
| The method of consent is "verifiable" | **Counsel** + Gap | The invite link is emailed to the roster's parent address; nothing proves who opened it (README limitation 27, options in `ops/GUARDIAN_VERIFICATION.md`). "Email plus" is allowed only when nothing is disclosed to third parties, and whether the club counts as one is the question for counsel | none yet |
| The notice lists everything collected from a child, why, and who sees it | Met | `offdays/web/static/privacy.html` (health reports and the camera added 2026-12-22) | `tests/test_compliance.py` |
| Whether adding those two rows needs parents told again | **Counsel** | `offdays/web/static/privacy.html` "Changes" section | none |
| The notice names persistent identifiers (the sign-in key on the device, the internet address) and why they are used | Met | `offdays/web/static/privacy.html` (added 2026-12-28, after the FTC's December 22 warning letters on this point) | `tests/test_compliance.py` |
| Internet addresses in the web server's logs and the failed sign-in counter have a stated time limit | **Gap** | `offdays/throttle.py` forgets a quiet address after 15 minutes but only when the next failure is recorded; nginx and container log retention on the server is not written down | none yet |
| Parents can review, delete and withdraw consent | Met | Parent portal; `offdays/web/static/delete-account.html` | `tests/test_guardian_account_deletion.py`, `tests/test_delete_account_page.py` |
| A written retention policy with a time limit for each kind of child data | Met for timings, health reports, the access log and sent mail | `offdays/web/static/privacy.html` "How long we keep it" | `tests/test_compliance.py`, `tests/test_retention_job.py` |
| No keeping a child's data indefinitely | **Gap** | Session results are kept "while the athlete is in a program, and until deleted". Needs a decision: delete them a set time after the athlete's last season ends | none yet |
| Each retention window is enforced by a job that runs | Met | `scripts/run_notifications.py` (hourly, `infra/crontab.offdays`) | `tests/test_compliance.py` |
| Emails that failed to send are kept indefinitely | Gap | `offdays/mailer.py` `prune` drops only sent mail | none yet |
| A written information security program: a named owner, a yearly risk review, testing | **Gap** | `ops/SECURITY.md` lists the controls; it needs the owner, the yearly review and the open items closed (no off-server backup) | `tests/test_security_headers.py` and others for the controls |
| Data is kept to what the job needs (birth year not birthday, no player video, no location) | Met | `offdays/web/static/privacy.html` | `tests/test_no_player_video.py`, `tests/test_api.py` |
| No advertising, no tracking code, no data sold | Met | Pages and the phone app | `tests/test_compliance.py` |
| Biometric data (now personal information): the camera is processed on the phone and body positions are not sent | Met | Request payloads carry counts and timings only | `tests/test_api.py` (TestPrivacy) |
| Encryption in transit, including email to the provider | Met | `offdays/mailer.py` (checked TLS) | `tests/test_mailer.py` |
| A separate consent for disclosing to third parties | Met while nothing is disclosed | `offdays/web/static/privacy.html` "Who else handles the data" | `tests/test_compliance.py` (no tracking code) |

## State laws

These change most often. The watch flags new bills and effective dates; each needs a counsel read before it is
marked met.

| Law or kind of law | Why it may apply | Status |
|---|---|---|
| State privacy laws with minors' rules (for example Connecticut, Colorado, Maryland, Virginia's amendment for children under 13) | Children's data, health data | **Counsel** |
| Consumer health data laws (Washington's My Health My Data Act, Nevada's) | Soreness and pain reports are health data; these laws want their own consent and policy | **Counsel**, high priority |
| New York Child Data Protection Act | Users under 18 in New York | **Counsel** |
| Texas SCOPE Act | Minors in Texas | **Counsel** |
| App store accountability acts (Texas, Utah, Louisiana; California's age signal law from January 1, 2027; Alabama HB161, enforcement paused until its rules are adopted) | The app will be in the stores; the stores pass an age signal developers must honor | **Gap** before store launch |
| Age-appropriate design codes (California, enjoined in court; Maryland; Vermont) | Design duties for minors | **Counsel** |

## App stores

| Obligation | Status | Where | Test |
|---|---|---|---|
| Google Play Families Policy: no ad ID, no location, no hardware identifiers | Met | `mobile-expo/app.json` (`blockedPermissions`) | `tests/test_delete_account_page.py` (TestTheStoreRulesForChildren) |
| Apple 5.1.4: parental consent, no third party ads or analytics | Met | `offdays/web/static/privacy.html` | `tests/test_compliance.py` |
| Account deletion URL | Met | `offdays/web/static/delete-account.html` | `tests/test_delete_account_page.py` |

## The weekly watch

A Hermes job on the operator's PC runs every Monday at 7:00 a.m. Central (`privacy_watch_feed.py` plus an agent
prompt). It:

1. Reads the rule makers' own pages for changes since last week:
   - the Federal Register (new COPPA or children's privacy documents);
   - the eCFR history of 16 CFR Part 312;
   - the FTC's COPPA guidance and FAQ;
   - Google Play's Families Policy and Apple's review guidelines;
   - a state privacy law tracker.
2. Checks the live database, read only, that each retention window is being kept (nothing past its date).
3. Emails a short report to the operator: what changed, what it means for a row above, what to do.
4. When a change needs code or a page edit that makes a promise true, it prepares a draft pull request and stops.
   It never merges, never changes the live service, and never decides a **Counsel** row.

On the first Monday of January, April, July and October it also rereads this whole register, and moves
"Last reviewed" when every row still holds.
