#!/usr/bin/env python3
"""Seed a demo program so the dashboard and leaderboards have something in them.

Generates a realistic six-week history for two teams: some athletes train
constantly, some are streaky, one has gone quiet, and one keeps submitting
sessions with poor framing so the review queue is not empty either.

    python scripts/seed_demo.py --db data/demo.db

Prints the sign-in tokens at the end.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from offdays import assignments as assignments_mod  # noqa: E402
from offdays import guardians as guardians_mod  # noqa: E402
from offdays import notifications as notify  # noqa: E402
from offdays.db import connect, transaction  # noqa: E402
from offdays.drills import get_drill  # noqa: E402
from offdays.store import Store  # noqa: E402

# name, dominant hand, sessions/week, off-hand appetite, days quiet, form profile
#
# The form profile drives the synthetic per-rep shape data, so the demo shows
# genuinely different athletes rather than the same session eight times:
#   rom_cv          -- rep-to-rep variability (lower is more repeatable)
#   rom_scale       -- how much of full range they actually cover
#   decay           -- how much range they keep by the end of a session
#   offhand_deficit -- how much shorter the weak hand's range is
#: The Lacrosse IQ shelf. Titles a coach would recognise, and a question on
#: the two where a wrong answer is genuinely instructive.
FILM_SHELF = [
    ("Sliding from the crease", "Watch the first slide, not the ball. Who goes, and when.",
     {"prompt": "The first slide comes from the crease. Who fills behind it?",
      "options": ["Nobody -- the crease stays", "The adjacent defender",
                  "The goalie steps out", "The nearest midfielder"],
      "answer": 1,
      "because": "Second slide fills the crease so the next pass has somebody home."}),
    ("Man-down: the rotation", "Feet before the pass. The rotation starts as the ball leaves.",
     {"prompt": "When does the rotation start?",
      "options": ["When the ball arrives", "As the ball is released",
                  "When the shooter winds up", "After the first shot"],
      "answer": 1,
      "because": "Moving on the catch is already a step late."}),
    ("Clearing under pressure", "Where the outlet is before you have the ball.", None),
    ("Riding as a unit", "Angles, not sprints. Watch how the two attackers share the field.", None),
    ("Off-ball cutting", "The cut that opens the slide, two passes before the shot.", None),
]

ROSTER = [
    # Thirteen athletes on one squad, each carrying a behaviour the dashboard
    # is meant to catch. The names are the program's; the profiles are what
    # make the demo worth looking at, so they are described here rather than
    # left to be inferred from the numbers.
    #
    # (name, position, hand, sessions/week, off-hand share, quiet days, form)
    #
    # Trains hard and never takes a day off -- the workload warning.
    ("Scott Anderson",  "midfield", "right", 6.0, 0.48, 0,  dict(rom_cv=0.06, rom_scale=1.00, decay=0.97, offhand_deficit=0.05)),
    # The one doing it right: steady, balanced, a long streak.
    ("Ryder Kallberg",  "attack",   "left",  5.0, 0.42, 0,  dict(rom_cv=0.08, rom_scale=0.98, decay=0.94, offhand_deficit=0.10)),
    # Grinds out volume with a badly neglected weak hand -- the case the
    # off-hand detector exists for.
    ("Gray Freeman",    "midfield", "right", 4.0, 0.15, 0,  dict(rom_cv=0.11, rom_scale=0.95, decay=0.90, offhand_deficit=0.34)),
    # A sharp jump in throwing volume, which is the load advisory.
    ("Dane Early",      "attack",   "right", 3.0, 0.30, 1,  dict(rom_cv=0.10, rom_scale=0.92, decay=0.93, offhand_deficit=0.14)),
    # Gone quiet for a fortnight -- the nudge list.
    ("Finn Cannan",     "defense",  "left",  2.0, 0.22, 12, dict(rom_cv=0.14, rom_scale=0.86, decay=0.88, offhand_deficit=0.18)),
    # Half reps and form that falls apart, then three weeks of nothing --
    # volume without quality, and then no volume either.
    ("Parker Browne",   "midfield", "right", 1.0, 0.10, 21, dict(rom_cv=0.22, rom_scale=0.62, decay=0.74, offhand_deficit=0.22)),
    # The best of the squad on both counts: volume and shape together, which
    # is what the leaderboard is supposed to reward.
    ("Tanner Dobyns",   "attack",   "right", 5.5, 0.45, 0,  dict(rom_cv=0.05, rom_scale=1.02, decay=0.98, offhand_deficit=0.04)),
    # Trains only at weekends -- a real pattern, and not one to scold: the
    # dashboard shows it rather than calling it a failure.
    ("Rush Corn",       "defense",  "right", 2.0, 0.28, 2,  dict(rom_cv=0.12, rom_scale=0.93, decay=0.91, offhand_deficit=0.16)),
    # Getting visibly better week on week -- the improvement the trend line
    # exists to make visible to a coach who only sees game day.
    ("Miles Herndon",   "lsm",      "right", 3.5, 0.34, 0,  dict(rom_cv=0.09, rom_scale=0.90, decay=0.95, offhand_deficit=0.12)),
    # Bursts and gaps: four days on, ten off. Neither a problem athlete nor a
    # consistent one, and the hardest kind for a coach to notice unaided.
    ("Ben Amden",       "midfield", "left",  2.5, 0.31, 6,  dict(rom_cv=0.15, rom_scale=0.88, decay=0.89, offhand_deficit=0.20)),
    # Brand new. Joined this week, so almost no history -- the state every
    # roster has one of, and the one demos usually forget to show.
    ("Fite Paine",      "fogo",     "right", 4.0, 0.36, 0,  dict(rom_cv=0.13, rom_scale=0.89, decay=0.92, offhand_deficit=0.15)),
    # Goalie. Hands are quicker to one side than the other, which is a
    # pattern to work on rather than a mark out of ten.
    ("Warren Richards", "goalie",   "right", 4.5, 0.40, 0,  dict(rom_cv=0.10, rom_scale=0.96, decay=0.94, offhand_deficit=0.26)),
    # The other goalie: fewer sessions, but even on both sides.
    ("Cole Dretler",    "goalie",   "left",  3.0, 0.44, 3,  dict(rom_cv=0.08, rom_scale=0.94, decay=0.93, offhand_deficit=0.07)),
]

# The other half of the same birth year. A club splits a cohort by ability and
# then has to answer for the split, so the demo needs both sides of it: two of
# these four out-work most of the Red squad, one is mid-table, and one is
# behind. A Blue roster where everybody beat everybody would prove nothing
# except that the seeder was told to prove something.
BLUE_ROSTER = [
    # Tops the cohort on volume and does it with a balanced weak hand. The
    # whole argument for showing a parent this board: the athlete on the
    # second squad doing more than most of the first.
    ("Dano Otis",       "attack",   "right", 5.5, 0.46, 0,  dict(rom_cv=0.06, rom_scale=1.01, decay=0.97, offhand_deficit=0.05)),
    # Quietly ahead of the middle of Red, without the volume to be obvious
    # about it in a practice a coach watches.
    ("Henry Zedman",    "midfield", "left",  4.5, 0.41, 0,  dict(rom_cv=0.09, rom_scale=0.97, decay=0.95, offhand_deficit=0.09)),
    # Ahead of Red's back four on effort, behind its front on volume.
    ("Colton Evans",    "defense",  "right", 3.5, 0.38, 1,  dict(rom_cv=0.11, rom_scale=0.93, decay=0.92, offhand_deficit=0.13)),
    # Behind, and stays behind. The board is not a morality play.
    ("Harrison Frist",  "midfield", "right", 2.0, 0.19, 5,  dict(rom_cv=0.16, rom_scale=0.85, decay=0.87, offhand_deficit=0.24)),
]

DRILL_MIX = [
    ("lax_wall_ball", 0.55),
    ("gen_push_up", 0.15),
    ("gen_squat", 0.10),
    ("gen_high_knees", 0.10),
    ("gen_squat_jump", 0.10),
]


def pick_drill(rng: random.Random, mix=DRILL_MIX) -> str:
    roll = rng.random()
    cumulative = 0.0
    for key, weight in mix:
        cumulative += weight
        if roll <= cumulative:
            return key
    return mix[0][0]


# ---------------------------------------------------------------------------
# The programs this seeder can build
#
# One club per sport, because a demo has to be a *particular* club to be worth
# looking at: named athletes, a real split, and behaviour a coach recognises.
# Everything sport-specific lives here rather than being scattered through
# main(), so adding a third program is a dictionary entry.
# ---------------------------------------------------------------------------

SOCCER_FILM_SHELF = [
    ("Defending the counter", "Watch the two centre backs, not the ball. Who drops and who steps.",
     {"prompt": "The ball is turned over in midfield. What should the nearest centre back do first?",
      "options": ["Sprint at the ball", "Drop to protect the space behind",
                  "Push up to play offside", "Call for the keeper"],
      "answer": 1,
      "because": "Space behind beats a tackle you probably will not make."}),
    ("Playing out from the back", "Where the third pass is going before the first one is made.",
     {"prompt": "The keeper has it and both centre backs are marked. Who is the out?",
      "options": ["Row Z", "The dropping midfielder",
                  "The far full back", "The striker's feet"],
      "answer": 1,
      "because": "The dropping six turns a two-man press into a three-man problem."}),
    ("Pressing as a unit", "Angles, not sprints. Watch how the front two shut one side off.", None),
    ("The far post run", "The run that scores is made before the cross is struck.", None),
    ("First touch out of pressure", "Where the touch goes, not how nice it looks.", None),
]

SOCCER_ROSTER = [
    # Trains hard and never rests. The workload warning.
    ("Diego Ramirez",   "midfielder", "right", 6.0, 0.46, 0,  dict(rom_cv=0.06, rom_scale=1.00, decay=0.97, offhand_deficit=0.06)),
    # Doing it right: steady, balanced, a long streak.
    ("Sam Whitfield",   "forward",    "left",  5.0, 0.42, 0,  dict(rom_cv=0.08, rom_scale=0.98, decay=0.94, offhand_deficit=0.10)),
    # Volume with a badly neglected weak foot: the detector's whole reason.
    ("Owen Marsh",      "midfielder", "right", 4.0, 0.14, 0,  dict(rom_cv=0.11, rom_scale=0.95, decay=0.90, offhand_deficit=0.35)),
    # A sharp jump in load, which is the advisory.
    ("Luca Bennett",    "forward",    "right", 3.0, 0.30, 1,  dict(rom_cv=0.10, rom_scale=0.92, decay=0.93, offhand_deficit=0.14)),
    # Gone quiet for a fortnight.
    ("Isaac Cole",      "defender",   "left",  2.0, 0.22, 12, dict(rom_cv=0.14, rom_scale=0.86, decay=0.88, offhand_deficit=0.18)),
    # Half reps, form falling apart, then three weeks of nothing.
    ("Mason Pryor",     "midfielder", "right", 1.0, 0.10, 21, dict(rom_cv=0.22, rom_scale=0.62, decay=0.74, offhand_deficit=0.22)),
    # The best of the squad: volume and shape together.
    ("Theo Lindqvist",  "forward",    "right", 5.5, 0.45, 0,  dict(rom_cv=0.05, rom_scale=1.02, decay=0.98, offhand_deficit=0.04)),
    # Weekends only. A pattern, not a failing.
    ("Caleb Nguyen",    "defender",   "right", 2.0, 0.28, 2,  dict(rom_cv=0.12, rom_scale=0.93, decay=0.91, offhand_deficit=0.16)),
    # Visibly improving week on week.
    ("Rhys Donovan",    "defender",   "right", 3.5, 0.34, 0,  dict(rom_cv=0.09, rom_scale=0.90, decay=0.95, offhand_deficit=0.12)),
    # Bursts and gaps: the hardest kind to notice unaided.
    ("Jonah Feldman",   "midfielder", "left",  2.5, 0.31, 6,  dict(rom_cv=0.15, rom_scale=0.88, decay=0.89, offhand_deficit=0.20)),
    # Brand new this week, so almost no history.
    ("Arlo Bright",     "forward",    "right", 4.0, 0.36, 0,  dict(rom_cv=0.13, rom_scale=0.89, decay=0.92, offhand_deficit=0.15)),
    # Keeper. Quicker to one side than the other, which is a pattern to work
    # on rather than a mark out of ten.
    ("Nico Alvarez",    "goalkeeper", "right", 4.5, 0.40, 0,  dict(rom_cv=0.10, rom_scale=0.96, decay=0.94, offhand_deficit=0.26)),
    # The other keeper: fewer sessions, even on both sides.
    ("Ellis Barron",    "goalkeeper", "left",  3.0, 0.44, 3,  dict(rom_cv=0.08, rom_scale=0.94, decay=0.93, offhand_deficit=0.07)),
]

SOCCER_SECOND = [
    ("Dane Whitlock",   "forward",    "right", 5.5, 0.46, 0,  dict(rom_cv=0.06, rom_scale=1.01, decay=0.97, offhand_deficit=0.05)),
    ("Henry Ashford",   "midfielder", "left",  4.5, 0.41, 0,  dict(rom_cv=0.09, rom_scale=0.97, decay=0.95, offhand_deficit=0.09)),
    ("Colton Reyes",    "defender",   "right", 3.5, 0.38, 1,  dict(rom_cv=0.11, rom_scale=0.93, decay=0.92, offhand_deficit=0.13)),
    ("Harrison Vance",  "midfielder", "right", 2.0, 0.19, 5,  dict(rom_cv=0.16, rom_scale=0.85, decay=0.87, offhand_deficit=0.24)),
]

STATIC_TEAMS = pathlib.Path(__file__).resolve().parents[1] / "offdays" / "web" / "static" / "teams"

PROGRAMS = {
    "lacrosse": {
        "club": "Nashville Dogs",
        "logo": "nashville-dogs.png",
        "teams": ("2031 Red", "2031 Blue"),
        "age_group": "2031",
        "coaches": ("Coach Tommy", "Coach Matt", "Coach Mike"),
        "second_coach": "Coach Bryan",
        "director": "Joel White",
        "guardian": "Travis Anderson",
        "shelf": FILM_SHELF,
        "assignment": ("lax_wall_ball", "Wall Ball Week"),
        "mix": DRILL_MIX,
        "rosters": (ROSTER, BLUE_ROSTER),
        # One athlete deliberately left without guardian consent, so the
        # leaderboard's name-masking is visible in the demo.
        "unconsented": "Gray Freeman",
    },
    "soccer": {
        "club": "Tennessee Soccer Club",
        # Used the moment the file exists. teams/README.md is explicit that
        # this product ships no approximation of any club's badge: a drawing
        # that is nearly somebody's logo is worse than their name set in our
        # own type, which is what a program with nothing uploaded gets. So the
        # club drops their real PNG in web/static/teams/ and it appears; until
        # then the header carries their name and nothing is invented.
        "logo": "tennessee-soccer.png",
        "teams": ("2031 Navy", "2031 White"),
        "age_group": "2031",
        "coaches": ("Coach Rivera", "Coach Hale", "Coach Duffy"),
        "second_coach": "Coach Odom",
        "director": "Marcus Bell",
        "guardian": "Renata Ramirez",
        "shelf": SOCCER_FILM_SHELF,
        "assignment": ("soc_wall_pass", "Wall Passing Week"),
        "mix": [
            ("soc_wall_pass", 0.34),
            ("soc_juggle", 0.21),
            ("soc_juggle_weak", 0.10),
            ("gen_jump_rope", 0.10),
            ("gen_high_knees", 0.09),
            ("gen_squat", 0.08),
            ("gen_split_squat", 0.08),
        ],
        "rosters": (SOCCER_ROSTER, SOCCER_SECOND),
        "unconsented": "Owen Marsh",
    },
}


def generic_program(sport: str) -> dict:
    """A made-up program for any sport the product offers, for store screenshots.

    Built from the catalogue rather than written out by hand, so a sport added
    later gets a demo without anyone touching this file. The roster is the
    soccer one (same training stories) with that sport's own positions, the
    training mix leads with the sport's own counted drills, and there is no
    film shelf: a default shelf exists only where a person who knows the sport
    has watched every clip.
    """
    from offdays import positions as positions_mod
    from offdays import sports as sports_mod
    from offdays.drills import for_sport
    from offdays.drills.base import Metric

    label = sports_mod.BY_KEY[sport].label
    reps_only = [d for d in for_sport(sport) if d.metric is Metric.REPS]
    own = [d.key for d in reps_only if d.sport != "general"][:5]
    general = [d.key for d in reps_only if d.sport == "general" and d.key in (
        "gen_squat", "gen_push_up", "gen_jump_rope", "gen_high_knees", "gen_squat_jump", "gen_lunge")][:3]
    if not own:
        own = general[:1]
    mix = [(k, 0.7 / len(own)) for k in own] + [(k, 0.3 / max(1, len(general))) for k in general]
    plans = [p.key for p in positions_mod.for_sport(sport)] or [""]

    def roster(rows):
        return [(name, plans[i % len(plans)], *rest) for i, (name, _pos, *rest) in enumerate(rows)]

    return {
        "club": f"Riverside {label}",
        "logo": "",
        "teams": ("2031 Navy", "2031 White"),
        "age_group": "2031",
        "coaches": ("Coach Rivera", "Coach Hale", "Coach Duffy"),
        "second_coach": "Coach Odom",
        "director": "Marcus Bell",
        "guardian": "Renata Ramirez",
        "shelf": [],
        "assignment": (own[0], f"{get_drill(own[0]).name} Week"),
        "mix": mix,
        "rosters": (roster(SOCCER_ROSTER), roster(SOCCER_SECOND)),
        "unconsented": "Owen Marsh",
    }


def synth_reps(rng: random.Random, drill_key: str, offhand_bias: float, sloppy: bool,
               form: dict | None = None, dominant: str = "right"):
    """Build a rep stream with human timing jitter.

    Rep pacing is derived from the drill's own validation envelope rather than
    hardcoded, so the seeder cannot invent physically impossible sessions and
    fill the review queue with its own artifacts.
    """
    drill = get_drill(drill_key)
    counts = {
        "lax_wall_ball": (80, 260),
        "soc_wall_pass": (70, 220),
        "soc_juggle": (40, 160),
        "soc_juggle_weak": (25, 90),
        "gen_jump_rope": (80, 300),
        "gen_split_squat": (16, 44),
        "gen_push_up": (20, 60),
        "gen_squat": (25, 70),
        "gen_high_knees": (60, 160),
        "gen_squat_jump": (20, 50),
    }
    count = rng.randint(*counts.get(drill_key, (40, 100)))

    # Stay comfortably inside the drill's own speed ceiling.
    fastest_gap = 1000.0 / drill.validation.max_reps_per_second
    gap = rng.uniform(fastest_gap * 1.35, fastest_gap * 2.2)

    jitter = gap * (0.30 if sloppy else 0.20)
    form = form or {}
    rom_cv = form.get("rom_cv", 0.10)
    rom_scale = form.get("rom_scale", 0.95)
    decay = form.get("decay", 0.93)
    deficit = form.get("offhand_deficit", 0.12)
    target = drill.quality.target_rom if drill.quality else 1.0
    offhand = "left" if dominant == "right" else "right"

    t = 0
    reps = []
    for i in range(count):
        frac = i / max(1, count - 1)
        t += max(150, int(rng.gauss(gap, jitter)))
        if drill.tracks_handedness:
            hand = "left" if rng.random() < offhand_bias else "right"
        else:
            hand = "none"

        # Range of motion: full-range baseline, shrinking through the session,
        # with the weak hand covering less ground.
        rom = target * rom_scale * (1.0 - (1.0 - decay) * frac)
        if hand == offhand:
            rom *= 1.0 - deficit
        rom *= 1 + rng.gauss(0, rom_cv * (1.6 if sloppy else 1.0))

        reps.append({
            "t_ms": t,
            "hand": hand,
            "confidence": rng.uniform(0.28, 0.48) if sloppy else rng.uniform(0.80, 0.95),
            "rom": round(max(0.01, rom), 3),
            "peak": round(max(0.01, rom) * 0.7, 3),
            "cycle_ms": max(120, int(rng.gauss(gap * 0.85, gap * 0.2))),
        })
    return reps, t + int(rng.uniform(400, 1200))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/demo.db", help="path to the demo database")
    parser.add_argument("--weeks", type=int, default=6, help="weeks of history to generate")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--sport", default="lacrosse",
        help="which demonstration program to build: lacrosse and soccer are written out, any other sport "
             "the product offers is built from the catalogue")
    parser.add_argument(
        "--club", default="",
        help="a made-up club name to use in place of the real one, with no club logo: for anything public, such as "
             "App Store screenshots, where only the 0FFDAYS logo may appear")
    args = parser.parse_args()

    db_path = Path(args.db)
    if db_path.exists():
        db_path.unlink()

    rng = random.Random(args.seed)
    store = Store(connect(db_path))

    if args.sport in PROGRAMS:
        P = PROGRAMS[args.sport]
    else:
        from offdays import sports as sports_mod
        if args.sport not in sports_mod.BY_KEY:
            parser.error(f"unknown sport {args.sport!r}")
        P = generic_program(args.sport)
    if args.club.strip():
        P = {**P, "club": args.club.strip(), "logo": ""}
    org_id = store.create_org(P["club"], sport=args.sport)
    # The club's own crest, as supplied by the club. It leads the header on
    # every screen this program sees; ours sits behind it as a credit line.
    # A program that has uploaded nothing gets its name in the same slot --
    # see teams/README.md for why there is no drawn stand-in.
    logo_file = STATIC_TEAMS / P["logo"] if P["logo"] else None
    if logo_file is not None and logo_file.exists():
        store.set_org_logo(org_id, P["logo"])
    elif P["logo"]:
        print(f"  (no {P['logo']} in web/static/teams/, so the header carries "
              f"the club's name)")
    director = store.create_user(
        org_id, "director", P["director"], email="director@example.com")
    # Age-group squads rather than Varsity/JV: a 2031 birth-year group split
    # into a Red and a Blue side, which is how most youth clubs actually name
    # a roster.
    # Both squads carry the same age_group, which is what makes one cohort
    # board out of two rosters. Without it they are simply two teams that
    # happen to have a year in their names.
    first_name, second_name = P["teams"]
    red = store.create_team(org_id, first_name, "2026", age_group=P["age_group"])
    blue = store.create_team(org_id, second_name, "2026", age_group=P["age_group"])

    # A director sees the whole program; a coach sees only the teams they are
    # assigned to. That difference is enforced on the Principal, not in the
    # page: an assigned coach carries team_ids and every query is filtered by
    # scope_filter(), while a director carries None and is filtered by nothing.
    # Seeding real coaches rather than only a director is what makes it
    # visible -- Coach Tommy's dashboard cannot reach a team he is not on.
    coach_tokens = []
    staffing = [(name, red) for name in P["coaches"]]
    staffing.append((P["second_coach"], blue))
    for coach_name, team in staffing:
        coach = store.create_user(org_id, "coach", coach_name)
        store.assign_staff_to_team(coach["id"], team["id"])
        coach_tokens.append((coach_name, coach["token"]))

    now = datetime.now(timezone.utc)
    # Sessions are placed relative to the END of today rather than the moment
    # the seeder runs. With a floating `now`, subtracting up to fourteen hours
    # of jitter pushed a session into the previous day or not depending on the
    # clock time of the run -- so the same seed produced a different number of
    # active days, and the pre-practice card had three athletes flagged in the
    # morning and none in the evening. The story a demo tells should not depend
    # on the hour somebody generated it.
    end_of_day = now.replace(hour=23, minute=30, second=0, microsecond=0)
    athletes = []

    for i, (team, (name, position, hand, per_week, offhand, quiet_days, form)) in enumerate(
        [(red, r) for r in P["rosters"][0]] + [(blue, r) for r in P["rosters"][1]]
    ):
        athlete = store.create_user(
            org_id, "athlete", name,
            # An age-group squad: "2031" is the graduation year, so the whole
            # roster is the same school year rather than a spread of ages.
            birth_year=2013,
            dominant_hand=hand,
            # One athlete deliberately left without consent so the leaderboard's
            # name-masking is visible in the demo.
            guardian_consent=(name != P["unconsented"]),
        )
        store.join_team(team["join_code"], athlete["id"], jersey=str(10 + i),
                        position=position)
        athletes.append((athlete, name, hand, per_week, offhand, quiet_days, form))

    total_sessions = 0
    for athlete, name, hand, per_week, offhand, quiet_days, form in athletes:
        # Alex trains hard but frames badly -- populates the review queue.
        sloppy_athlete = name == "Gray Freeman"

        for day_offset in range(args.weeks * 7, quiet_days, -1):
            if rng.random() > per_week / 7.0:
                continue
            when = end_of_day - timedelta(days=day_offset, hours=rng.uniform(0, 14))
            drill_key = pick_drill(rng, P["mix"])
            sloppy = sloppy_athlete and rng.random() < 0.4
            reps, duration = synth_reps(
                rng, drill_key, offhand if hand == "right" else 1 - offhand,
                sloppy, form=form, dominant=hand,
            )

            started = store.start_session(athlete["id"], drill_key)
            # Ball drills are counted from ball contacts rather than from the
            # body alone, so a session submitted without them lands in review
            # every time. Lacrosse never noticed: its wall ball reads the
            # throw-catch cycle off the arms. Soccer's signature drills all
            # track the ball, so a seeder that ignores this fills the review
            # queue with its own artifacts and the demo looks broken.
            spec = get_drill(drill_key)
            ball_args = {}
            if spec.ball is not None and spec.ball.counts:
                ball_args = {
                    "track_quality": rng.uniform(0.62, 0.88),
                    # One contact per counted rep, which is what a juggle or a
                    # wall pass is, with the odd one the tracker lost.
                    "ball_contacts": max(1, len(reps) - rng.randint(0, 2)),
                    "ball_travel": rng.uniform(0.9, 2.1),
                }
            store.submit_session(
                athlete["id"], started["session_id"], started["nonce"],
                duration_ms=duration, reps=reps,
                mean_confidence=(rng.uniform(0.30, 0.46) if sloppy else rng.uniform(0.82, 0.94)),
                client_version="seed", device_label="demo", **ball_args,
            )
            # Backdate so the history spreads across the window instead of
            # landing entirely on today.
            #
            # completed_at has to move too: it takes precedence over
            # submitted_at everywhere downstream (streaks, assignment windows,
            # training load), so patching only submitted_at silently collapses
            # six weeks of history onto a single day. Done here rather than by
            # passing completed_at into submit_session because that path
            # deliberately clamps backdating to two weeks.
            iso = when.isoformat(timespec="seconds")
            with transaction(store.conn) as conn:
                conn.execute(
                    "UPDATE sessions SET started_at=?, submitted_at=?, completed_at=? "
                    "WHERE id=?",
                    (iso, iso, iso, started["session_id"]),
                )
                conn.execute(
                    "UPDATE xp_ledger SET day=?, created_at=? WHERE session_id=?",
                    (when.date().isoformat(), iso, started["session_id"]),
                )
            total_sessions += 1

    # Badges are derived from history, so re-sync after backdating.
    for athlete, *_ in athletes:
        store._sync_badges(athlete["id"])

    # Film study: a shelf of Lacrosse IQ clips, and an uneven spread of who
    # has watched them. Uneven on purpose -- a coverage screen where everyone
    # has seen everything demonstrates nothing.
    #
    # The `link` provider with a .invalid host rather than a YouTube id: an
    # eleven-character id invented for a demo can collide with somebody's real
    # video, and .invalid is reserved precisely so it never resolves.
    clips = []
    for title, focus, question in P["shelf"]:
        clips.append(store.create_clip(
            org_id,
            f"https://clips.example.invalid/{title.lower().replace(' ', '-')}",
            title,
            focus=focus,
            provider="link",
            end_s=110,
            question=question,
            created_by=director["id"],
        ))

    # Written straight in, the way the sessions above are: start_watch is
    # gated by the daily film cap, which exists to stop a child bingeing and
    # would otherwise mean seeding one clip per athlete per day.
    for clip_index, clip in enumerate(clips):
        # The newest clip has reached the fewest people, which is what a shelf
        # actually looks like a few days after something is added.
        reach = (len(athletes), 10, 7, 4, 2)[min(clip_index, 4)]
        for i, (athlete, name, *_rest) in enumerate(athletes[:reach]):
            watched = (i + clip_index) % 4 != 0
            when = end_of_day - timedelta(days=clip_index + 1, hours=rng.uniform(0, 8))
            seen = list(range(110)) if watched else list(range(38))
            asked = clip["question"] is not None
            store.conn.execute(
                "INSERT OR IGNORE INTO clip_watches("
                "  athlete_id, clip_id, day, position_s, watched_s, audible_s,"
                "  focused_s, wall_s, seeks, max_rate, seen_json, verdict, looks,"
                "  answered, answer_ok, xp_awarded, started_at, last_beat_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    athlete["id"], clip["id"], when.date().isoformat(),
                    len(seen), float(len(seen)), float(len(seen)),
                    float(len(seen)), float(len(seen)) + 4, 0, 1.0,
                    json.dumps(seen),
                    "watched" if watched else "partial",
                    2 if watched and i % 5 == 0 else 1,
                    1 if (asked and watched) else None,
                    (1 if i % 6 else 0) if (asked and watched) else None,
                    12 if watched else 0,
                    when.isoformat(timespec="seconds"),
                    when.isoformat(timespec="seconds"),
                ),
            )
    store.conn.commit()

    # A live assignment per team, so the compliance view has something in it.
    today = now.date()
    for team in (red,):
        assignments_mod.create(
            store.conn,
            org_id=org_id,
            team_id=team["id"],
            created_by=director["id"],
            drill_key=P["assignment"][0],
            title=f"{team['name']} {P['assignment'][1]}",
            notes="Both hands. Quality over speed.",
            starts_on=(today - timedelta(days=3)).isoformat(),
            due_on=(today + timedelta(days=3)).isoformat(),
            target_reps=600,
            target_sessions=3,
            min_offhand=0.35 if get_drill(P["assignment"][0]).tracks_handedness else 0.0,
        )

    for assignment in assignments_mod.list_for_org(store.conn, org_id):
        notify.notify_new_assignment(store.conn, assignment.id)

    # A guardian for the first athlete, with consent already granted so the
    # demo shows a working parent portal rather than a blocked one.
    first_athlete = athletes[0][0]
    invite = guardians_mod.create_invite(
        store.conn, first_athlete["id"], director["id"], email="parent@example.com"
    )
    guardian = guardians_mod.redeem_invite(
        store.conn, invite["code"], P["guardian"], "parent@example.com"
    )
    for scope in (guardians_mod.Scope.PARTICIPATION, guardians_mod.Scope.DATA_RETENTION):
        guardians_mod.set_consent(
            store.conn, first_athlete["id"], guardian["guardian_id"], scope, True
        )
    # A second, unredeemed invite so the coach view has a pending one.
    pending = guardians_mod.create_invite(
        store.conn, athletes[1][0]["id"], director["id"]
    )

    generated = notify.run_all(store.conn)

    counts = dict(
        store.conn.execute(
            "SELECT status, COUNT(*) FROM sessions WHERE status != 'open' GROUP BY status"
        ).fetchall()
    )

    print(f"\nSeeded {db_path} with {total_sessions} sessions over {args.weeks} weeks.")
    print(f"  by status: {counts}")
    scored = store.conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE quality_score IS NOT NULL"
    ).fetchone()[0]
    print(f"  assignments: {len(assignments_mod.list_for_org(store.conn, org_id))}")
    print(f"  form-scored: {scored} sessions")
    print(f"  notifications: {sum(generated.values())} scheduled + new-assignment alerts")
    print(f"\n  Join code: {red['name']}={red['join_code']}  "
          f"{blue['name']}={blue['join_code']}")
    print(f"\n  Guardian invite (unredeemed, for {athletes[1][1]}): {pending['code']}")
    print("\n  Sign-in tokens")
    print(f"    {P['director'] + ' (director)':<26} {director['token']}")
    print(f"    {P['guardian'] + ' (parent)':<26} {guardian['token']}")
    for coach, token in coach_tokens:
        print(f"    {coach + ' (coach)':<26} {token}")
    for athlete, name, *_ in athletes:
        print(f"    {name:<26} {athlete['token']}")
    print(f"\n  Run:  OFFDAYS_DB_PATH={db_path} uvicorn offdays.api:app --reload")
    print("  Then open http://127.0.0.1:8000/\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
