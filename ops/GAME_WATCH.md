# Game of the week

Code: `offdays/game_watch.py`. Tests: `tests/test_game_watch.py`. Walk: `scripts/ui/walk-game-watch.mjs`.
Runs inside the hourly job (`scripts/run_notifications.py`).

Once a week 0FFDAYS picks one lacrosse game on TV and sends it to a team the day before it is played. Players
get it in the app; parents get the same words by email. It is sent from the program ("Nashville Dogs game of the
week"), never in a coach's name.

## Turning it on

Off for every program until someone turns it on. Dashboard, Settings, "Game of the week".

- A director sets it for the whole program: Off, men's games or women's games.
- Any team can differ: same as the program, off, men's games or women's games. A director sets any team; a coach
  sets a team of their own.

While no program or team has it on, nothing is read from anywhere.

Turning it on first checks that the server can read the schedule. If it cannot, the switch is refused with the
reason and nothing changes. Turning it off always works.

## Where the schedule comes from

Checked from the production server on 2026-12-08, asking as "0FFDAYS schedule reader" and never as a browser.

| Source | From the server | Used |
|---|---|---|
| ESPN scoreboard, `site.web.api.espn.com` | answers, one day at a time | yes: live games |
| ESPN TV guide, `watch.graph.api.espn.com` (the guide ESPN's Watch pages read, with the key those pages carry) | answers | yes: repeats |
| ESPN scoreboard, `site.api.espn.com` | 403 to the server's address | no (same data as the first row) |
| PLL schedule page | readable | no: the site sets conditions on collecting its content |
| NLL and NCAA schedule pages | readable | no: no channel names found on them |
| livesportsontv.com | readable | no: another site's listings page |
| Gracenote TV listings | only to something calling itself a browser | no: the server does not disguise itself |
| TVmaze | answers | no: no lacrosse in its US listings |
| TheSportsDB | refused | no: needs a paid key |

So it sees ESPN's family of channels (ESPN, ESPN2, ESPNU, ESPNEWS, ACCN, SECN, ABC, ESPN+). A game shown only on
another network (Big Ten Network, CBS Sports Network, NBC) is not seen.

## How a week goes

| When (program's clock) | What happens |
|---|---|
| Twice a day | The next 8 days of schedule are read from ESPN's public scoreboard: men's college, women's college, PLL (which also carries international games) and NLL. Repeats of lacrosse games on TV channels are read from ESPN's TV guide |
| Two days before a game | If that game is the best one left in the week, it becomes the week's pick. One pick a week for men's games, one for women's |
| The same day | Each director is emailed the pick and how to skip it (Settings, "Skip this one", per team) |
| The day before, from 3pm | It goes to every player on a team that has it on, and to their parents by email |

Parents' email is held with the program's email hold like all mail to families; the message in the app is not.
A parent can stop these emails from the link in one. A parent with two players gets one email.

## What counts as the best game

In order of weight: an international game, a championship round, a channel families are likely to have (a
broadcast channel, then a channel on most TV plans, then a paid service), the league, a ranked college team, a
weekend. A game is only considered at an hour a family can watch: after 3:30pm on weekdays, from 10am at weekends,
starting no later than 7:30pm on a school night or 8:30pm on Friday and Saturday.

A week with nothing but paid-service games still gets a pick, and the message says the channel is a paid service.
A week with no game on any channel at a fair hour gets nothing.

## Repeats

A live game always comes first. A repeat is the pick only in a week with no live game to send. It must be on a TV
channel (never a paid service), at the same fair hours, and be a game rather than a studio show: its name has two
sides ("A vs. B") or a named round ("(Semifinal)"). The message opens "This is a repeat of a game already played."
A repeat has no "Where to watch" link in the parent email.

If the guide cannot be read, there are no repeats that day and live games carry on as before.

## A failure means no message, never a wrong one

- The feed is unofficial. ESPN does not publish or promise it. If it cannot be read, or its shape changes, no pick
  is made and nothing is sent.
- A pick is sent only if the schedule was read in the last 24 hours and still lists the game as scheduled, on a
  channel. A postponed or canceled game is not sent. A game that moved is sent with its new time and channel.
- Nothing is sent with under 2 hours to go, or outside 8am to 9pm.
- Out of season there are weeks with no lacrosse on TV at all. Those weeks send nothing.

## What it does not do

- It names no coach and no player.
- It sends nothing about any person to ESPN. The server reads a public schedule; no family's phone or browser
  contacts ESPN unless a parent taps "Where to watch" in the email.
- It does not check that anyone watched.

## Switch

`OFFDAYS_GAME_WATCH=0` on the server stops the schedule being read. `OFFDAYS_GAME_WATCH_REPEATS=0` stops only the
TV guide being read, which ends repeats and leaves live games alone. Tests never read either (`tests/conftest.py`).

## Not checked

ESPN's terms of use were not read. Neither source is published or promised by ESPN. One ESPN address refuses the
server and the scoreboard is read from a sister address that answers; the guide is read with the key ESPN's own
pages carry. This reads public schedules about a hundred times a day and tells families a time and a channel; the
owner chose to go ahead and should raise it with the lawyer.

No lacrosse repeat was in the guide when this was built, so how ESPN names a repeated lacrosse game is taken from
how it names repeats in other sports. A name that does not fit is left out, not guessed at.
