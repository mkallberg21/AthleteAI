# Prospect contact search

The tools that filled the CRM's Prospects list with directors, emails and phone numbers. They run from the
operator's PC, never on the server, and never contact a club.

- `contact_search.mjs`: finds each club's own website, then reads the contacts the club publishes there.
  - `BRAVE=1` uses the Brave Search API. The paid key is read from `~/.offdays/brave_api_key.txt`, which sits outside
    every repo and is never printed.
  - Without `BRAVE=1` it uses free engines. Each engine is dropped at its first block: no CAPTCHA solving and no
    address rotation.
  - `PASS2=1` is the second pass. It re-reads known sites more deeply and searches again, worded differently, for
    clubs with no site found.
  - `READERS` sets how many sites are read at once. `MAX_READS` sets how many clubs are read before it restarts with
    a fresh browser.
  - It is resumable: clubs already in the results file are skipped.
- `contact_apply.py`: writes results into `prospects`. It fills blank fields only, adds a dated source note per club
  saying "Check before contacting", and drops platform emails and placeholder phone numbers.
- `contact_push.sh`: copies results to the server and tests them on a copy of the live database before applying
  them for real.
  - The paths in it point at the operator's PC.
  - The Hermes cron job "Prospect contacts to CRM" runs it.

Rules: contacts come only from each club's own website, and an engine that blocks us is never retried without the
owner's yes.
