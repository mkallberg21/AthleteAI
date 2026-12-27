# Customers (the operator's CRM)

The **Customers** tab is the first thing on the master admin page (`/admin`). It is for the operator only.

## What fills it

Nothing is typed in to keep it current. A program appears the moment a director presses **Start a program**, and
everything the director adds rolls up under it:

| Comes from | Shown as |
|---|---|
| Start a program (name, sport, director) | The program, its sport, the director's name, email and phone |
| Create a team, add a coach | Teams, with their coaches; the coaches with email, phone, teams and when last seen |
| Roster upload, typed roster, Add a player | Players per team (jersey, position, parent joined, trained in two weeks) |
| Parent columns in the roster, parents who join | Parents with email, phone, player, team, joined or not, and their own marketing answer |
| Training | Athletes who trained this week, sessions this week against last week |
| Invoices (Money tab) | Billing status on each program |

The operator adds two things by hand: **notes** (signed with the admin's name) and a **follow-up date**.

## Stages

Signed up, Setting up (has a team), Roster in, Families joining (a parent has joined), Training (someone trained in
the last 14 days), Gone quiet (trained before, nobody in 14 days).

## Needs a call

A program is flagged, and listed first, when:

* a follow-up you set is due;
* an invoice is overdue;
* it signed up 3 days ago and has no team;
* it has had teams for 7 days and no roster;
* its roster has been in for 7 days and no parent has joined;
* parents joined 7 days ago and nobody has trained;
* nobody has trained in 14 days;
* training fell by more than half against last week (from at least 5 sessions);
* it has a roster but no season dates, so it cannot be invoiced;
* its season ends within 30 days (time to talk about next season).

The thresholds are constants at the top of `offdays/crm.py`.

## By sport

One row per sport the directors picked: programs, how many are training, teams, coaches, athletes, athletes who
trained this week, parents joined, and money paid. Tapping a sport filters the program list to it.

## Download contacts

A spreadsheet of every director, coach and parent, cut by the sport filter. Parents carry their own marketing
answer (yes / no / not asked). **Only a yes may be contacted about anything other than their child's training**; a
sponsor or partner message to a parent who did not say yes is a TCPA problem, not a tone problem. Staff read "n/a".

## Rules

* Operator only: every route is behind the master admin door; a director's sign-in is refused. No other route reads
  `crm_notes` or `crm_accounts` (pinned by `tests/test_crm.py`).
* Looking changes nothing in any program.
* Programs named "UI health..." (the automatic UI check's throwaways) are not customers and are left out.

## Invoices sent automatically (wire)

When a director confirms every team (Teams tab, "All your teams"), and the wire instructions are filled in on the
Money tab, the season invoice is made at once: athletes x season days x the per athlete per day rate. It is kept as a
PDF under the program (Customers, open the program, Invoices) and emailed to the director with a copy to you. The
email body has no bank details; they are only on the attached PDF, with a line to call your number before wiring.

* One season invoice per program. Players added later are a catch-up invoice on the Money tab.
* Mark it paid on the Money tab when the wire lands. Past its due day and unpaid, it shows Overdue.
* "Send" on a wire invoice emails the same kept PDF again.
* No wire instructions, or no director email: nothing is sent, and your confirmation email says why.

## Prospects (clubs not signed up yet)

The Prospects tab on the master admin page (`offdays/prospects.py`). A sheet comes in as a CSV (Google Sheets: File,
Download, Comma separated values; or the Import box). Columns read when present: Program/Club/Name (needed), Tier,
Ranked teams, States, Director, Director email, Phone, Website.

* Pick the sport for each sheet (a club on two sports' lists is two prospects) and Boys only / Girls only for a
  one-sided tab (Lacrosse Boys, Lacrosse Girls). `Size signal` and `What the size signal means` are read too.
* One row per club. The same name spelled twice ("Cityside" / "CitySide", "Delco" / "DELCO LC") is joined: ranked
  teams added, the better tier kept. The same name in states that do not overlap stays two clubs.
* Importing again refreshes the size number and fills anything still blank. Status, notes, dates, tier, states and
  every contact already on a row are kept, and a club renamed by hand is still matched.
* Status: Not contacted, Reached out, In conversation, Signed up, Not interested. "Reached out today" sets the date.
* A club whose name matches a program on the customer list shows as signed up by itself; nothing is stored, so the
  launch wipe cannot attach a prospect to the wrong program.
* Social media: each club has Facebook, Instagram, X, TikTok, YouTube and LinkedIn. Type a link or an @handle in the
  club's form, or import a sheet with those columns (it fills only what is blank). "Find links" reads each club's own
  home page for links to its accounts (`offdays/socials.py`), best prospects first, 40 at a time while the page is
  open; each website is read once. Found links never overwrite typed ones, a typed blank hides a wrong one, and an
  account found on 4 or more different club sites (a league's or the site builder's) is not shown. The server only
  reads public http/https pages on standard ports, follows at most 4 redirects and stops at 1.5 MB or 8 seconds.
  "Has social media" filters the list; the CSV export has a column per platform.
* Nothing on this tab sends anything. The list is kept by the launch wipe (`pilot_wipe.KEEP`).

## The pilot wipe (January 1 2027)

The pilot's programs and people are removed at 00:30 Central on January 1 2027 so the customer list starts empty
at launch (`offdays/pilot_wipe.py`, `scripts/wipe_pilot.py`, scheduled in `infra/crontab.offdays`). A heads up with
the counts is emailed on December 30 at 9am Central. The wipe runs only after the nightly backup script succeeds,
refuses to run twice, and refuses if any table is unclassified. Kept: master admins and their alert email, the wire
instructions, video suggestions, the TV schedule, the do-not-email list. Preview any time, changing nothing:

    podman exec offdays_app_1 python scripts/wipe_pilot.py

To call it off, delete the two wipe lines from `infra/crontab.offdays` and deploy.
