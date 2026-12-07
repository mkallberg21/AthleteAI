# Challenges that run themselves

Code: `offdays/challenges.py`. Tests: `tests/test_challenges.py`. Walk: `scripts/ui/walk-challenges.mjs`.

Nobody on staff sets any of this up, and nobody has to prompt the next one. The hourly job
(`scripts/run_notifications.py`, `challenges.sweep`) and the athlete's own screens make each week when it is needed.

## Rookie Week

For the athlete who has not started. Three steps: a first session, a second day, a third day, inside any seven days.

- Earns the Rookie Week badge (`scoring.BADGES`, key `rookie_week`) and one note signed by the team's coach
  ("Joel White noticed"). The note is a recognition message, so each parent is emailed exactly what was said, unless
  the program's email is on hold.
- The week is any seven days. An athlete who stops after day one is never told they failed; the card just asks again.
- The card leaves the home screen a week after it is done.
- An athlete who already trained three days in a week before this shipped gets the badge and the note with their
  next session.

## The weekly challenge

The same for everyone in a program, a different one every Monday, on a fixed rotation (`TEMPLATES`):

| Challenge | What it asks, by Sunday |
| --- | --- |
| Three Day Week | Train on 3 different days |
| Mix It Up | Do 3 different drills |
| Stick Work Week (lacrosse only) | Do 4 stick work sessions |
| Five Alive | Finish 5 sessions |
| Four Day Week | Train on 4 different days |

- Everyone who clears it earns it. There is no ranking and nobody sees anybody else's progress.
- Nothing is counted in reps: days, sessions and drills only, so a camera that missed a few reps cannot cost anyone a
  challenge and the athlete with the most free time has no edge.
- Earning it puts one alert in the app ("Challenge complete: ..."). Parents see the copy in the parent page. It is not
  emailed, so a family is not mailed every week.
- On Monday every athlete gets one alert naming the week's challenge and the team goal.

## The weekly team goal

A `team_goals` row with `auto = 1`, made for each team of three or more players each Monday: how many players train
on 2 days that week (`TEAM_BAR_DAYS`).

- The target is how many cleared that bar last week plus a step (2, or a tenth of the roster if that is more), at
  least 3 and never more than the roster. For 24 players with 2 training, the first target is 5.
- A coach can close a week's goal on the dashboard. It is not made again that week; next Monday's is.
- When it is reached the team's athletes and its staff are told once.

### The reward

The app never invents a reward. A promise made to a team in a coach's name has to be one the coach made.

A coach or director may type one once on the dashboard ("Reward when the team reaches its weekly goal"). It shows to
athletes next to the team goal and in Monday's alert, rides on every week's goal until changed, and comes back to the
staff in the alert when the team gets there ("You promised: ..."). Empty means the goal runs with no reward.

## Where it shows

- Athlete: one line above the drill picker, the Challenges card under it, and the reward on the "Your squad" card.
- Coach and director: the goals card on the Today tab says what was set automatically and how many have earned it.
  Counts only.

## More than last time

Code: `offdays/beat_last.py`. Tests: `tests/test_beat_last.py`. Walk: `scripts/ui/walk-beat-last.mjs`.

An athlete who does more reps of a drill than on the last day they did that drill is told so, in two places:
under the rep count while training ("7 more to beat yesterday", then "You beat yesterday"), and on the result
screen ("12 more reps than yesterday. You beat your own count. Nice work.").

- Only ever good news. Doing fewer says nothing.
- The whole day is compared, so two short sessions today count together. It is said once per drill per day.
- Never shown when beating last time would mean going past the day's limit for that drill, or when the athlete's
  training load is flagged.
- Sessions counted by the camera only: work an athlete typed in is on neither side. Rep drills only. No points,
  badge or rank comes with it.
- The Monday email to the parent says it as a count of days, under what went well: "On 2 days Ryder did more reps
  of a drill than the time before." A week with none says nothing.
- "Last time" is the last earlier day on that drill, however long ago: "yesterday", the weekday within a week,
  otherwise "last time".
