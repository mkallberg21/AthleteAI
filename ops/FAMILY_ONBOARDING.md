# Family onboarding: roster to first session

## The director's kickoff (the order it happens)

1. **Sign up** on the public page: program name, sport, their own name. The
   director code is shown once and is their standing sign-in.
2. **Teams** -- one per squad, from the dashboard.
3. **Coaches** -- `POST /api/coach/staff` (Coaches card, "Add a coach"): name,
   email, teams. Each coach is emailed a standing sign-in link
   (`invites.compose_staff`). No email = the code is shown once to read out.
4. **Roster with a Parent Email column** -- import into a team. Every parent
   is emailed an invite on import (`invite_guardians` defaults on).

**No SMTP on the server (the pilot's starting state):** nothing is queued and
nothing claims to be sent (`invites.deliver` returns False). Every invite --
roster import, single invite, Nudge, new coach -- comes back with `link`,
`subject` and `text`, and the dashboard shows a "Send these from your own
email" block: one `mailto:` per parent with to/subject/body filled in, a Copy
per message, and Copy all. The director sends from his own account. Turning
on Resend (`scripts/setup_resend.py`) makes the same invites go out on their
own with no other change.

**How the director meets these steps (the setup flow).** A new director is walked through them one
question per screen, with a step bar and one big Next, and nothing else on the page. In order: how the
program reaches them, badge (optional), season dates, **teams**, **coaches**, **rosters**, **email to
parents** (optional), send the invites. A club with a dozen squads does not make a dozen forms:

- **Teams** takes one name per line (or commas, or a paste from a sheet). Repeats and teams that already
  exist are left out and listed with the reason; at most 60 per paste.
- **Coaches** shows one row per team that has no coach: a name and an email. The same email on two
  teams is one person with one sign-in and no second code; two people who share only a name stay two
  people. A team left blank can wait, so this step can be skipped.
- **Rosters** is the same roster card as always (TeamSnap, SportsEngine, a file, or typing), one team at
  a time, with "n of m teams have players" under it.
- **Email to parents** only shows the hold (see the next section). The flow never releases it for the
  director.

The flow adds no server route. Each team goes through `POST /api/teams` and each coach through
`POST /api/coach/staff`, the routes the one-team form already used, so a team or coach made either way
is identical. The decisions (which names, which coaches, who is the same person) are in
`offdays/web/static/setup_flow.js`, tested by `tests/js/setup_flow.test.mjs` and `tests/test_setup_flow.py`.

**After setup: the Home tab.** The dashboard opens on Home, not on a stack of cards. It is a view over data the program
already holds, and adds nothing that is stored.

- **All teams:** one row per team: its coach, "n of m training", a status (all training, n not training yet, no coach,
  no players yet) and when it last trained. Above the rows, a short list of what needs a person: families not training
  yet, teams with no coach or no players, coaches who have never signed in or have been quiet for two weeks, scanned
  videos waiting for a decision (director only), sessions held for a look. Each line has a button to the place that fixes it.
- **One team:** its players ranked by full name, everyone included. Players with nothing done share one rank at the
  bottom, with the stage their family is at and whose move it is. Its coaches, when each last opened the app, and how
  many videos each added in 30 days.
- **One player:** where the family is, the parent's contact, rank and XP for the window, recent sessions, and
  "Send the invite again" (the same path as the Families card; while the hold is on it hands over a Send email link and
  never says "sent").
- **Coaches** (director): who is coaching what, who has signed in, who is adding videos.

Everything else is still on its tab (Today, Families, Teams, Settings). Rankings and names are staff only; a coach
sees only their own teams and players. Routes: `GET /api/coach/overview`, `/overview/team/{id}`,
`/overview/player/{id}`, `/overview/coaches` (`offdays/overview.py`). Staff sign-ins are now stamped once a day, like
athletes', so "has not signed in" is real. Tests: `tests/test_director_home.py`; walk: `walk-director-home.mjs`.

**An athlete lost access.** The parent can send a new link any time, from their own portal, with no one at the club
involved. It is the first thing under the athlete's name: "Send <first> a new sign-in link" (`POST
/api/guardians/athlete-link/{id}`). It gives a link to text, email, share or copy. Each new link replaces the last
everywhere, so a link that went astray or a lost phone is dealt with in one tap, and it is the same athlete with the
same history. It needs the parent's yes to training first, and only that child's parent can do it (not the athlete, not
a coach). What the athlete sees on a dead link: "This link does not work any more. Ask your coach to let you in below, or ask your parent to send you a new one." A director can see who has not signed in from the Home tab (Player page) and nudge the parent, but cannot mint an
athlete's link: a child's sign-in is the parent's to hand out.

From here the system runs it: parents sign up and say yes, send the kid the
link, the kid trains. The Families card shows every family's stage and a
Nudge for parents who have not opened the invite. `onboarding.PROGRAM_STEPS`
is this list, in this order.

How a new program gets from "here is our roster" to a child recording a
drill, with the parent in the loop, and with the coach doing nothing after
the upload.

Code: `offdays/invites.py` (the email), `guardians.create_invite` /
`guardians.athlete_signin_link`, `Store.apply_import` in `offdays/store.py`,
routes `/api/coach/roster/import`, `/api/coach/guardian-invites`,
`/api/guardians/redeem`, `/api/guardians/consent`,
`/api/guardians/athlete-link/{athlete_id}`. Pages: `index.html` (sign-up),
`parent.html` (consent + sign-in link), `coach.html` (import + slips).
Tests: `tests/test_family_onboarding.py`.

---

## The chain

```
coach uploads roster CSV (with a Parent Email column)
        │
        ▼
import creates athletes + one guardian invite per parent email
        │  invite email queued (transactional, deduped per invite)
        │  hourly job sends it; coach's "Invites" list shows queued / sent / failed
        ▼
parent taps the link  →  /app/index.html?invite=CODE
        │  code pre-filled; parent types their name; "Create parent account"
        ▼
parent portal: "Decide whether Jordan can train"  →  tick participation
        │  (the consent gate switches on the moment a parent is linked)
        ▼
"Send Jordan their sign-in link"  →  Copy / Share / Text / Email
        │  /app/index.html?code=CODE -- the athlete's standing sign-in code,
        │  reusable on any phone all season, until a parent issues a new one
        ▼
child taps it on their own phone  →  signed in  →  home screen (drills, film, badges)
```

Each arrow is a real join and each was previously broken: the invite was
stored but never sent; the sign-up buttons had no handlers after the
re-skin; the athlete's claim code was only on the coach's printed slip, and a parent on a tablet had nothing to forward to a phone.

## What the coach does

1. **Roster card → upload CSV.** Include a `Parent Email` column (see
   `ops/ROSTER_SYNC.md` for every header the parser accepts). Preview, then
   import. **No file?** Choose **Type it in** instead: one block per player
   (a line per player on a laptop), or paste rows copied from a spreadsheet,
   an email or notes. It builds the same CSV in the browser
   (`offdays/web/static/roster_entry.js`) and sends it to the same preview and
   the same import, so everything below is identical: the parent is invited
   first, no code is made for the child, the program's email hold still
   applies, and a name typed twice is skipped with the reason. Works the same
   in every sport.
2. Read the slips card note: "*N of M parent invites were emailed*". Print
   the slips **only** for families without an address on the roster, and the
   athlete claim codes as the fallback for a parent who never opens the email.
3. Nothing else. The dashboard's "N athletes waiting on a parent" blocker
   names who has not yet said yes.

**Many at once.** On the Families card, tick the families (or **Select everyone**) and press the button above the list.
`POST /api/coach/families/nudge-many` runs the same `_nudge_one` as the single **Resend invite to parent** for each
athlete, so every rule is identical: a parent already signed up, no address on file, another program's athlete, or a
team a coach does not have are each skipped *with the reason* and never stop the others; one live invite per athlete; one
invite per athlete however often the id repeats; at most 200 per tap. While the email hold is on nothing is emailed:
each family is "ready" and the page offers its own **Send email** link plus **Copy all N messages**. Changing the filter
clears the ticks, so nothing out of sight is ever sent. With email on, the director confirms first.

A single parent can also be invited from the roster row (**Invite**). With
an email it is sent; without one the code is shown to read out.

## What the parent does

1. Opens the email, taps the button (or enters the code on the sign-up page).
2. Types their name, taps **Create parent account**. They land in the parent
   portal.
3. Ticks **Training in the app**. Until this is on, the child's app says
   "Waiting on a parent" and the sign-in button below refuses with
   "Say yes to training first".
4. Taps **Send Jordan their sign-in link** and texts, emails, shares or
   copies it to the child's phone. Most kids have their own device and most
   parents do this from a tablet, so the deliverable is a link, not a code
   to read across the room. The code is shown too for a phone with no link
   handling. One yes, one link, the whole season; the parent only comes
   back here to turn a stray link off by issuing a new one.

## What the child does

Taps the link. The sign-in page sees `?code=` and signs in with no typing,
landing on their home screen: the drill list to choose from, film the coach
has curated, their badges and the next ones to earn, the wellness check-in. Picks a drill,
records it. That is the step that proves the whole chain.

The link is not single-use and does not expire. The parent says yes once;
the kid is in for the season on whatever phone opens the link -- a new
phone, a cleared browser, a tablet at a grandparent's. Access ends when a
parent issues a new link (old one off everywhere), withdraws training
(signed in, but the app says "waiting on a parent" and will not record),
the coach deactivates the athlete, or **the season end date passes**
(director sets it on the Season card; the morning after, athlete sign-in
says "the season has ended" until the next date is set -- parents and staff
are never cut off, and nobody re-registers: the same link works again the
day the next season opens).

## Rules the code enforces

| Rule | Where |
|---|---|
| Invite email is transactional: a parent who unsubscribed from digests still gets it | `invites.deliver`, `mailer.Kind.TRANSACTIONAL` |
| One email per invite, never twice: dedupe key `guardian_invite:{id}` | `invites.deliver` |
| No address on the roster → nothing queued, `emailed: false`, printed slip | `invites.deliver` |
| Invite codes are single-use, 14 days, stored hashed, throttled on redeem | `guardians.redeem_invite`, `throttle` |
| Sign-in link refused until participation consent is granted: the parent registers the child first | `guardians.athlete_signin_link` |
| The link carries the athlete's standing sign-in code: reusable, no expiry | `guardians.athlete_signin_link` |
| Every request issues a new code: the old link, and any printed claim slip, stop working everywhere | `guardians.athlete_signin_link` |
| Withdrawing training pauses recording but does not sign the kid out; the home screen says why | `Store._require_participation_consent`, `onboarding.athlete_blockers` |
| A guardian can only mint a link for a child they are linked to | `require_guardianship` |
| Staff and athletes cannot call the parent code route (403) | `_guardian` dependency |

## Email delivery

The email is composed and queued by the import. It is **sent** by the hourly
`scripts/run_notifications.py` job (`mailer.flush`), through SMTP when
`OFFDAYS_SMTP_*` is set (Resend, per `ops/DECISIONS.md`) and otherwise logged
by the console transport. `GET /api/coach/guardian-invites` returns
`smtp_configured` and an `email_status` per invite (`none` / `queued` /
`sent` / `failed` / `suppressed`), so "did the parent get it?" has an answer.

**Until SMTP is configured in production (checklist §7), nothing reaches a
parent's inbox.** The import still says `emailed: 1`, meaning queued. The
printed slips remain the real path for the pilot until that box is ticked.

The email copy (`invites.compose`) leads with the privacy promise -- the
camera never records, only counts leave the phone -- names the coach and the program, carries the link,
the code as a fallback, and the parent's rights (withdraw, export, delete).

## What the club is billed

$0.50 per rostered athlete per day of the season, both ends inclusive. The
director sets **start** and **end** on the Season card when setting up the
program, before families sign up; a roster import never touches them. The
end date is the same one that pauses athlete sign-in. A late joiner is billed from the day they were added.

500 athletes, 1 February to 30 June = 150 days = $75 a head = **$37,500**.
The director sees this live under the Season card dates; `GET
/api/org/invoice` is the number. No dates set = no number, just a note.

## The program's parent list

Every parent named on a roster is kept from the import -- name, email,
phone, relationship, which athlete, which team -- whether or not they ever
make an account (`guardian_contacts`; `offdays/contacts.py`). Phone-only
parents and a second parent's columns (`Parent 2 Name/Email/Phone`) count.
When a parent redeems an invite the account joins its roster row by email;
a parent the roster never named is added then, and the sign-up form takes a
mobile number.

Director sees a **Parents** card with counts and a **Download CSV**
(`GET /api/org/parents?format=csv`). Coaches do not get it.

**Sponsor use is the parent's call.** The portal has a fifth switch, "Let
the program's sponsors and partners contact you", off by default. The CSV
carries it as `marketing` = yes / no / not asked. Running the program and
reaching a family about their own athlete never needs it; a sponsor message
does, and a text to a parent who did not switch it on is a TCPA problem
with statutory damages per message, so the director filters on it first.
Erasing an athlete ("delete the whole account") removes their contact rows.

## Known gaps

1. **Verification.** Whoever opens the email is the parent. That is Option B
   in `ops/GUARDIAN_VERIFICATION.md` by construction (possession of the roster
   inbox), but a bare code typed on the sign-up page is still accepted with
   no email check. The verified/unverified split in that doc is not built.
2. **Re-send.** Built: the **Families** card on the dashboard shows every
   athlete's stage (`GET /api/coach/families`, `offdays/funnel.py`: no parent
   on file -> not invited -> invited -> signed up, consent pending -> link
   not sent -> link sent -> signed in -> training) and whose move it is.
   **Nudge** (`POST /api/coach/families/nudge`) revokes any open invite and
   emails a fresh one to the roster's parent address; refused once a parent
   is linked, because from there the move is theirs. `users.link_sent_at`
   and `users.last_seen_at` (athletes only) are the two stamps that were
   missing for the last three stages.
3. **Two parents.** One invite per roster row. A second parent joins via the
   first parent's code (`/api/guardians/link`) or a second coach invite.
4. **Mail flush cadence.** Hourly. A parent who signs up in the car park
   waits up to an hour for the email. Flush more often if that bites.

## Coach and director sign-in with an email and password

A coach or director can choose an email and password (Settings, "Sign in with a
password") and sign in with those. The six-character code keeps working as a
backup, and parents and athletes are untouched.

### Forgot your password: it runs by itself

With outbound email connected (`scripts/setup_resend.py`), nobody at 0FFDAYS reads a
mailbox or sends anything:

1. When someone sets a password, we email **that address** a confirm link. Opening it
   confirms the address. (No recovery code is handed out when the mail went.)
2. **Forgot your password?** on the sign-in page asks for their email and sends a
   one-time link. It works once, for about an hour. They choose a new password and are
   signed in. Every other open session ends, and a "your password was changed" notice
   goes to the same address.
3. The reply to "email me a link" is identical for every address, so it cannot be used
   to find out who has an account.

The message comes from `no-reply@mail.0ffdays.com`, which nobody logs into; staff keep
using their own Gmail or club address as the recipient. There is no Reply-To, and every
message says the mailbox is not monitored.

**A reset link is only ever sent to a confirmed address.** Otherwise a typo when setting
a password would hand the account to whoever owns the typo. This mail is sent at once and
only to the person asking, and it does **not** depend on the parents' email hold: the hold
exists so a mail provider cannot start emailing families, and this mail goes to one staff
member who asked for it.

Limits: three links of one kind an hour per person; guessing is throttled per source
address; a changed address kills every link sent to the old one; asking again kills the
earlier link; a weak password does not spend the link.

### When email cannot help (still built, in this order)

1. **A reset code from the director**: Teams, Coaches, "Forgot password? Give a reset
   code". One time, 24 hours, read out to the coach. This is also the answer for a coach
   who typed their address wrong or never confirmed it.
2. **The recovery code**, shown once only when email is NOT connected (or the mail did
   not go). "I have a recovery code" on the forgot card takes it.
3. **The operator**, on the server:
   `podman exec -it offdays_app_1 python scripts/reset_password.py someone@example.com`
   prints a one-time reset code. Read it to the person once you are sure it is them.
   This is the one case left for a human: a director who has lost every door.

### Deliverability

The sender domain is new. If a message lands in spam, mark it "Not spam" and the next ones
follow. The page tells people to check spam. Watch `GET /api/coach/outbox` for `failed` or
`suppressed` rows: a hard bounce retires the address.

Passwords are scrypt hashes; recovery codes, reset codes, emailed links and sessions are
stored as SHA-256 digests; none of it is in a program export. Wrong guesses are slowed per
address and per email. A reset or a password change ends every open session.

## One athlete in two programs

A club roster creates its own athlete record, so a kid on two clubs' rosters starts as two records, each with
its own history. A parent can **link** them, and from then on a counted session is counted in each program.
Each program keeps its own record, so every dashboard, ranking, streak, badge, season rule and bill works as
before (`offdays/linked.py`, schema 31: `athlete_links`, `sessions.mirrored_from`).

How it goes: the parent is a parent in both programs (same roster email), opens their portal, and under the
athlete sees "Is Ryder in another program too?" with the other athlete named. One tap: "Count it there too".
The athlete's home screen then says "Your work counts for A and B." Either parent can stop it from their portal.

Rules:

- **Only a parent who can prove it.** The same address, supplied by the programs (roster email, or the address
  an invite was emailed to), is on a parent account in both. An address typed at sign-up is never trusted, and a
  matching name alone never links (two Sam Hills exist). The rule is written once (`linked._TRUSTED`).
- **The parent confirms.** The app suggests; nothing links by itself.
- **One athlete per program in a group.** Two brothers on one club never merge.
- **Only counted work, once, from now on.** Same reps and XP. A session held for review is copied only when a
  coach approves it. A copy is never copied again. Work done before the link is not copied.
- **Each program's own rules decide.** No copy where that program's season has ended (its last day still
  counts), the athlete has left it, or its parent has not said yes or has withdrawn. The source session is never
  affected, and a failure in a linked program never breaks the athlete's own submit.
- **Nothing else crosses.** Not check-ins, film watched or messages. A director never sees the other program's
  name or athlete; they see a normal session on their own athlete.
- **Stopping keeps what was counted** (that work was done) and ends future copies.
- **Billing is unchanged**: each program pays for its own roster.

Limits: the two parents must share an address the programs hold. A family where mom is on one roster and dad on
the other has no shared address, so no offer appears; fix the roster email and it will. Deleting an account in one
program does not delete the athlete's data in the other; the parent deletes each. The privacy policy should say
that linked programs each hold their own copy of the athlete's counted sessions (for the lawyer).

## "Select everyone" then "Send invites"

One press makes every ticked family their own fresh invite (`POST /api/coach/families/nudge-many`) and, when email is
on, emails each parent straight away: one email per parent address, naming their child or children, with that parent's
own sign-up link and the director's note. The child's own sign-in link is not in it: the parent makes that after they
say yes, so a coach never hands a child a code. Brothers and sisters under one parent address are one email, and the
button and the question count parents, not children.

Email on hold is the default and still stops everything. So that holding does not leave the director sending 23 emails by
hand, a director who presses the button while it is on hold, on a server with a mail provider, is asked once: "turn email
on and email N parents now?" OK turns the hold off (the same switch as "Start sending email") and sends; Cancel only
prepares the invites, as before. A coach is not offered the switch (director only) and is told to ask the director. A line
under the button always says what pressing it will do in the current state.

## The parent email is a message from 0FFDAYS on behalf of the coach or director

Every invite (roster import, the Families screen's send and resend, one at a time or many) goes out from the program's
own mail address as a message for a person, not an anonymous notice:

- **From line:** `"Matt Kallberg (Nashville Dogs) via 0FFDAYS" <no-reply@mail.0ffdays.com>`. The name is the person who
  pressed send (director or coach); the address stays on the verified mail domain. Stored per message in
  `email_outbox.from_name` / `reply_to` (schema 32) and applied in `mailer._headers`.
- **Replies** go to that person's own address, so a parent can just reply, in whatever email platform they use. The
  address is used only once its owner has CONFIRMED it (`offdays/sender_email.py`, table `sender_emails`, schema 33): in
  the message box they enter it, 0FFDAYS emails that address a link (`?sender=`, one use, 24 hours, stored as a hash, at
  most 5 an hour), and clicking it confirms it. An address confirmed for email sign-in counts too. An unconfirmed
  address is never a reply address, so a typo cannot send a parent's reply to a stranger; a changed address starts
  unconfirmed. Until then the email's footer says replies are not read. 0FFDAYS never reads their inbox or sends from
  their account (a message "from" a Gmail or Outlook address would be rejected by the receiving server, which is why
  it is sent from our own domain with their name).
- **While email is on hold, sending from your own email** no longer assumes the computer's default mail app. A click on
  any "Send email" link asks once which service the person uses (Gmail, Outlook.com or Hotmail, Outlook for work or
  school, Yahoo Mail, or the mail app on the computer), opens a ready-written message there, and remembers the choice
  (`MAIL_PREF` in the browser, changeable under the message box). A true send-from-their-own-account integration (Gmail
  or Microsoft OAuth) is not built: it needs a registered app with each provider, and Google reviews apps that send mail.
- **A note of their own** (up to 1500 characters, plain text, escaped) goes at the top of every parent's email, above the
  personal link. The Families screen's "Message to parents" box holds it; it is remembered in the browser.
- **Preview and test:** `POST /api/coach/families/invite-preview` shows exactly what a parent gets and who it is from;
  `POST /api/coach/families/invite-test` sends the same message to the sender's own address only (allowed while the hold
  is on, because it reaches nobody else; the link in it is a placeholder).
- **Sent right away:** the request queues the mail and hands it to the provider straight after responding
  (`_send_now`, a background task). The hourly job stays as the retry net.
- **Unchanged:** the program's email hold. While it is on, nothing is sent to anyone and the director still gets each
  message to send from their own mail, now including their note. Sender names and reply addresses are cleaned so they
  cannot break a header.

## Links in emails are hyperlinks

Every email that tells someone to open a link (parent invite, coach sign-in, confirm and reset, parent back in, sender
confirm) carries it three ways: the plain-text part has the address on a line of its own (never mid-sentence, where mail
programs most often leave it as text); the HTML part has the button; and under the button the address is written out as
a hyperlink (`mailer.link_fallback_html`), for mail programs that strip button styling. `tests/test_email_links.py`
parses every kind and fails if any address in the text is not a hyperlink in the HTML.

Where the message is not sent by 0FFDAYS, a link cannot be formatted: a `mailto:` body is plain text by definition. So:
- the director's dashboard preview shows the real HTML email (a sandboxed frame), and "Copy message" puts BOTH html and
  text on the clipboard, so pasting into Gmail or Outlook keeps the link a link (the invite responses carry `html`);
- a parent's email to their athlete (the Email button in the portal) puts the sign-in link on a line of its own;
  a text message keeps one line.

## What the first email to a parent says

Above the link, in this order: why the program uses the app (practice is a few hours a week, most improvement happens
between practices, and the coach can see who is putting in the effort); what the athlete gets out of it, physically
(skill reps plus strength, conditioning and coordination work, short sessions sized for age, rest suggested after a heavy
stretch) and mentally (a habit of showing up, confidence from visible progress through streaks and badges, a soreness
check-in the plan responds to); and that it works on a phone or a tablet (any with a camera and a web browser, nothing
to download). Single child and family versions share `invites._reasons`.

Every claim is something the app does, and `tests/test_invite_content.py` checks that the things it names exist (the
Push-Ups, Plank Hold and Jump Rope drills, streaks and badges, the check-in route, the age-sized weekly plan, a browser
app on the device camera). No health outcome is promised, no child's gender is assumed, no dashes, American spelling.
Edit the wording there, not in a template elsewhere; the preview and the email that goes out are the same text.

## Resending a coach their sign-in link

Teams tab, Coaches & team access: each coach row has "Resend sign-in link" (director only, coaches only, same program only).
It makes a NEW link, which kills the old one everywhere, and emails it to the address on file, naming the teams the
coach is on ("You are on 2031 Red") and what they can do there: choose the team's drills (only if the director has not
locked that for them) and add video clips. Under the email hold, or with no address on file, nothing is sent: the
director gets the link and a Copy message button to pass it on. `POST /api/coach/staff/{id}/resend-link`.

## Everyone can make their own email and password login

So nobody has to send a new link. `offdays/create_login.py`, table `login_links` (schema 34). A login is attached to a
person the program already added; the person proves the address by opening a link sent to it.

- **Coach or director:** front page, choose the role, "First time? Create my login", type the address the director added
  them with. A link goes to it (not held by the email hold: it is mail to one staff member who asked).
- **Parent:** the same, with an address the program gave us (roster, or the one the invite went to). The address typed at
  sign-up is never enough. Nothing is sent while the program's email hold is on. One address holds one account; a parent
  with the same address in two programs gets the one with more children.
- **Athlete:** a child has no address the program knows, so cannot start from the front page. Signed in once by the link their
  parent sent, the home screen offers "Make my login": they type an address, a link goes to it, they choose a password.
  The parent sees it on their page and can turn it off (the link they sent keeps working). Held by the email hold.
- After that, every role signs in with email and password (athlete and parent panels have the form; coach and director
  already did). "Forgot your password" works for all four.
- The reply to "email me a link" is the same for every address. Links are single use, last an hour, a new one kills the
  old, three an hour at most. A weak password does not spend the link. Only hashes are stored.

## Removing a coach and putting a new one on a team

Teams tab, Coaches & team access. **Remove coach** (director only, coaches only, never yourself or a director) ends their
access at once (link, password and open sessions) and takes them off every team; what they did stays on record. A coach
who also belongs to another program only leaves this one. The box offers **Give their teams to** another coach, who is
emailed; with nobody chosen the screen names the teams now without a coach. **Add team** on a coach's row, a new coach
added with teams, and a team created with a coach all email the coach which teams they are on (a plain sign-in page link
for someone already in; the first email also carries their sign-in link). Nothing is sent while the hold is on.
A coach with no team sees the whole program, so give a new coach a team straight away.

## Drilling into a player

Click a player's name in the Roster or the Ranking (Teams tab) and a panel opens: level, streak, last trained, badges, the
last 7, 30 or 90 days as totals (sessions, days trained, reps, minutes, anything held), a strip of the last 28 days, a
by-drill table, and every session newest day first with its status. Work the player logged themselves is tagged "logged by
player" with their own words, shown in grey on the strip, and never counted as measured. Held sessions are shown as held.
`GET /api/coach/athletes/{id}/training`: a director sees any player in the program, a coach only players on their own
teams; anyone else, an unknown id, a coach or a director id all get the same 404. It shows no team targets, no rank and no
other player.

## The Teams tab

Just the teams and a **Create a team** button (director). Press it, name the team, and the next screen is that team with its next
steps: **Add players** (opens the roster import with this team already chosen) and **Add a coach** (name and email: they are
emailed their sign-in link with the team named; or pick a coach already in the program).

Click any team to open it: who is on the roster and who has a login, and what each has done. For each player: whether their
parent has signed up, whether the player has signed in, whether the parent or the player has made an email login, when they
last trained, and sessions this week and in 30 days (work they logged themselves is counted apart, in brackets). The
buttons narrow it to no login yet, signed in, or not trained this week; a player's name opens their full activity. The team's
coaches are listed with whether they have signed in, and a director can resend a coach's link or remove them from here.
A coach can open their own teams but not manage coaches. `GET /api/coach/teams/{id}/detail`; another program's team, an
unknown id and a team a coach is not on are the same 404. No team targets and no ranking appear.

Everything that used to sit on the Teams tab is still there, moved to where it is used: team drills, goals, video clips, the
shelf, suggestions, the roster table and standings are on **Today**; the old create-team form, coaches and team access,
bulk setup, the IQ, ball and evaluation cards are in **Settings**.

## The dashboard keeps itself current

`offdays/web/static/autorefresh.js`. Every two minutes, while the coach or director page is open and in front of the person, it
re-reads the teams, families, roster, standings, review queue, home and (if one is open) the team being viewed, so a parent who
signs up or a player who trains shows without pressing refresh. A small "Updated 2:31 PM" sits in the corner. Coming back to the
tab after a minute or more away catches up at once.

It never gets in the way: nothing happens while the tab is hidden or offline, while someone is typing or has clicked in the last
8 seconds, or while a dialog or a player panel is open; an open team is not redrawn while anything is typed into it; the team
chosen in each form survives a refresh; failures are silent and retried. The coach list and the open remove boxes are left alone.

When the app itself is updated (`/api/live` reports a different build) an idle page reloads itself once; a page with words typed
in, or the person mid-click, gets an "Update now" bar instead and keeps its draft. The parent page does not redraw on a timer (it
is full of links to copy and forms in progress) and only watches for a new version. The athlete and sign-in pages never reload
themselves, so a drill in progress is never interrupted.

## "Say it in your own words": the fields are fixed

In a milestone message the fields (first name, streak, coach, team) are blocks in the box, not text: a coach can write any words
around them and put a field wherever it fits (the buttons under the box, or typing it exactly), but cannot type into one, split
one or rename one. Backspace removes a whole field. The server refuses anything else that looks like a field (`{firstname}`,
`{First_Name}`, a half-deleted `{first_na`, a stray brace) with a plain reason under the box, so a child never gets a message
with a brace in it. Enter is a line break; two in a row still start another wording. Saving now says "Saved." under the box
(the old button label was redrawn away at once).

## Drills the list does not have, and drills for one player

A coach can add a drill of their own (Settings, the drill library, or from a player's panel) unless the director has locked their
drill choices. It joins the program's list and is counted as the catalog movement the coach picks, so a clamp is a timed hold. It is
never pushed to anyone by being added: it goes to a team, or to one player, only when the coach says so. Retiring a drill stays with
the director.

Open any player on a team and the panel has **Drills for <name>**: the team's drills are ticked and greyed, and anything else ticked
is for that player only (a face off specialist gets clamp work, a goalie gets goalie work, the rest of the team does not see it).
"Add a drill that is not on the list" does both steps at once. A coach reaches only players on their own teams; a director reaches
anyone. A drill given to a player can be assigned to that player (named in the assignment), never to the whole team. Takes the drill
off the program list and it stops reaching the player too.

## Film a player has watched

The player panel (Teams, then a player's name) has a **Film watched** section: each clip, how many times it was watched
(passes through it, added up across days), when, and how the last view went (watched it all, stopped early, skimmed, played
but not watched), for the 7, 30 or 90 days chosen. Newest first, never ordered by how often, because the film module tells the
player that a coach can see a second look and that it reads as making sure. A clip their phone could not play is left out, and
whether the question was answered right stays per clip, never per player. Same access as the rest of the panel: a coach sees
their own teams' players, a director anyone.

## Starting a program: verify the email first

A director fills in the program name, sport, their name and email and agrees to the terms. Create program creates nothing yet:
the details wait in `program_signups` and an email with a **Verify email** link goes to that address. Opening it shows
"your email is verified", asks for a password (one field) and only then makes the program, the director and their email and
password login, and signs them in to the setup walkthrough (teams, coaches, rosters). Their email is already filled in on the
contact step. Links work once and last 24 hours; asking again retires the old one; a few a day per address; an unfinished
signup is forgotten after a week. The reply is the same whether or not the address already has a login, so the form cannot be
used to find out who is a director. A server with no email cannot start a program this way and says so. Where email works,
`POST /api/orgs` is closed (`REQUIRE_VERIFIED_SIGNUP`); the test suite switches it off in `tests/conftest.py` for its fixtures.

## The front page for athletes, parents and coaches

Athlete, Parent and Coach each show only an email, a password and Forgot your password (which emails a link and also covers
choosing a first password). No code boxes and no create a login box. Links in emails still work as before: an invite link opens
the parent sign up, a sign-in link signs a child in, a reset link opens the new password form. Mail to a family stays held while
the program's email hold is on, including a family member's reset link.

## One program total while rosters go in

On the roster step of the setup (and the two after it) a director sees one line: "Whole program so far: 12 players on 3 teams.
Season total: $600.00. One total for the program, not per team." It is the program's invoice (`/api/org/invoice`), so it grows as
each team's roster goes in; there is no amount per team anywhere, and a coach sees no dollar figure.

## Parents are emailed exactly what their child was sent

Every message an athlete gets is already copied into the parent's in-app feed. For the automatic recognition ("Coach noticed
...") and a coach's own messages (a note to the team, or to the players who need a nudge) each parent is also emailed the same
words, word for word: the title and body as the child saw them, who sent it (the email comes from the coach by name), and a link
to open 0FFDAYS. Streak reminders, badges and assignment notices stay in the app only.

It follows the program's email hold like every other email to a family: nothing is queued while held, so releasing the hold does
not send old messages. A household program is not emailed (the parent wrote the words). A parent can stop these copies from the
link in the email; the in-app copy is unaffected. A parent of two children on one team gets one email per child. Sent right
after the response; the hourly run is the safety net.

## The guide for parents rides on the invite

Every parent invite the app sends carries a short PDF, "0FFDAYS-guide-for-parents.pdf": what the app is, how it helps an
athlete grow (discipline, confidence, ownership, resilience, each tied to something the app does), what a parent sees,
privacy, and the questions parents ask. Nothing in it is about money.

- **The program's logo is at the top.** It is the badge the director uploaded (or a preset club logo), laid on a white tile
  in the header band. `offdays/parent_guide.py` does it at send time with Pillow and pypdf. A program with no logo, or a
  logo that cannot be drawn (an SVG, a damaged file, a huge image), gets the same guide with only the 0FFDAYS mark. The
  invite is never held back by it. There is one logo per program, not one per team.
- **The queue holds a name, not a file.** `email_outbox.attachment` is `parent_guide:<program id>`; the PDF is made when the
  message is sent (cached by the logo's file and time), so a roster of 300 does not put 300 megabytes in the database.
- **It follows the email hold.** Nothing is queued or sent until the director releases the hold. The director's preview says
  "attached" only when the app will really send it. The copies the director sends from their own mail (no provider, or
  held) do not carry the PDF.
- **Changing the wording.** Edit `offdays/assets/parent_guide/guide.html`, then run `scripts/ui/build-parent-guide.mjs`
  (needs playwright, like the other scripts in `scripts/ui`) and commit the two PDFs it writes. The server has no browser.
- **Mail transports.** `send` takes an optional `attachments` list of (filename, type, bytes). A transport that does not
  accept it is called the old way and the message goes without the PDF.

## Admins: handing director access to someone else

A director can give another person the same access they have, so someone else can upload rosters, add teams and coaches,
send parent invites and watch every athlete. An admin is a director (same role, so every director screen and
route works for them); what is special is the **owner**.

- **Owner only:** add or remove an admin, hand the program to another admin, and change the billing plan.
  The owner is `organizations.owner_user_id`; when that was never set (every program before this), it is the earliest
  active director, which is whoever started the program. Nobody has to migrate anything.
- **Adding one:** Settings, "Admins". Name and email (an email is required, so they can get back in). They are
  emailed a sign-in link, hyperlinked, and the link is also shown to the owner while email is on hold. Someone already a
  coach here with the same email is promoted rather than duplicated. Up to five admins, the owner included.
- **Removing one:** their access ends at once on every device (`memberships.active = 0`, sessions and links ended).
- **Handing over:** the owner picks an admin and types the program's name. The new owner takes over; the old owner
  stays an admin, or ticks "I am leaving the program" and loses access in the same step. Both are emailed. There
  is never a moment without an owner.
- **Whose name goes on messages:** a message "from the program" with no coach of its own names the owner, not whoever
  happens to have the lowest id.
- **The email hold applies** to every email in this flow.

## A parent with several children on the team

One parent, one email, one account, however many children. The roster gives the same parent address for each of a
family's children, and the program supplying it is what ties them together.

- **One invite per family.** The import issues one invite per parent address once the whole file is in, not one per
  child. The email names every child ("set up Dillon and Killian on 0FFDAYS") and says one account covers them all.
  Redeeming it creates a single parent account linked to every child on the roster under that address
  (`guardians.family_athletes`, `redeem_invite`).
- **A link for each child.** The first-visit walkthrough has a yes step and a link step per child, and the portal keeps
  a "Send <name> a new sign-in link" button on each. Each child needs their own yes before a link is issued, and a new
  link for one child never ends another's.
- **A child added later joins the parent already signed up** (`guardians.attach_known_parents`), with no second invite.
  The parent gets a "<name> was added to your account" notice, and the walkthrough opens again for that child only.
- **The director's resend** (one or many at once) covers the family with one email; the siblings in a batch are
  reported as "the same parent: one invite covers both".
- **Only what the program gave counts.** Children are found by the ROSTER address, in this program only. The address
  typed at sign-up is never used, so a typo cannot hand a parent someone else's child.

Limits: two parents with different addresses on the same children (mom and dad each listed under their own email) are
two accounts, each invited by the address the import chose, and the other parent can be added from the director's
Families screen or with the "Add another athlete" code box. Children of one parent who are on different programs are
separate accounts; use the linked-programs feature for one athlete in two programs.

## When the camera cannot count a drill ("Tell us what you did")

Any athlete can log work the camera missed: a standing button above the drill list, and a prompt on the "That one
didn't count" screen with that drill preselected. They pick what they did, how many minutes (1 to 240) and an optional
note. No coach switch is needed (`POST /api/sessions/self-reported`, `store.log_self_reported`).

What keeps it honest is what it may do:

- Marked `self_reported` for ever, and shown as "logged by athlete" to the parent (drill list) and the director
  (player page).
- Counts for turning up: the streak, participation and the squad goal. Never for a rank: the staff ranking, XP boards,
  team totals, the roster's window XP and level read only measured XP (`leaderboard._NOT_LOGGED`), and the reps board
  already excluded it.
- Only the first one of a day earns XP, a flat amount that ignores the minutes and reps typed. At most
  `MAX_LOGGED_PER_DAY` (4) are accepted a day, so typing more earns nothing more.
- In a linked program it counts there too, still marked as logged.

The old "self_report" accommodation no longer gates this; it is harmless and can be left alone.

## A parent on a new phone (getting back in)

A parent signs up once with an invite code and is then signed in by a code their phone keeps. They have no
password, so a new phone or a cleared browser used to be a dead end: the invite code is spent and the coach's
resend refuses once a parent has signed up.

Now: on the sign-in page, **Parent > Already set up? Get back in**. The parent types their email and is sent a
one-time link (`parent_signin.py`, schema 30 `parent_links`). Opening it signs them in on that phone and signs
out the old one. From there they send their athlete a new link (see above).

Rules:

- **Only an address the program gave us**: the roster email, or the address the invite was emailed to. The address
  a parent typed while signing up does not count, so a typo cannot hand a stranger a child's details.
- **The email hold stays in charge.** Nothing is sent while the program's hold is on. The director releases it
  with "Start sending email", as for every other message to families.
- **The reply never says who is a parent**: same words for a known, unknown, held, suppressed or malformed address.
- One link at a time, works once, lasts an hour; three an hour per parent; guessing is throttled; only a hash is kept.
- It opens a parent account and nothing else (never a coach, director or athlete).
- If nothing arrives, the reply tells the parent to ask their director to check the address on the roster.

## An athlete with no way in: "Ask your coach to let you in"

A child signs in with the link a parent sent. Links go missing: a new phone, a cleared browser, the app added to the
home screen (on an iPhone that starts signed out), or a parent who made a newer link, which retires the old one. The
child has no email address, so "Forgot your password?" is no use to them.

On the athlete sign-in page the first card is "Ask your coach to let you in". The athlete types a first and last name
and is shown a two digit number. The coaches of that athlete's teams and the program's directors see the request in a
bar at the top of the dashboard, on every tab, within about 20 seconds, and get one email. One tap on "Let them in"
signs in the phone that asked, and only that phone. The athlete does nothing more: the waiting page moves on by itself,
and it still works if the page was closed and opened again later on the same phone.

What keeps it safe (`offdays/access_requests.py`, `tests/test_access_requests.py`):

- nobody gets in by asking. A coach or director who can already see that athlete has to say yes
- the number on the phone is shown beside the request, so a coach who is unsure can ask what number is on the screen
- only an athlete whose parent has said yes to training can be let in
- the parent is emailed that a coach let their child in (held with the program's email hold). A new link from the
  parent page signs out every phone, including one a coach let in, and closes any request still waiting
- the answer to "ask" is the same whether or not the name matched, so the page cannot be used to learn who is on a team.
  A name that matched nobody simply keeps waiting, which is why the waiting card says to check the spelling
- the email to staff links only to the dashboard. Nothing in it can let anyone in, so a mail scanner opening links
  does nothing
- limits: three requests waiting per athlete, 30 an hour from one network, and a request lapses after three days
- the phone stays signed in for 180 days

Two athletes with exactly the same name in two programs: each program sees a request, and whichever coach says yes
first decides who the phone is signed in as. The number is the check.

## One link for the team chat (the team link)

Every parent still gets their own invite by email. Email goes to junk, and a team already has a place where its
parents talk (TeamSnap, a group text). On the Families tab a director can make one **Team link** and any coach can
copy it, alone or inside a ready message, and paste it there. It also works while the program's email is on hold.

What a parent does: tap the link, type the **email or mobile number the roster has for them**, then finish the usual
sign-up (name, email, mobile). They land in the parent portal with the same next steps as any parent: say yes, send
the athlete their link. A parent the roster has only a mobile number for (who could never be emailed an invite) can
sign up this way too, and one account covers brothers and sisters.

What the link proves, and what it does not. The emailed invite proves someone can read that inbox. The team link
proves someone has the link **and** knows a parent's email or mobile number as the roster has it. That is a lower
bar, so:

- There is no link until a director makes one. **Replace with a new link** kills the old one; **Turn off** kills it
  and any invite it handed out.
- Only an address or number the PROGRAM put on the roster matches. One typed by a parent at sign-up never does.
- A parent who already has an account is sent to "Get back in". Using either the link or the emailed invite retires
  the other, so nobody ends up with two accounts.
- Every director gets a notification for each sign-up through the link, and the Team link box lists them with
  **Not the right person? Remove**. Removing deletes that parent account, withdraws the yes it gave (the athlete is
  paused, with every workout kept) and leaves the roster as it was, so the right parent can sign up.
- When email is on, the roster's address is emailed that an account was set up. On hold, it is not.
- Wrong answers are counted per network and cut off; an invite handed out through the link lasts an hour.

Tell the coach: post it only where the team's parents are, not on a public page.

Code: `offdays/team_link.py`, routes `/api/join/{code}` and `/api/coach/team-link`, `tests/test_team_link.py`,
`scripts/ui/walk-team-link.mjs`.

## Who can see what: coach, admin, director, master admin

| Role | Sees | Changes |
| --- | --- | --- |
| **Coach** | The teams they are assigned to | Their own teams' training, messages, film |
| **Admin** | The whole program | Everything a director can: rosters, teams, coaches, parent invites, the team link, settings |
| **Director** (the program's owner) | The whole program | All of that, and only the director can add or remove admins, hand the program to an admin, or change the plan |
| **Master admin** (0FFDAYS itself) | Every program on the platform | Nothing inside a program. Invoices and the website wall on the master page |

**Admin** is the name for anyone the director has given their access to (Settings, "Admins"). In the database an admin
is a director (`role = 'director'`); the *owner* is `organizations.owner_user_id`, and the masthead and `/api/me`
(`title`) call the owner "Director" and the others "Admin". Up to five, the owner included.

**Master admin** is for the people who run 0FFDAYS. It is not a role in any program (`offdays/master.py`).

- **Making one** is done on the server, never from a web page, and the key is shown once:
  `podman exec -it offdays_app_1 python scripts/master_admin.py add "Full Name"`. `list` shows who has one and when it
  was last used; `revoke <number>` ends it at once, along with anything that person has open. A lost key cannot be
  recovered: revoke it and make another. Only a hash is stored.
- **Signing in:** `/app/admin.html`, with that key. The page does not exist (404) until there is at least one master
  admin or the operator key (`OFFDAYS_ADMIN_KEY_SHA256`) is set. Wrong keys are cut off for fifteen minutes.
- **Looking at a program:** "Look at this program" opens its dashboard in a new tab, as its director sees it, behind a
  yellow banner. The pass lasts four hours, lives in that tab only, and does not touch a sign-in the browser already
  has. **Nothing can be changed from that view**: every request that is not a read is refused, and the refusal is
  logged. (One POST that only reads, the invite preview, is let through; see `master.READS_BY_POST` and read a route
  before adding it there.)
- **Every opening is written down** (`master_log`: who, which program, when) and shown on the master page under "Who
  opened what". The privacy page says that the people who run 0FFDAYS can look, and that it is recorded.
- A master admin who needs something changed in a program asks its director or an admin. Giving 0FFDAYS the power to
  change a program from this view is a decision, not an oversight.

Code: `offdays/master.py`, `offdays/admin.py` (`enter`), `scripts/master_admin.py`, `tests/test_master_admin.py`,
`scripts/ui/walk-master-admin.mjs`.

## A new drill from the coach shows on the athlete's home screen

When a coach or director puts a drill on a team's list, gives one player an extra drill, or makes a drill of their own
for a team or a player, every athlete whose list really grew is told (`offdays/new_drills.py`).

- **What the athlete sees:** a "New from your coach" card at the top of the home screen naming the drills and who added
  them, the drill's button marked "New" in the list, and the Alerts count. Tapping a new drill opens it. The card goes
  once every drill it names has been opened, or on "Got it".
- **Who is told:** worked out per athlete by comparing what they could open before and after the change. So an athlete
  who already had the drill through another team is not told, taking a drill away tells nobody, saving the same list
  again tells nobody, and a drill taken off and put straight back the same day is not announced twice.
- **Not announced:** a drill of the coach's own that is not yet put on a team or a player, and a director changing the
  program's menu of drills. Those do not put anything in front of a particular athlete on purpose.
- **Parents** get the usual in-app copy of what their child was sent. Nothing is emailed, so the email hold does not
  come into it.
- The routes answer with `athletes_notified`.

Code: `offdays/new_drills.py`, `tests/test_new_drill_notice.py`, `scripts/ui/walk-new-drill-notice.mjs`.

## Messages to the teams, and the weekly report

**Message your athletes** (dashboard card, `POST /api/coach/broadcast`). A director or admin can send to one team,
several (`team_ids`) or every team (`all_teams`); a coach reaches only the teams they are assigned to. The athlete
reads it in Alerts. Every parent gets the same words: a copy in the parent's own feed always, and an email unless the
program's email is on hold (`offdays/message_copy.py`; nothing is queued while held, so releasing the hold sends no
backlog). An athlete on two of the teams gets it once. The answer says how many athletes it reached, how many parents
were copied, how many emails went out, and whether email is held. Messages go one way; replies are by email.

**The weekly report** (`offdays/digest.py`, `notifications.send_coach_digests`). Every Monday from six in the morning
by the program's clock, the hourly job emails last week's numbers to the director, the admins and every coach:

- a coach gets one email for each team they are assigned to;
- the director's and admins' covers the whole program, with a "Team by team" table (athletes who trained out of the
  roster, the change on the week before, sessions) when there are two or more teams;
- both say how far sign-up has got ("9 of 21 athletes have signed in so far...") until everyone is in;
- no athlete is named, on purpose, because the email gets forwarded. Names are one button away on the dashboard.

It respects the program's email hold (the in-app copy still lands) and each person's own "Email it to me on Mondays"
switch. If Monday's run does not happen it is made up on Tuesday to Thursday, once (`notifications.coach_digests_due`).
A coach can read only their own teams' report, and nobody can read another program's (`api._digest_team`).

**"database is locked".** The server holds one SQLite connection, and a write that is not committed keeps every other
process out. `throttle.record_success` ran a DELETE on every signed-in request and committed only when it removed
something, so the hourly job, the Monday report and the fifteen minute clean-up failed for hours at a time. It now
looks before it deletes, and `api._NothingLeftOpenMiddleware` commits and names (`api.LEFT_OPEN`, and a log line) any
route that returns with a write still open. To check the box: `grep -c "database is locked" ~/offdays-logs/*.log`
should stop growing.

Code: `tests/test_team_messages_and_weekly_report.py`, `scripts/ui/walk-team-message.mjs`.

## Adding another parent from the Families tab

When the parent the roster named has not signed the athlete up, a director, admin or coach can add another parent's
email on the athlete's row ("Add another parent", or "Add a parent" when none is on file). `POST
/api/coach/families/parent` with `athlete_id`, `email`, optional `name`.

- The new parent gets an invite of their own. The first parent's invite is left alone: there is one live invite per
  **address**, not per athlete, so whichever parent opens theirs first signs the athlete up. "Resend invite to parent"
  goes to the first address; each later address has its own "Resend" (`email` on `/api/coach/families/nudge`).
- The address is kept as a roster address (`guardian_contacts.source = 'roster'`), because the program supplied it. So
  it works with the team link, and it is added for a brother or sister the roster lists under the same parent (only
  ones the person adding it can see), so one invite covers the family.
- While email is on hold nothing is sent; the row shows the invite to send by hand, the same as a resend.
- At most three addresses per athlete (`contacts.MAX_EMAILS_PER_ATHLETE`). Refused: an address already on file, one that
  bounced or unsubscribed, another program's athlete, a coach's athlete on a team they do not run.
- `/api/coach/families` rows carry `parents` (every address, first one first, with `signed_up`) and `can_add_parent`.

Code: `api.add_family_parent`, `api._invite_parent`, `tests/test_second_parent.py`, `scripts/ui/walk-second-parent.mjs`.

## The weekly email to each parent

Every parent gets an email about their own child's week (`offdays/parent_weekly.py`). One email per child, so a parent
of two gets two. It is queued by the same hourly job, in the same step, as the coaches' weekly report (Monday from 6am
by the program's clock, `notifications.coach_digests_due`), and covers the same Monday to Sunday week. It is not part
of the paid parent plan: every signed-up parent gets it.

- What is in it: days trained (with a Monday to Sunday strip), sessions, minutes, reps, what went well, where there
  is room, each drill worked on, anything a coach sent, badges, and a "How to read these numbers" box in every email
  (app training only, a camera can miss reps, an unfinished session is not counted).
- The comparison is a quarter of the team ("Top quarter" to "Bottom quarter") on **days trained only**: the number a
  family controls and a camera cannot miscount. Never a rank or an exact percentile. Not shown on a team of fewer
  than 8 active players (`MIN_TEAM`), or for a week with no training.
- It never names another child, never shows another child's number, and never says how many of the team are training.
  A child with no training gets the plain fact, "Players on <team> trained in 0FFDAYS this week" when at least one
  teammate did, and how to start.
- Nothing is queued while the program's email is on hold, and releasing the hold sends no backlog. "Stop these emails"
  switches off `guardian_digest` for that parent. Deduped on parent, child and week.
- Preview: a parent sees last week's on the parent page ("See last week's", `GET /api/parent/athletes/{id}/week`); staff
  see what a player's parents get from the player's card ("Parent's weekly email", `GET
  /api/coach/athletes/{id}/parent-week`, own teams only).
- The monthly report (`parent_report.py`) is unchanged and still compares nobody.

Tests: `tests/test_parent_weekly.py`.

## A new link every week for families that are not in yet

Both run in the same Monday step as the weekly emails (`scripts/run_notifications.py`).

**A parent who has not signed up** gets a new invite (`offdays/weekly_invites.py`): the last invite to that address is
retired and a new one emailed, subject "Reminder: ...", saying it replaces any link sent before.

- Only an address that has been invited before (the first invite is the director's call), whose child has no parent
  signed up. It stops by itself when any parent signs the child up.
- Not within 5 days of the last invite to that address (`REMIND_GAP_DAYS`), so a director's own resend is not
  doubled and a second run in a week sends nothing.
- Nothing while email is on hold, and nothing to an address that bounced or asked to stop. In all of those the old
  invite is left working.
- One per family address. It goes out under the name of whoever invited them last, else the director.
- Every reminder has "Stop these reminders" (`GET /api/email/stop`, `mailer.stop_url`): these parents have no account,
  so the address itself is suppressed and nothing more is sent to it.

**A parent who has signed up but whose athlete has never signed in** gets a new sign-in link for the athlete inside
their weekly email (`parent_weekly._new_signin_link`), with a "Sign <name> in" button. Making a link retires the one
before, so one is made only when all of these hold: a parent has said yes to training, the athlete has never signed
in (a new link would sign a phone out), this parent's email will actually be queued (not switched off, not held, not
already sent this week), and no other parent's email for this athlete carried this week's link. Without a yes the
email says to say yes first. `link_sent_at` is left as it was, so the Families tab still shows "Parent has not sent
the athlete their link" until the parent asks for it or the athlete signs in. A preview never makes a link.

Tests: `tests/test_weekly_links.py`.
