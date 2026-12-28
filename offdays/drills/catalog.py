"""The drill catalog.

Adding an exercise means appending a `DrillSpec` here. Nothing else in the
codebase needs to change: the API serves it, the browser counts it, the scorer
scores it, and the leaderboard ranks it.

Threshold values are starting points calibrated against typical phone framing
(athlete 6-12 feet from the camera, full body in frame). They are the numbers
most worth revisiting once real footage exists.

`target_rom` on each QualitySpec is *measured*, not guessed: the calibration
harness drives the counter with a synthetic textbook rep and records the range
of motion it actually reports. That figure is lower than the movement's true
excursion, because a rep is finalized when the next one arms, so a theoretical
value would mark every honest rep short.
"""

from __future__ import annotations

from dataclasses import replace

from .base import (
    CueSpec,
    BallSpec,
    Category,
    LoadSpec,
    CounterSpec,
    DrillSpec,
    Metric,
    QualitySpec,
    Stimulus,
    ScoringSpec,
    Tissue,
    SignalKind,
    SignalSpec,
    ShotSpec,
    SoundSpec,
    ValidationSpec,
)

# --------------------------------------------------------------------------
# Lacrosse
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Lacrosse
# --------------------------------------------------------------------------

#: Every lacrosse drill uses the same ball, so it is described once here
#: rather than repeated per drill. A men's and women's lacrosse ball are both
#: 6.2-6.5cm and always white, orange or yellow at this level -- the detector
#: takes white as the hard case and the rest come free, because a coloured
#: ball against a wall is easier than a white one.
#:
#: Always `confirm` and never `required`. A lacrosse ball is the smallest and
#: fastest object in this catalogue and the detector's weakest subject, so
#: failing to see one is at least as likely to be our blind spot as the
#: athlete's honesty. Requiring it would punish children for a model's limit.
#: What it can still do is catch the opposite case: a session where the ball
#: was tracked clearly and never once left a hand.
LACROSSE_BALL = BallSpec(
    mode="confirm",
    required=False,
    contact="body",
    parts=("left_wrist", "right_wrist"),
    min_gap_ms=400,
    min_speed=0.40,
    attribute_side=False,
    min_track_quality=0.30,
    # The purpose-built detector rather than the general model: a lacrosse
    # ball is not in the general model's vocabulary, and this one runs every
    # frame instead of every fourth, which matters at this speed.
    detector="vision",
    # White is still the common case and stays first, but these are sold in
    # yellow and neon lime too and a club buys whichever was in stock. Naming
    # only white meant a child with a lime ball got a drill that corroborated
    # nothing and never said why.
    colours=("white", "yellow", "lime"),
    diameter_cm=6.35,
)

#: Same ball, shorter gate. Quick stick and one-handed reps come faster than
#: the 400ms the standard window assumes, and a gate longer than the rep it is
#: policing would throw away every second contact.
LACROSSE_BALL_FAST = replace(LACROSSE_BALL, min_gap_ms=250)

#: Wall ball is counted by ear where the phone has a microphone -- the ball on
#: the rebounder or wall is one sharp sound per rep, and it is heard whichever
#: way the athlete is facing. Pose still decides which hand was on top.
#:
#: 700ms is the shortest a full throw, flight both ways and catch can take at
#: rebounder distance; it only matters for the first few reps, after which the
#: athlete's own rhythm sets the gate. Real clips ran at 1.35-1.45s a cycle.
WALL_BALL_SOUND = SoundSpec(min_cycle_ms=700, measures_release=True)

#: Quick stick and one-handed come faster, and a quick-stick catch *is* the
#: release, so there is often only one sound per rep anyway. Not yet checked
#: against real footage of either.
WALL_BALL_SOUND_FAST = SoundSpec(min_cycle_ms=400, measures_release=True)

# --------------------------------------------------------------------------
# Sound beyond lacrosse
#
# The rule wall ball earned: count by ear only where one sharp sound IS one
# rep, and nothing else in the drill is louder or more regular. The tracker in
# sound.js keeps the loud, evenly spaced sounds and folds the rest, so a
# softer second sound per cycle (a catch, a racket) is tolerable; a drill with
# no impact at all, or several equal ones, is not.
#
# `min_cycle_ms` is the floor below which two sounds can never be two reps,
# for the whole session -- so each is set from the *shortest* honest full
# cycle of that drill, not its typical one, and always below the ball
# tracker's own refractory gap where there is one. Set too high it silently
# drops real reps; too low only matters for the first few seconds, before the
# athlete's rhythm is learned.
#
# `hand_from`: the lacrosse drills take the hand from the stick's top-hand
# reading. Nothing else here holds a stick, so every drill below takes it
# from the ball tracker's side attribution ('ball') where the drill already
# has one, or reports no hand at all ('none').
#
# NONE of these has been checked against real footage or real audio. They
# are reasoned from the physics of each drill in the same way WALL_BALL_SOUND
# was before its clips existed, and are the numbers most worth revisiting
# once a recording of each is in hand.
#
# Given sound, and why:
#   gen_jump_rope      -- the rope slaps the ground once per jump.
#   bkb_dribble, bkb_crossover, bkb_between_legs, bkb_pound_weak,
#   bkb_pound_low      -- one floor bounce per rep, the loudest sound in a
#                         driveway; the hand catching it is near-silent.
#   bkb_wall_pass      -- ball on the wall; the two-hand catch is a soft
#                         second sound that folds like a lacrosse catch.
#   bb_wall_throw, bb_quick_hands
#                      -- ball on the wall, then a glove catch. TWO sounds
#                         per cycle; the rep is the wall.
#   ten_wall_rally, ten_alternate, ten_one_wing, ten_volley
#                      -- TWO sharp sounds per cycle, racket then wall, plus
#                         a floor bounce on groundstrokes. See TENNIS_SOUND.
#   soc_wall_pass      -- ball on the wall; a controlled first touch on the
#                         return is soft and folds.
#   vb_set_wall        -- ball on the wall; a set is a soft catch-and-push
#                         with the fingers, far quieter than the wall.
#
# Deliberately NOT given sound:
#   * Juggling of every kind (soc_juggle*, soc_thigh, soc_toe_taps, vb_set,
#     vb_pass): a touch on a foot, thigh or forearm is quiet, often inaudible
#     from a propped-up phone, and toe taps are a sole resting on the ball.
#     The ball tracker already counts these and sound would add false reps.
#   * Serves and full throws/kicks/swings (vb_serve, ten_serve, bb_long_toss,
#     bb_tee_swing, fb_*, hoc_shot, sb_windmill): one rep a few seconds apart
#     with the ball landing somewhere far away, or no ball at all. The rep is
#     the motion, which pose already reads well; the landing sound is
#     unreliable and sometimes another person's.
#   * Stances, slides, shuffles, holds, bodyweight and plyometric work (every
#     gen_* but the rope, bkb_slide/stance, hoc_*, *_shuffle, ten_recovery,
#     ten_split_step, bb_fielding, bb_catcher_stance, lax_goalie_saves):
#     no impact per rep. Feet landing are neither loud nor one per rep, and
#     a pogo or a tuck jump heard on a wooden floor versus grass would be two
#     different drills.
#   * Rugby passing and lacrosse ground balls/face-offs: the rep is a hand
#     path or a scoop; the ball on a wall, where there is one, is sometimes
#     never reached because the drill is about the catch, and a face-off
#     clamp is a stick on turf the phone cannot tell from a step.
# --------------------------------------------------------------------------

#: One slap of the rope per jump. Honest single unders run 300-500ms a turn
#: and a quick skipper touches 250; 200 is the floor so that no real jump is
#: ever merged into the one before it. There is no second sound to fold, so
#: nothing is lost by the floor being low. No hand -- the rope is two-handed.
JUMP_ROPE_SOUND = SoundSpec(min_cycle_ms=200, hand_from="none")

#: A double under is ONE jump with TWO turns of the rope, so two slaps come
#: per jump -- except that on a true double the rope usually clears the floor
#: on the first pass and only slaps on the second, and the two land ~150-200ms
#: apart when both are heard. So the rep is the jump: the floor sits above the
#: gap between the two slaps of one jump and below the quickest honest
#: double-under cycle (~450ms), and the quieter slap folds into the rep.
#: Consecutive doubles run 450-700ms.
DOUBLE_UNDER_SOUND = SoundSpec(min_cycle_ms=300, hand_from="none")

#: One bounce per dribble. A fast youth dribble is 3-4 a second and a hard low
#: pound reaches 6 (167ms). Each variant's floor equals its ball tracker's own
#: refractory gap (120ms here for the low pound, 130-200ms on the others,
#: set per drill), so the ear never keeps a bounce the eye would have refused
#: -- the server's ball review flags gaps under three-quarters of that gap. There is no second
#: sound to fold -- the hand meeting the ball is near-silent. Hand from the
#: ball tracker, which attributes every bounce to the nearest wrist: that is
#: how crossovers and the weak hand are checked today, and the ear does not
#: change it.
DRIBBLE_SOUND = SoundSpec(min_cycle_ms=120, hand_from="ball")

#: Ball on the wall. A chest pass from two metres and back is typically
#: 0.7-1.5s; the catch is a soft second sound that folds. The floor matches
#: the ball tracker's 350ms gap -- a two-hand catch is well past that.
BASKETBALL_WALL_SOUND = SoundSpec(min_cycle_ms=350, hand_from="none")

#: Ball on the wall then in the glove: TWO sounds per cycle, and the glove pop
#: can be as loud as the wall. The rep is the wall, and on a quick-hands cycle
#: the pop lands 300-500ms after it. The tracker picks the evenly spaced
#: stream, and the floor keeps a pop from opening a new rep before the rhythm
#: is known. Quick hands overrides it to 550ms: its cycle is at least 625ms
#: (the drill's 1.6/s ceiling) and the pop lands inside the first 500.
DIAMOND_WALL_SOUND = SoundSpec(min_cycle_ms=450, hand_from="ball")

#: TWO sharp sounds per cycle on a wall rally: racket, then wall -- and a floor
#: bounce between wall and racket on a groundstroke. The rep is ONE of each
#: repeating pair; which one the tracker locks onto does not change the count,
#: since both repeat once per shot at the same period. The floor is set above
#: the racket-to-wall flight (150-300ms at rally distance) and below the
#: quickest rally cycle (400ms is the drill's own rate ceiling, 600ms+ is
#: usual standing back), so neither sound can split a rep in the opening
#: seconds. Matches the ball tracker's 350ms gap on the plain rally.
TENNIS_SOUND = SoundSpec(min_cycle_ms=350, hand_from="ball")

#: Volleys are quick -- 300-500ms a cycle two metres off the wall -- and the
#: racket and wall are then only ~100-150ms apart, inside the detector's own
#: 150ms debounce, so the pair usually merges into one event anyway. A floor
#: at 180 keeps a genuine 250ms volley exchange.
TENNIS_VOLLEY_SOUND = SoundSpec(min_cycle_ms=180, hand_from="ball")

#: Soccer wall pass: strike, wall, and a first touch on the return. The strike
#: and the wall are both loud; the touch is soft. Two metres out a firm pass is
#: back in 400ms, so the full cycle is at least ~800ms and the floor sits under
#: the ball tracker's own 500ms gap.
SOCCER_WALL_SOUND = SoundSpec(min_cycle_ms=450, hand_from="ball")

#: Wall setting a metre out: 300-600ms a cycle, the wall much louder than the
#: fingers. Two-handed, so no hand.
VOLLEYBALL_WALL_SOUND = SoundSpec(min_cycle_ms=250, hand_from="none")

#: Ball bounced up off the strings. Each touch is one tick and nothing else in
#: the drill makes a sound. A 10cm bounce is ~290ms in the air, a 5cm one
#: ~200ms; the floor sits under the lowest bounce a child is likely to keep
#: going. One-handed, but it is the same hand the whole time and the pose has
#: nothing to add, so no hand.
RACKET_BOUNCE_SOUND = SoundSpec(min_cycle_ms=180, hand_from="none")

WALL_BALL = DrillSpec(
    key="lax_wall_ball",
    name="Wall Ball",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Throw and catch against a wall. Counts each throw-catch cycle and "
        "attributes it to the hand on top of the stick, so off-hand work is "
        "credited separately."
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        # The cycle detector reads both wrists and both shoulders; naming them
        # here documents the dependency and lets the client validate coverage
        # before it starts counting.
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        # Normalized top-hand height above the shoulder line, in torso lengths.
        # The stick drops below the shoulder to receive, then rises past it to
        # throw.
        down_threshold=-0.05,
        up_threshold=0.18,
        min_rep_ms=450,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=1.0,
        # One day's wall-ball budget is shared by plain wall ball, Quick Stick
        # and the trick variants: 500 reps across the lot, whichever names
        # they were logged under (set by the club, 2026-10). Each keeps its
        # own cap on top. The two handed drills (Strong Hand, Off Hand) sit
        # outside the pool on their own age-based five-minute budgets.
        # Without the pool, 30 minutes of wall ball could be logged across
        # several drills and land thousands of reps on the team board.
        daily_rep_cap=500, cap_pool="lax_wall_ball",
        diminishing_after_reps=250,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=3.0,
        min_reps_per_second=0.10,
        min_reps=10,
        min_duration_ms=15_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint=(
        "Prop the phone up side-on, stick side towards it, where it can see "
        "you and hear the wall. Reps are counted by the sound of the ball; "
        "the camera works out which hand is on top."
    ),
    quality=QualitySpec(
        # Top hand travels from roughly a hand's width below the shoulder line
        # to well above it on a committed throw.
        target_rom=0.47,
        tempo_min_ms=550,
        tempo_max_ms=2_200,
        # Consistency is weighted heaviest here: a repeatable release is what
        # makes a pass accurate, and it is the thing wall ball is *for*.
        w_consistency=0.40,
        w_depth=0.25,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(
        # Low mechanical load per rep, but every rep is an overhead throw and
        # throwing volume is the thing that hurts young shoulders and elbows.
        load_per_rep=0.35,
        throws_per_rep=1.0,
        tissue=Tissue.THROWING,
    ),
)

QUICK_STICK = DrillSpec(
    key="lax_quick_stick",
    name="Quick Stick (Wristers)",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Catch and release in one motion, no cradle. Same cycle detector as "
        "wall ball with a tighter refractory window, so only genuinely fast "
        "releases count."
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.25,
    ),
    counter=CounterSpec(
        down_threshold=0.0,
        up_threshold=0.15,
        min_rep_ms=280,
        max_rep_ms=2_500,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=500, cap_pool="lax_wall_ball", diminishing_after_reps=150),
    validation=ValidationSpec(
        max_reps_per_second=4.0, min_reps_per_second=0.25, min_reps=10
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL_FAST,
    sound=WALL_BALL_SOUND_FAST,
    setup_hint="Closer to the wall than wall ball. No cradle, catch and go.",
    quality=QualitySpec(
        target_rom=0.28,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_200,
        w_consistency=0.40,
        w_depth=0.20,
        w_tempo=0.25,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.30, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

# --------------------------------------------------------------------------
# The wall ball routine
#
# A real wall ball routine is a named sequence of patterns, not one exercise
# repeated. These are the patterns a coach calls out, each shipped as its own
# drill so an athlete can be assigned "off hand only, 100" rather than "wall
# ball" and hope.
#
# **The detector does not recognise which pattern is being thrown.** It reads
# top-hand height above the shoulder line and counts cycles; it cannot see
# whether the ball went behind a back. The athlete picks the pattern, exactly
# as they pick squats over lunges, and what each spec below encodes is the
# *shape a good rep of that pattern has* -- its range, its tempo, and which
# hand should be on top. That is what makes the form score mean something
# different for one-handed than for a full two-handed throw, and it is the
# honest limit of what pose can offer here.
# --------------------------------------------------------------------------

WALL_BALL_STRONG = DrillSpec(
    key="lax_wall_ball_strong",
    name="Wall Ball - Strong Hand",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Every rep with your dominant hand on top, full throwing motion. The "
        "baseline pattern the rest of the routine is measured against."
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.05, up_threshold=0.18,
        min_rep_ms=450, max_rep_ms=6_000, rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=1.0,
        # Each hand gets its own day: about five minutes at an age-appropriate
        # pace (scoring.REPS_PER_MINUTE_BY_AGE), so a ten-year-old's day is
        # ~150 reps and a high-schooler's ~300. Set by the club (2026-10).
        # Not pooled with the other variants: both hands are wanted, and
        # doing the off hand should never cost the strong hand its budget.
        daily_rep_cap=300, daily_cap_minutes=5.0,
        diminishing_after_reps=200, diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.10,
        min_reps=10, min_duration_ms=15_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint="Side-on to the phone. Dominant hand on top every rep.",
    quality=QualitySpec(
        target_rom=0.47, tempo_min_ms=550, tempo_max_ms=2_200,
        w_consistency=0.40, w_depth=0.25, w_tempo=0.15, w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.35, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

WALL_BALL_OFFHAND = DrillSpec(
    key="lax_wall_ball_offhand",
    name="Wall Ball - Off Hand",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'Every rep with your weaker hand on top. The hardest pattern in the routine and the one that changes a player fastest, and the one pattern the camera really can check, because it can see which hand is on top. Off-hand reps are paid at a premium wherever you do them.'
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.05, up_threshold=0.18,
        min_rep_ms=450, max_rep_ms=7_000, rising_completes=True,
    ),
    # Worth more per rep, because it is harder and it is the single thing this
    # product most wants a young player to do. Nothing else in the catalogue
    # is paid above 1.4.
    scoring=ScoringSpec(
        xp_per_rep=1.0,
        # Its own five-minute day at an age-appropriate pace, same as the
        # strong hand; see Wall Ball - Strong Hand.
        daily_rep_cap=300, daily_cap_minutes=5.0,
        diminishing_after_reps=200, diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.08,
        min_reps=10, min_duration_ms=15_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint="Weak hand on top. It will feel wrong; that is the point.",
    quality=QualitySpec(
        # Deliberately the same target as the strong hand. Scoring a shorter
        # motion as acceptable here would teach a permanently shorter off-hand
        # throw, which is the exact habit this drill exists to break.
        target_rom=0.47,
        # Wider consistency band: an off hand is genuinely more variable early
        # on, and marking that as failure would just make the drill miserable.
        consistency_target=0.20,
        tempo_min_ms=600, tempo_max_ms=2_800,
        w_consistency=0.30, w_depth=0.35, w_tempo=0.10, w_endurance=0.25,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.35, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

WALL_BALL_ONE_HAND = DrillSpec(
    key="lax_wall_ball_one_hand",
    name="Wall Ball - One Handed",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'Bottom hand off the stick. Short, controlled throws that build the top-hand strength a one-handed catch in traffic needs. The app counts your reps but cannot see whether the bottom hand was off, that one is on you, and it earns the same as any other wall ball.'
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.25,
    ),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=0.14,
        min_rep_ms=320, max_rep_ms=3_000, rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=350, cap_pool="lax_wall_ball", diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=3.5, min_reps_per_second=0.15, min_reps=10
    ),
    # One camera and no stick: the hands travel the same path as a plain
    # wall ball, so the app counts the reps honestly and cannot confirm
    # the pattern. It pays the plain rate for exactly that reason.
    pattern_verified=False,
    tracks_handedness=True,
    ball=LACROSSE_BALL_FAST,
    sound=WALL_BALL_SOUND_FAST,
    setup_hint="One hand only, close to the wall. Short and controlled.",
    quality=QualitySpec(
        # A one-handed throw is a shorter motion by design, so the target is
        # lower rather than the athlete being marked down for the pattern.
        target_rom=0.32,
        tempo_min_ms=400, tempo_max_ms=1_800,
        w_consistency=0.45, w_depth=0.20, w_tempo=0.20, w_endurance=0.15,
        min_reps=12,
    ),
    # Lighter per rep than a full throw, but it is still an overhead motion on
    # a young shoulder and it counts toward throwing volume.
    load=LoadSpec(load_per_rep=0.25, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

WALL_BALL_CROSS = DrillSpec(
    key="lax_wall_ball_cross",
    name="Wall Ball - Cross Handed",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'Catch on one side, switch hands, throw from the other. Builds the hand exchange a dodge actually needs. The app counts your reps but cannot see the switch, so this earns the same as any other wall ball.'
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.05, up_threshold=0.16,
        min_rep_ms=550, max_rep_ms=7_000, rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=400, cap_pool="lax_wall_ball", diminishing_after_reps=150),
    validation=ValidationSpec(
        max_reps_per_second=2.5, min_reps_per_second=0.08, min_reps=10
    ),
    # One camera and no stick: the hands travel the same path as a plain
    # wall ball, so the app counts the reps honestly and cannot confirm
    # the pattern. It pays the plain rate for exactly that reason.
    pattern_verified=False,
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint="Catch one side, switch, throw the other. Alternate every rep.",
    quality=QualitySpec(
        target_rom=0.44,
        tempo_min_ms=600, tempo_max_ms=2_600,
        # Both hands are used by design, so an even split is the goal rather
        # than a warning -- the off-hand share is read as balance here.
        w_consistency=0.35, w_depth=0.25, w_tempo=0.15, w_endurance=0.25,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.35, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

WALL_BALL_BTB = DrillSpec(
    key="lax_wall_ball_btb",
    name="Wall Ball - Behind the Back",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'Catch, wrap behind the back, release. Showy, but it is real hand control and it is how a player learns where the head is without looking. The app counts your reps but cannot see behind you, so this earns the same as any other wall ball.'
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.02, up_threshold=0.13,
        min_rep_ms=500, max_rep_ms=6_000, rising_completes=True,
    ),
    # A lower cap than the rest of the routine on purpose. This is a garnish,
    # and a child grinding 600 behind-the-back reps is not building a lacrosse
    # player.
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=200, cap_pool="lax_wall_ball", diminishing_after_reps=80),
    validation=ValidationSpec(
        max_reps_per_second=2.5, min_reps_per_second=0.06, min_reps=8
    ),
    # One camera and no stick: the hands travel the same path as a plain
    # wall ball, so the app counts the reps honestly and cannot confirm
    # the pattern. It pays the plain rate for exactly that reason.
    pattern_verified=False,
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint="Wrap behind the back and release. Slow is fine.",
    quality=QualitySpec(
        # The hand never gets as high behind the back, so the target reflects
        # the pattern rather than marking every rep short.
        target_rom=0.36,
        consistency_target=0.22,
        tempo_min_ms=700, tempo_max_ms=3_200,
        w_consistency=0.40, w_depth=0.20, w_tempo=0.15, w_endurance=0.25,
        min_reps=10,
    ),
    load=LoadSpec(load_per_rep=0.30, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

WALL_BALL_SPLIT = DrillSpec(
    key="lax_wall_ball_split",
    name="Wall Ball - Split Dodge",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'Catch, split dodge, throw from the new hand. Footwork and hands in one rep, which is how they happen in a game. The app counts the hands and cannot see the split, so this earns the same as any other wall ball.'
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.32,
    ),
    counter=CounterSpec(
        down_threshold=-0.05, up_threshold=0.18,
        min_rep_ms=700,
        # Long, because the dodge happens between the catch and the throw and
        # a rep that takes four seconds is a rep done properly, not a pause.
        max_rep_ms=9_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, cap_pool="lax_wall_ball", diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=1.6, min_reps_per_second=0.05, min_reps=8
    ),
    # One camera and no stick: the hands travel the same path as a plain
    # wall ball, so the app counts the reps honestly and cannot confirm
    # the pattern. It pays the plain rate for exactly that reason.
    pattern_verified=False,
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=WALL_BALL_SOUND,
    setup_hint="Catch, plant, split, throw from the other hand. Sell the dodge.",
    quality=QualitySpec(
        target_rom=0.46,
        consistency_target=0.20,
        tempo_min_ms=900, tempo_max_ms=4_500,
        w_consistency=0.30, w_depth=0.30, w_tempo=0.15, w_endurance=0.25,
        min_reps=10,
    ),
    # Legs are doing real work here as well as the shoulder, so it carries
    # more load per rep than a standing throw.
    load=LoadSpec(load_per_rep=0.70, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

#: Shooting is one impact per rep, like wall ball, but far fewer and far
#: harder, a few seconds apart while the shooter collects the next ball. The
#: floor sits under the quickest honest reload; it only matters before the
#: athlete's own rhythm is learned. Release time means nothing here -- there is
#: no catch -- and hand comes from the stick, as for wall ball.
SHOOTING_SOUND = SoundSpec(min_cycle_ms=1_200)

SHOOTING = DrillSpec(
    key="lax_shooting",
    name="Shooting",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Shoot at a goal, net or wall from a marked spot. Counts each shot "
        "and, with the microphone on, gives every shot an approximate speed: "
        "the time from your release to the ball hitting the net, over the "
        "distance you shot from. It cannot see whether a shot went in."
    ),
    signal=SignalSpec(
        kind=SignalKind.WALL_BALL_CYCLE,
        joints=("left_wrist", "right_wrist", "left_shoulder", "right_shoulder"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        # The same top-hand reading as wall ball: a shot comes from the same
        # load-and-release, harder. Reps are slower and further apart.
        down_threshold=-0.05,
        up_threshold=0.18,
        min_rep_ms=1_000,
        max_rep_ms=20_000,
        rising_completes=True,
    ),
    # Pays what wall ball pays. Both read the same top-hand signal, so a
    # higher rate here would pay a child to pick "Shooting" and do wall ball
    # (test_drills enforces it). Tapered early, and the day is budgeted as
    # shots by age rather than minutes: every shot is a maximal throw, so the
    # right number is a count, the way youth throwing guidance is written.
    #
    # These are the shots that COUNT on 0FFDAYS for a travel player on top of
    # practice and games the app never sees, so they sit well inside the
    # throwing ceiling for the age (load.THROW_CEILING_BY_AGE: 90 at 10,
    # 105 at 12, 120 at 14, 135 at 16, 150 at 18) and leave room for wall
    # ball on the same day. Shaped by pitch-count guidance, not quoted from
    # it; a coaching estimate to be revisited with the club, as one row.
    scoring=ScoringSpec(
        xp_per_rep=1.0, daily_rep_cap=150, diminishing_after_reps=60,
        daily_cap_by_age=((10, 40), (12, 60), (14, 80), (16, 100), (200, 120)),
    ),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.01, min_reps=5,
        min_duration_ms=20_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    sound=SHOOTING_SOUND,
    shot=ShotSpec(),
    setup_hint=(
        "Mark a spot 7 to 15 yards from the goal -- 8 is the usual -- and shoot "
        "from it. Prop the phone beside you, level with the spot, back camera "
        "facing the goal with the whole goal in view: it measures the distance "
        "from the goal itself and hears the net. Each shot's speed comes from "
        "that sound, and the further out you are, the finer it is."
    ),
    quality=QualitySpec(
        target_rom=0.55,
        consistency_target=0.20,
        tempo_min_ms=1_000, tempo_max_ms=12_000,
        w_consistency=0.40, w_depth=0.35, w_tempo=0.05, w_endurance=0.20,
        min_reps=8,
    ),
    # Every shot is a maximal overhead throw: the heaviest throw this app
    # counts, and the one a throwing ceiling exists for. It counts toward the
    # day's throws exactly like wall ball, and weighs more load per rep.
    load=LoadSpec(load_per_rep=1.2, throws_per_rep=1.0, tissue=Tissue.THROWING),
)

GROUND_BALL = DrillSpec(
    key="lax_ground_ball",
    name="Ground Balls",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Roll the ball out, scoop through it, come up ready. The most "
        "repeated skill in the sport after passing, and the one that decides "
        "most youth games."
    ),
    signal=SignalSpec(
        # Whole-body height, not a joint angle: a scoop is the body dropping
        # over the ball and driving back up, and the hands are busy holding a
        # stick the camera cannot see anyway.
        kind=SignalKind.BODY_HEIGHT,
        joints=(),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=0.30, up_threshold=0.80,
        # Nobody scoops properly in under a second. A faster cycle is a bend,
        # not a ground ball.
        min_rep_ms=900, max_rep_ms=8_000, rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.5, daily_rep_cap=300, diminishing_after_reps=100),
    validation=ValidationSpec(
        max_reps_per_second=1.2, min_reps_per_second=0.05,
        min_reps=8, min_duration_ms=20_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL,
    setup_hint=(
        "Roll the ball a few feet, scoop through it and come up. Phone side-on "
        "so it can see you get low."
    ),
    quality=QualitySpec(
        # Getting low is the whole skill. A shallow bend is the single most
        # common fault and the one this score should be about.
        target_rom=0.68,
        tempo_min_ms=1_100, tempo_max_ms=5_000,
        w_consistency=0.25, w_depth=0.45, w_tempo=0.10, w_endurance=0.20,
        min_reps=8,
    ),
    load=LoadSpec(
        load_per_rep=1.4,
        # No overhead throw, so this must not inflate throwing volume -- the
        # thing that hurts young shoulders. It is a legs-and-back drill.
        throws_per_rep=0.0,
        tissue=Tissue.LOWER_BODY,
    ),
)


#: The everyday ground-ball routine: one ball, hands and feet for minutes on
#: end -- scoop, push it along ("goose" it), kick it, chase it, in every
#: direction and at every speed. Timed rather than counted, on purpose.
#:
#: Measured on reference footage before this was written: the touches are
#: wrist and stick work, and in a 3.3-second close-up the stick head was at
#: the ball 6-8 times while the hands dipped twice. A pose counter would credit
#: a kid doing it properly with a fraction of their work. What one camera can
#: see honestly is the movement around the ball, so the clock runs while they
#: are moving, and the session reports how many times they changed direction
#: and how much ground they covered. Getting low is the plain Ground Balls
#: drill's job; this one is hands and feet.
EVERYDAY_GROUND_BALLS = DrillSpec(
    key="lax_ground_ball_everyday",
    name="Everyday Ground Balls",
    sport="lacrosse",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.HOLD_SECONDS,
    description=(
        "One ball, a few minutes, keep it moving: scoop it, push it along the "
        "ground with your stick, kick it, chase it, go forward, back and side "
        "to side at different speeds. The clock runs while you are moving. It "
        "counts your direction changes and ground covered, not pickups, "
        "because the camera cannot see the ball go into the stick."
    ),
    signal=SignalSpec(
        kind=SignalKind.FOOTWORK_MOTION,
        joints=("left_hip", "right_hip", "left_wrist", "right_wrist"),
        # Light smoothing: the signal is already a one-second average, and a
        # heavier hand here makes the clock lag a kid who starts moving.
        smoothing=0.5,
    ),
    counter=CounterSpec(
        # The band the clock runs in, in torso lengths per second. Below 0.55
        # is standing about (measured 0.1-0.4); the ceiling only rules out a
        # camera being swung around, which reads as impossible speed.
        down_threshold=0.55,
        up_threshold=12.0,
        min_rep_ms=1_000,
        max_rep_ms=600_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=22.0),
    validation=ValidationSpec(min_reps=0, min_duration_ms=60_000),
    tracks_handedness=False,
    # The shared lacrosse ball, in confirm mode as on every lacrosse drill: it
    # can corroborate that a ball was there and never blocks a session.
    ball=LACROSSE_BALL,
    setup_hint=(
        "Prop the phone far enough back to see you from head to feet across a "
        "few steps of space. Keep the ball moving the whole time: scoop, push, "
        "kick, chase, every direction."
    ),
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=600_000,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.0, w_endurance=0.30,
    ),
    # Constant low-level stepping and bending for minutes: real leg work, no
    # throwing at all, so it must not touch the throwing ceiling.
    load=LoadSpec(load_per_rep=0.0, load_per_minute=6.0, throws_per_rep=0.0,
                  tissue=Tissue.LOWER_BODY),
)


FACEOFF_CLAMP = DrillSpec(
    key="lax_faceoff_clamp",
    name="Face-Off Clamp",
    sport="lacrosse",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "From the down stance: clamp, rip the ball back, come up to ready, "
        "reset. Repeated for speed rather than volume, a face-off is won in "
        "the first half second and lost in the next two."
    ),
    signal=SignalSpec(
        # Top wrist against the hip on the same side. In the stance the hands
        # are near the ground, well below the hip; the rip and recovery brings
        # them back up. That vertical travel is the part of a clamp pose can
        # actually see.
        #
        # What it CANNOT see is the clamp itself, which is a wrist rotation
        # around a stick the camera does not know exists. This drill measures
        # how fast and how repeatably the hands move, not whether the ball was
        # trapped -- and the description, the cues and the README all say so
        # rather than letting a FOGO assume otherwise.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_wrist",
        reference="right_hip",
        # Light smoothing: this is a fast movement and smoothing it hard would
        # flatten exactly the snap being measured.
        smoothing=0.20,
    ),
    counter=CounterSpec(
        down_threshold=-0.32,
        up_threshold=-0.08,
        # Explosive by nature. A clamp slower than this is a rehearsal, not a
        # rep, but the floor still has to allow a genuinely quick one.
        min_rep_ms=260,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=250, diminishing_after_reps=100),
    validation=ValidationSpec(
        max_reps_per_second=3.5, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    tracks_handedness=True,
    ball=LACROSSE_BALL_FAST,
    setup_hint=(
        "Down in your stance with a ball. Phone side-on and low so it can see "
        "your hands. Clamp, rip, up, reset."
    ),
    quality=QualitySpec(
        target_rom=0.24,
        # Tighter than most drills: a clamp that varies is a clamp that loses.
        consistency_target=0.12,
        tempo_min_ms=260,
        tempo_max_ms=1_200,
        # The only drill in the catalogue where tempo outweighs range. Everything
        # else here is about doing a movement fully; this one is about doing it
        # before the other kid does.
        w_consistency=0.35,
        w_depth=0.20,
        w_tempo=0.35,
        w_endurance=0.10,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=1.0,
        # Nothing goes overhead, so this must not touch throwing volume. It is
        # a crouched, explosive whole-body movement.
        throws_per_rep=0.0,
        tissue=Tissue.WHOLE_BODY,
    ),
)


GOALIE_SAVES = DrillSpec(
    key="lax_goalie_saves",
    name="Goalie Save Positions",
    sport="lacrosse",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        'The app calls a spot, high, hip, low, either side, or five hole, and you drive BOTH hands and your lead foot to it, then reset. Reaching with one arm does not count: the app measures your hands together, so a one-armed stab moves the measurement half as far and never registers as a save. There is no ball and no shooter, this trains the path to the spot, not reading a shot, and it is not a save percentage.'
    ),
    signal=SignalSpec(
        # The one drill in the catalogue where the athlete is sent somewhere
        # different every rep, which breaks every height signal here: a high
        # save moves the hands up and a low save moves them down, so no single
        # threshold pair can count both.
        #
        # What every save has in common is that the hands leave the ready
        # position and come back. Measured as reach -- distance from the chest
        # -- that is a clean oscillation whichever direction the save went, and
        # the *direction* is recovered separately by classifying where the
        # hands were at full extension.
        kind=SignalKind.SAVE_REACH,
        # By far the lightest smoothing in the catalogue, and the reason is
        # that this drill measures *when* rather than only *how much*. Every
        # other drill can afford a filter that lags a few frames, because a rep
        # counted 120ms late is still one rep. Here the timestamp is the
        # measurement, so at 0.35 the filter's own lag would be a fifth of the
        # reaction being reported -- and it would land on every rep in the same
        # direction, which makes it a bias rather than noise.
        #
        # Reach is a distance across a whole torso length, so it tolerates the
        # jitter this lets through far better than a single-joint angle would.
        smoothing=0.55,
    ),
    counter=CounterSpec(
        # Ready position sits around 0.5 torso lengths from the chest with the
        # elbows bent; a committed save to a corner puts the hands out past
        # 1.2. The firing line sits below full extension deliberately: it marks
        # the point the save was committed to, which is both what a shooter
        # reacts to and what stays comparable between a long reach and a short
        # one.
        down_threshold=0.70,
        up_threshold=0.95,
        # A save is fast. Below this the hands never really left ready.
        min_rep_ms=320,
        # Shorter than the cue period, so a rep can never straddle two cues.
        max_rep_ms=2_200,
        rising_completes=True,
    ),
    cues=CueSpec(
        # Every cell except the two the camera cannot honestly separate: a
        # chest-high or hip-high ball straight at the goalie needs the hands to
        # come forward rather than sideways, and forward is the one direction a
        # single phone camera reads worst. Both stay *observable*, so drifting
        # to the middle instead of driving to a corner is still reported -- it
        # is simply never asked for.
        zones=(
            "high_left", "high_right",
            "mid_left", "mid_right",
            "low_left", "low_right", "low_centre",
        ),
        lead_in_ms=4_000,
        period_ms=2_400,
        show_ms=900,
        # Roughly what a well-drilled youth goalie manages from ready to
        # extended. Used to describe, never to grade.
        quick_ms=700,
        late_ms=1_600,
    ),
    scoring=ScoringSpec(xp_per_rep=1.5, daily_rep_cap=200, diminishing_after_reps=80),
    validation=ValidationSpec(
        # Cues arrive every 2.4s, so a genuine session cannot exceed roughly
        # 0.42 reps/s of *answers*. The ceiling allows for resets and fidgets
        # between cues without letting a machine-gun claim through.
        max_reps_per_second=1.5,
        min_reps_per_second=0.05,
        min_reps=10,
        # lead-in plus the fourteen cues the breakdown needs.
        min_duration_ms=40_000,
    ),
    tracks_handedness=True,
    setup_hint=(
        "Stand in your stance in the goal or against a wall, phone straight in "
        "front of you at hip height, far enough back that your whole body and "
        "both hands stay in frame. Face the phone square, turned sideways it "
        "cannot tell your left from your right. Two hands on the stick the "
        "whole time. Wait for the first call."
    ),
    quality=QualitySpec(
        # Ready to full extension and back, measured on the near-raw signal
        # this drill uses -- so the span is close to the real one rather than
        # the flattened version a heavier filter would leave.
        target_rom=0.75,
        consistency_target=0.16,
        tempo_min_ms=320,
        tempo_max_ms=1_600,
        # Tempo is weighted up because arriving late is the failure mode here,
        # but not as far as the face-off clamp: a goalie who gets there fast
        # with the hands half-extended has not made the save.
        w_consistency=0.30,
        w_depth=0.30,
        w_tempo=0.25,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=0.9,
        # Explosive and whole-body, and nothing goes overhead -- this must not
        # touch throwing volume. A goalie's shoulder problem is not a throwing
        # problem.
        throws_per_rep=0.0,
        tissue=Tissue.WHOLE_BODY,
    ),
)

# --------------------------------------------------------------------------
# Strength
# --------------------------------------------------------------------------

PUSH_UP = DrillSpec(
    key="gen_push_up",
    name="Push-Ups",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Elbow angle cycles from locked out, to below 90 degrees, back to locked out.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_elbow", "left_wrist"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=95.0,   # chest down
        up_threshold=155.0,    # arms extended
        min_rep_ms=600,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=400, diminishing_after_reps=100),
    validation=ValidationSpec(max_reps_per_second=1.8, min_reps=5),
    setup_hint="Phone on the ground, side-on, 6-8 feet away. Whole body in frame.",
    quality=QualitySpec(
        # Elbow sweeping from about 70 degrees at the bottom to lockout.
        target_rom=94.0,
        tempo_min_ms=800,
        tempo_max_ms=4_000,
        # Depth carries the most weight: a half push-up is the classic way to
        # inflate a rep count.
        w_consistency=0.25,
        w_depth=0.45,
        w_tempo=0.10,
        w_endurance=0.20,
    ),
    load=LoadSpec(load_per_rep=1.2, tissue=Tissue.UPPER_BODY),
)

SQUAT = DrillSpec(
    key="gen_squat",
    name="Bodyweight Squats",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Knee angle cycles from standing, through parallel or below, back to standing.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_hip", "left_knee", "left_ankle"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=100.0,
        up_threshold=160.0,
        min_rep_ms=700,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=500, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=1.5, min_reps=5),
    setup_hint="Side-on to the phone so the knee bend is visible.",
    quality=QualitySpec(
        target_rom=78.0,
        tempo_min_ms=900,
        tempo_max_ms=4_500,
        w_consistency=0.25,
        w_depth=0.45,
        w_tempo=0.10,
        w_endurance=0.20,
    ),
    load=LoadSpec(load_per_rep=1.0, tissue=Tissue.LOWER_BODY),
)

SIT_UP = DrillSpec(
    key="gen_sit_up",
    name="Sit-Ups",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Hip angle closes as the torso comes up, opens on the way back down.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=70.0,    # torso up, hip closed
        up_threshold=125.0,     # torso back down
        min_rep_ms=600,
        max_rep_ms=8_000,
        rising_completes=False,  # the rep completes at the top of the crunch
    ),
    scoring=ScoringSpec(xp_per_rep=0.8, daily_rep_cap=600, diminishing_after_reps=200),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=5),
    setup_hint="Phone on the ground, side-on, level with your hips.",
    quality=QualitySpec(
        target_rom=72.0,
        tempo_min_ms=700,
        tempo_max_ms=3_500,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.10,
        w_endurance=0.25,
    ),
    load=LoadSpec(load_per_rep=0.6, tissue=Tissue.CORE),
)

PULL_UP = DrillSpec(
    key="gen_pull_up",
    name="Pull-Ups",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Nose rises past the wrist line at the top of each rep.",
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="nose",
        reference="left_wrist",
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.30,   # hanging, head well below hands
        up_threshold=-0.02,     # chin at hand level
        min_rep_ms=800,
        max_rep_ms=12_000,
    ),
    scoring=ScoringSpec(xp_per_rep=4.0, daily_rep_cap=120, diminishing_after_reps=40),
    validation=ValidationSpec(max_reps_per_second=1.0, min_reps=3, min_duration_ms=8_000),
    setup_hint="Phone facing you head-on, far enough back to keep the bar in frame.",
    quality=QualitySpec(
        target_rom=0.36,
        consistency_target=0.18,
        tempo_min_ms=1_000,
        tempo_max_ms=6_000,
        # Endurance weighted high: pull-up form degrades faster than any other
        # drill here, and the last two reps are usually the worst.
        w_consistency=0.20,
        w_depth=0.40,
        w_tempo=0.05,
        w_endurance=0.35,
        min_reps=5,
    ),
    load=LoadSpec(load_per_rep=3.0, tissue=Tissue.UPPER_BODY),
)

# --------------------------------------------------------------------------
# Speed / agility / conditioning
# --------------------------------------------------------------------------

JUMPING_JACK = DrillSpec(
    key="gen_jumping_jack",
    name="Jumping Jacks",
    sport="general",
    category=Category.CONDITIONING,
    stimulus=Stimulus.ENDURANCE,
    metric=Metric.REPS,
    description="Wrists travel above the shoulder line and back down each rep.",
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_wrist",
        reference="left_shoulder",
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=-0.25,
        up_threshold=0.20,
        min_rep_ms=350,
        max_rep_ms=4_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.4, daily_rep_cap=1_000, diminishing_after_reps=300),
    validation=ValidationSpec(max_reps_per_second=3.5, min_reps=10),
    setup_hint="Head-on to the phone, full body in frame.",
    quality=QualitySpec(
        target_rom=0.56,
        consistency_target=0.18,
        tempo_min_ms=400,
        tempo_max_ms=1_500,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.15,
        w_endurance=0.20,
    ),
    load=LoadSpec(load_per_rep=0.25, tissue=Tissue.WHOLE_BODY),
)

HIGH_KNEES = DrillSpec(
    key="gen_high_knees",
    name="High Knees",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description="Each knee drive above hip height counts as one rep.",
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_knee",
        reference="left_hip",
        smoothing=0.22,
    ),
    counter=CounterSpec(
        down_threshold=-0.35,
        up_threshold=-0.05,
        min_rep_ms=200,
        max_rep_ms=2_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.25, daily_rep_cap=1_500, diminishing_after_reps=400),
    validation=ValidationSpec(max_reps_per_second=5.0, min_reps=20),
    setup_hint="Head-on, 8 feet back. Drive the knee above the hip.",
    quality=QualitySpec(
        target_rom=0.38,
        consistency_target=0.20,
        tempo_min_ms=200,
        tempo_max_ms=900,
        # Knee height is the whole drill -- a shuffle with low knees is not
        # this exercise.
        w_consistency=0.25,
        w_depth=0.45,
        w_tempo=0.15,
        w_endurance=0.15,
        min_reps=20,
    ),
    load=LoadSpec(load_per_rep=0.20, tissue=Tissue.LOWER_BODY),
)

BURPEE = DrillSpec(
    key="gen_burpee",
    name="Burpees",
    sport="general",
    category=Category.CONDITIONING,
    stimulus=Stimulus.ENDURANCE,
    metric=Metric.REPS,
    description="Hip height drops to the floor and returns to standing each rep.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.40),
    counter=CounterSpec(
        down_threshold=0.25,
        up_threshold=0.75,
        min_rep_ms=1_200,
        max_rep_ms=15_000,
    ),
    scoring=ScoringSpec(xp_per_rep=2.5, daily_rep_cap=200, diminishing_after_reps=60),
    validation=ValidationSpec(max_reps_per_second=0.9, min_reps=5),
    setup_hint="Side-on, far enough back to stay in frame standing and prone.",
    quality=QualitySpec(
        target_rom=0.74,
        consistency_target=0.18,
        tempo_min_ms=1_500,
        tempo_max_ms=8_000,
        w_consistency=0.25,
        w_depth=0.35,
        w_tempo=0.10,
        w_endurance=0.30,
        min_reps=5,
    ),
    load=LoadSpec(load_per_rep=2.5, tissue=Tissue.WHOLE_BODY),
)

SQUAT_JUMP = DrillSpec(
    key="gen_squat_jump",
    name="Squat Jumps",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description="Explosive jump out of a squat. Counts each full extension.",
    # Smoothing deliberately light. An exponential filter attenuates a fast
    # oscillation, and at 0.20 a one-second jump cycle lost ~27% of its
    # amplitude -- enough that the signal never fell back far enough to re-arm
    # and the drill counted one rep in twenty-four. Explosive drills need the
    # amplitude preserved; hysteresis and the refractory window handle jitter.
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.45),
    counter=CounterSpec(
        down_threshold=0.45,
        up_threshold=0.95,
        min_rep_ms=500,
        max_rep_ms=5_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.8, daily_rep_cap=250, diminishing_after_reps=80),
    validation=ValidationSpec(max_reps_per_second=1.8, min_reps=5),
    setup_hint="Side-on, full body in frame at the top of the jump.",
    quality=QualitySpec(
        target_rom=0.63,
        tempo_min_ms=600,
        tempo_max_ms=3_000,
        # Power drills live or die on whether the last jumps match the first.
        w_consistency=0.25,
        w_depth=0.35,
        w_tempo=0.10,
        w_endurance=0.30,
    ),
    load=LoadSpec(
        # Plyometrics are the highest impact-per-rep work here, and the drill
        # most worth capping when an athlete is already in a heavy week.
        load_per_rep=2.2,
        tissue=Tissue.LOWER_BODY,
    ),
)

LATERAL_BOUND = DrillSpec(
    key="gen_lateral_bound",
    name="Lateral Bounds",
    sport="general",
    category=Category.AGILITY,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Side-to-side skater bounds. Counts each single-leg landing, tracked "
        "per side so imbalance shows up."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="right_ankle",
        smoothing=0.22,
    ),
    counter=CounterSpec(
        down_threshold=-0.12,
        up_threshold=0.12,
        min_rep_ms=300,
        max_rep_ms=4_000,
        counts_both_ways=True,  # each landing, left and right, is one rep
    ),
    scoring=ScoringSpec(xp_per_rep=0.9, daily_rep_cap=400, diminishing_after_reps=120),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=10),
    tracks_handedness=True,  # reported as left/right *legs* for this drill
    setup_hint="Head-on to the phone with room to bound both directions.",
    quality=QualitySpec(
        target_rom=0.31,
        consistency_target=0.20,
        tempo_min_ms=350,
        tempo_max_ms=1_800,
        w_consistency=0.35,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.4, tissue=Tissue.LOWER_BODY),
)

PLANK = DrillSpec(
    key="gen_plank",
    name="Plank Hold",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Timed hold. The clock only runs while the body stays within a "
        "straight-line tolerance, so sagging pauses it."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_ankle"),
        smoothing=0.40,
    ),
    counter=CounterSpec(
        # For hold drills the thresholds define the *valid* band rather than a
        # rep cycle: the hold counts while the body line stays above
        # down_threshold degrees.
        down_threshold=155.0,
        up_threshold=200.0,
        min_rep_ms=1_000,
        max_rep_ms=600_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=30.0, daily_rep_cap=1),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000
    ),
    setup_hint="Side-on, phone on the ground. Shoulders, hips and ankles in frame.",
    quality=QualitySpec(
        # Hold drills score on time genuinely spent in position rather than
        # range of motion, so target_rom is nominal.
        target_rom=1.0,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=6.0, tissue=Tissue.CORE),
)


# ---------------------------------------------------------------------------
# Broader bodyweight work
#
# Added when the product went multi-sport. Every one of these is a bodyweight
# movement with an unambiguous pose signal -- which is exactly why the list
# does not contain dribbling, juggling, serving or shooting. Those need the
# ball tracked, not the body, and a drill that miscounts is worse than one that
# does not exist. Sport-specific *skill* work is coached through film and
# assignments instead.
# ---------------------------------------------------------------------------

GEN_LUNGE = DrillSpec(
    key="gen_lunge",
    name="Alternating Lunges",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Step forward, knee down, drive back. Counts each leg.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_hip", "left_knee", "left_ankle"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=105.0,
        up_threshold=158.0,
        min_rep_ms=600,
        max_rep_ms=6_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=400, diminishing_after_reps=140),
    validation=ValidationSpec(max_reps_per_second=1.4, min_reps=6),
    setup_hint="Side-on, hips and both knees in frame.",
    # Same knee-angle signal as the squat, and a lunge's trace sits inside a
    # squat's -- so the app cannot tell which one was done and must not pay
    # more for saying 'lunge'.
    pattern_verified=False,
    quality=QualitySpec(
        target_rom=72.0,
        tempo_min_ms=700,
        tempo_max_ms=3_500,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.10, w_endurance=0.20,
    ),
    load=LoadSpec(load_per_rep=1.2, tissue=Tissue.LOWER_BODY),
)

GEN_GLUTE_BRIDGE = DrillSpec(
    key="gen_glute_bridge",
    name="Glute Bridges",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Hips up until shoulders, hips and knees line up. Counts each lift.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=118.0,
        up_threshold=163.0,
        min_rep_ms=600,
        max_rep_ms=6_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.9, daily_rep_cap=400, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=1.5, min_reps=6),
    setup_hint="Side-on, lying down, knees bent and hips in frame.",
    quality=QualitySpec(
        target_rom=58.0,
        tempo_min_ms=700,
        tempo_max_ms=3_500,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.10, w_endurance=0.20,
    ),
    load=LoadSpec(load_per_rep=0.8, tissue=Tissue.LOWER_BODY),
)

GEN_MOUNTAIN_CLIMBER = DrillSpec(
    key="gen_mountain_climber",
    name="Mountain Climbers",
    sport="general",
    category=Category.CONDITIONING,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description="Knees driving to the chest from a plank. Counts each drive.",
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_knee",
        reference="left_hip",
        # Fast oscillation, so smoothing stays light for the same reason squat
        # jumps needed it: a heavy filter eats the amplitude and the signal
        # never falls back far enough to re-arm.
        smoothing=0.45,
    ),
    counter=CounterSpec(
        down_threshold=-0.05,
        up_threshold=0.28,
        min_rep_ms=260,
        max_rep_ms=3_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.5, daily_rep_cap=600, diminishing_after_reps=200),
    validation=ValidationSpec(max_reps_per_second=3.5, min_reps=10),
    setup_hint="Side-on in a plank, hips and knees in frame.",
    quality=QualitySpec(
        # 0.40 rather than the 0.33 first guessed: the calibration harness
        # measures a textbook knee drive at ~0.42, and a target below what a
        # perfect rep scores would hand out full depth for a half rep.
        target_rom=0.40,
        tempo_min_ms=280,
        tempo_max_ms=1_600,
        w_consistency=0.35, w_depth=0.30, w_tempo=0.10, w_endurance=0.25,
    ),
    load=LoadSpec(load_per_rep=0.5, load_per_minute=2.0, tissue=Tissue.WHOLE_BODY),
)

GEN_TUCK_JUMP = DrillSpec(
    key="gen_tuck_jump",
    name="Tuck Jumps",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description="Jump and pull both knees up. Counts each landing.",
    # Same light smoothing as squat jumps, and for the same reason.
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.45),
    counter=CounterSpec(
        down_threshold=0.42,
        up_threshold=1.00,
        min_rep_ms=450,
        max_rep_ms=4_000,
    ),
    scoring=ScoringSpec(xp_per_rep=2.0, daily_rep_cap=200, diminishing_after_reps=60),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=5),
    setup_hint="Side-on, full body in frame at the top of the jump.",
    quality=QualitySpec(
        target_rom=0.68,
        tempo_min_ms=550,
        tempo_max_ms=2_500,
        w_consistency=0.25, w_depth=0.35, w_tempo=0.10, w_endurance=0.30,
    ),
    load=LoadSpec(
        # The highest impact per rep in the catalog alongside squat jumps.
        load_per_rep=2.4,
        tissue=Tissue.LOWER_BODY,
    ),
)

GEN_DEAD_BUG = DrillSpec(
    key="gen_dead_bug",
    name="Dead Bugs",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description="Opposite arm and leg out, slow and controlled. Counts each extension.",
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=105.0,
        up_threshold=158.0,
        min_rep_ms=900,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=120),
    validation=ValidationSpec(max_reps_per_second=1.0, min_reps=6),
    setup_hint="Side-on, lying on your back with hips and knees in frame.",
    quality=QualitySpec(
        target_rom=66.0,
        # Rushing this one is the whole failure mode, so the tempo window is
        # deliberately slow and the consistency weight high.
        tempo_min_ms=1_000,
        tempo_max_ms=5_000,
        w_consistency=0.40, w_depth=0.30, w_tempo=0.15, w_endurance=0.15,
    ),
    load=LoadSpec(load_per_rep=0.6, tissue=Tissue.CORE),
)

GEN_WALL_SIT = DrillSpec(
    key="gen_wall_sit",
    name="Wall Sit",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Timed hold against a wall. The clock runs while the knees stay near "
        "a right angle, so sliding up pauses it."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_hip", "left_knee", "left_ankle"),
        smoothing=0.40,
    ),
    counter=CounterSpec(
        # Hold drills use the thresholds as a valid band rather than a rep
        # cycle: the clock runs while the knee angle sits inside it.
        down_threshold=70.0,
        up_threshold=125.0,
        min_rep_ms=1_000,
        max_rep_ms=600_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=26.0),
    validation=ValidationSpec(min_reps=0),
    setup_hint="Side-on, back against a wall, hips and knees in frame.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=600_000,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=7.0, tissue=Tissue.LOWER_BODY),
)

GEN_HOLLOW_HOLD = DrillSpec(
    key="gen_hollow_hold",
    name="Hollow Hold",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Timed hold on your back, shoulders and legs off the floor. The clock "
        "stops when your feet or shoulders drop."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.40,
    ),
    counter=CounterSpec(
        down_threshold=118.0,
        up_threshold=168.0,
        min_rep_ms=1_000,
        max_rep_ms=600_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=30.0),
    validation=ValidationSpec(min_reps=0),
    setup_hint="Side-on, lying on your back with your whole body in frame.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=600_000,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=6.0, tissue=Tissue.CORE),
)

GEN_SIDE_PLANK = DrillSpec(
    key="gen_side_plank",
    name="Side Plank",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Timed hold on one forearm. The clock runs while your hips stay up "
        "in a straight line."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_ankle"),
        smoothing=0.40,
    ),
    counter=CounterSpec(
        down_threshold=155.0,
        up_threshold=200.0,
        min_rep_ms=1_000,
        max_rep_ms=600_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=28.0),
    validation=ValidationSpec(min_reps=0),
    # Side-on, not head-on: from the head or feet end the body is foreshortened
    # and pose found it in 22% of a labeled clip (0 s timed); side-on, the
    # whole length runs across the screen and the same hold timed exactly.
    setup_hint="Side-on to the phone, on one forearm, whole body across the screen from head to feet.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=600_000,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=5.5, tissue=Tissue.CORE),
)


# ---------------------------------------------------------------------------
# Ball drills
#
# The first drills in this catalog that read the ball rather than the body.
# Everything here would count a kid standing still if the ball were not
# required, so `required=True` is doing real work: below the track-quality
# floor these refuse rather than degrade.
#
# The `parts` lists are what separates one drill from another. A ball bouncing
# at ankle height is a juggle if a foot is next to it and a dribble if nothing
# is, which is why the contact classifier checks landmarks before the floor.
# ---------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Soccer
#
# The first sport here played with the feet, and the machinery transfers almost
# unchanged: `attribute_side` reads which foot took the ball exactly as it reads
# which hand, so the alternation rules built for basketball make a weak-foot
# drill and an alternating drill genuinely verifiable.
#
# What does not transfer is heading, and that is a decision rather than a gap.
# See the note on the parts list below.
# --------------------------------------------------------------------------
# The three qualities the general catalogue had no way to train
#
# These are `gen_` drills rather than sport drills, and they were found by
# building the judged sports -- gymnastics, cheer and dance -- whose plans were
# made entirely of the eighteen movements above. Nothing was wrong with those
# plans. What was wrong was the shelf they were picked from: eighteen movements
# that between them never once measured an ankle, never went overhead, and
# never asked an athlete to hang.
#
# All three sit in the general catalogue because none of them belong to a
# sport. A calf raise is the launching mechanism for every jump in this
# product.
# --------------------------------------------------------------------------
# The two explosive qualities the general catalogue could not train
#
# Audited rather than guessed. With every drill labelled by what it actually
# develops, the general shelf turned out to hold exactly three power drills --
# a squat jump, a tuck jump and a lateral bound -- and nothing at all for
# reactive quickness. Ten position plans across seven sports contained no power
# or quickness work whatsoever.
#
# These are the two missing qualities that a phone can genuinely verify.
# Several others cannot be, and are deliberately absent rather than
# approximated: a broad jump is horizontal distance the camera cannot measure,
# a split jump is a squat jump the camera cannot tell apart, and an explosive
# push-up is distinguished from an ordinary one by airtime that a side-on view
# does not see.
# --------------------------------------------------------------------------
# Running mechanics
#
# Two drills, and the smallest sport-facing addition in the catalogue, because
# the honest finding for track and cross country is that their solo work was
# almost entirely built already: high knees, pogo hops, calf raises, lunges,
# glute bridges, skater bounds and single-leg strength all arrived through
# other sports. What was genuinely missing was the back half of the running
# cycle and the position a sprinter holds while producing it.
#
# The rest of what these two sports need is not a drill at all. See the run log
# in store.py -- the load model could not see running, which for these athletes
# is the only thing that hurts them.
# --------------------------------------------------------------------------

GEN_BUTT_KICK = DrillSpec(
    key="gen_butt_kick",
    name="Butt Kicks",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Heels snapping up towards your backside, quickly, staying tall. The "
        "front half of a running stride has a drill and the back half did not. "
        "This is the back half."
    ),
    signal=SignalSpec(
        # The heel against the knee on the same leg. High knees measure the
        # knee against the hip, which is the recovery of the leg in FRONT; this
        # measures the heel folding up behind, which nothing else here sees.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="left_knee",
        smoothing=0.55,
    ),
    counter=CounterSpec(
        # Standing puts the ankle roughly two thirds of a torso below the knee;
        # a real butt kick brings it up level with it or higher.
        down_threshold=-0.45,
        up_threshold=0.05,
        min_rep_ms=180,
        max_rep_ms=1_500,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.3,
        daily_rep_cap=700,
        diminishing_after_reps=300,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=5.0, min_reps_per_second=1.20,
        min_reps=30, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height so it can see your heel come up "
        "behind you. Square to you it cannot see the fold at all."
    ),
    quality=QualitySpec(
        # Measured, not guessed. Standing puts the ankle about 0.68 torso
        # lengths below the knee and a real fold takes it slightly above, so a
        # textbook rep covers 0.8. The 0.55 I first wrote would have paid full
        # depth for a fold that stopped at mid-calf -- which is exactly what a
        # tired butt kick turns into.
        target_rom=0.80,
        consistency_target=0.10,
        consistency_ceiling=0.30,
        tempo_min_ms=180,
        tempo_max_ms=700,
        # Tempo and range together: a slow butt kick is a hamstring stretch.
        w_consistency=0.25,
        w_depth=0.30,
        w_tempo=0.30,
        w_endurance=0.15,
        min_reps=30,
    ),
    load=LoadSpec(load_per_rep=0.08, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

GEN_KNEE_DRIVE_HOLD = DrillSpec(
    key="gen_knee_drive_hold",
    name="Knee Drive Hold",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Hands on a wall, body in a straight line, one knee driven up and "
        "held there. The clock runs only while the knee is actually up, "
        "letting it drift down stops it."
    ),
    signal=SignalSpec(
        # The driven knee against its own hip. The same measurement high knees
        # cycles through, held still instead: sprint position is a shape you
        # have to be strong enough to hold, and holding it is the drill.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_knee",
        reference="left_hip",
        smoothing=0.35,
    ),
    counter=CounterSpec(
        # Above the hip and not so high that the athlete is sitting down into
        # it. A high-knee rep passes through this band; a hold lives in it.
        down_threshold=0.06,
        up_threshold=0.48,
        min_rep_ms=400,
        max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=32.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see your whole body and the wall. "
        "Lean in until you are a straight line from your ankle to your head, "
        "then drive one knee up and keep it there."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------

GEN_POGO = DrillSpec(
    key="gen_pogo",
    name="Pogo Hops",
    sport="general",
    category=Category.SPEED,
    # The one quality nothing here trained. Not power -- a pogo is deliberately
    # a small jump -- but how fast the ground can be left again, which is what
    # a first step and a change of direction are made of.
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Fast, small bounces off the balls of your feet, knees almost "
        "straight. Not jumps for height, the point is how little time you "
        "spend on the floor. Slow down and it stops counting them."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.60),
    counter=CounterSpec(
        # A deliberately tiny band high up: the hips barely dip, which is what
        # separates this from every other jump in the catalogue.
        down_threshold=0.90,
        up_threshold=1.02,
        min_rep_ms=180,
        max_rep_ms=1_200,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.6,
        daily_rep_cap=800,
        diminishing_after_reps=300,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=5.0,
        # The verification, and the whole drill. Nothing else in the catalogue
        # can be sustained at this rate -- a tennis split step caps out at 2.0
        # a second and a squat jump at 1.8 -- so a session that holds it was
        # bouncing rather than jumping.
        min_reps_per_second=2.20,
        min_reps=40,
        min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on at about hip height. Stay tall, stay on the balls of "
        "your feet, and think about pushing the floor away rather than about "
        "how high you get."
    ),
    quality=QualitySpec(
        target_rom=0.20,
        consistency_target=0.04,
        consistency_ceiling=0.12,
        tempo_min_ms=180,
        tempo_max_ms=500,
        # Tempo carries this one. A pogo done slowly is a small squat jump.
        w_consistency=0.30,
        w_depth=0.10,
        w_tempo=0.40,
        w_endurance=0.20,
        min_reps=40,
    ),
    load=LoadSpec(load_per_rep=0.10, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

GEN_SKATER_BOUND = DrillSpec(
    key="gen_skater_bound",
    name="Skater Bounds",
    sport="general",
    category=Category.AGILITY,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Bound sideways off one leg, land on the other, and hold it still "
        "before you go back. Distance, then balance. It measures how far apart "
        "your feet get, so a little hop from side to side does not count."
    ),
    signal=SignalSpec(
        # The same ankle-against-ankle measurement a lateral bound uses, opened
        # right up. A quick bound cannot reach these thresholds, so the two are
        # told apart by how far the athlete actually went.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="right_ankle",
        smoothing=0.45,
    ),
    counter=CounterSpec(
        down_threshold=-0.30,
        up_threshold=0.30,
        min_rep_ms=700,
        max_rep_ms=6_000,
        rising_completes=True,
        counts_both_ways=True,  # each landing, left and right, is one rep
    ),
    scoring=ScoringSpec(xp_per_rep=1.7, daily_rep_cap=200, diminishing_after_reps=90),
    validation=ValidationSpec(
        max_reps_per_second=1.4, min_reps_per_second=0.08,
        min_reps=12, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone square in front of you with room either side. Land on one leg "
        "and stop dead before the next one, the pause is the half of this "
        "that protects your knees."
    ),
    quality=QualitySpec(
        target_rom=0.75,
        consistency_target=0.14,
        tempo_min_ms=700,
        tempo_max_ms=3_000,
        # Distance is the point, and the landing is why the tempo matters.
        w_consistency=0.20,
        w_depth=0.40,
        w_tempo=0.20,
        w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.5, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # Which leg took off, so an athlete who can only bound one way shows up.
    tracks_handedness=True,
)


# --------------------------------------------------------------------------

GEN_CALF_RAISE = DrillSpec(
    key="gen_calf_raise",
    name="Calf Raises",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Up onto the balls of your feet, all the way, and down under control. "
        "It watches your heel against your toes, so coming up half way does "
        "not count, which is what almost everybody does when they stop "
        "paying attention."
    ),
    signal=SignalSpec(
        # The heel against the toe of the same foot. The first measurement in
        # this catalogue that looks below the knee: eighteen general movements
        # and every sport drill went past the ankle without ever measuring it,
        # in a product whose most common landing is on one.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_heel",
        reference="left_foot_index",
        # Light. The excursion is small to begin with and a heavy filter eats
        # it, which is exactly how the squat-jump bug happened.
        smoothing=0.55,
    ),
    counter=CounterSpec(
        # Flat on the floor the heel sits a fraction above the toe landmark;
        # at the top of a real raise it is most of a hand's width higher.
        down_threshold=0.03,
        up_threshold=0.13,
        min_rep_ms=600,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.45,
        daily_rep_cap=600,
        diminishing_after_reps=200,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=2.0, min_reps_per_second=0.10,
        min_reps=15, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone low and close, side-on to one foot, ankle height, a couple of "
        "feet away. This is the smallest movement in the app and the only one "
        "where framing decides whether it can be counted at all. Fingertips on "
        "a wall for balance is fine."
    ),
    quality=QualitySpec(
        target_rom=0.13,
        consistency_target=0.02,
        consistency_ceiling=0.06,
        tempo_min_ms=600,
        tempo_max_ms=3_000,
        # Depth carries this one. Half a calf raise trains the half of the
        # range nobody was short of.
        w_consistency=0.20,
        w_depth=0.45,
        w_tempo=0.10,
        w_endurance=0.25,
        min_reps=15,
    ),
    load=LoadSpec(load_per_rep=0.15, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

GEN_HANDSTAND_HOLD = DrillSpec(
    key="gen_handstand_hold",
    name="Wall Handstand",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Feet up the wall, arms locked, and stay there. The clock only runs "
        "while you are actually upside down, so walking your feet back down "
        "the wall stops it."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # The only negative band in the catalogue, and the reason this drill
        # needed no new signal: hip height is measured against the feet, so
        # putting the feet above the hips simply makes it negative. Nothing
        # else here ever goes below zero, so an inverted hold is unmistakable
        # rather than merely different.
        down_threshold=-2.40,
        up_threshold=-0.90,
        min_rep_ms=400,
        max_rep_ms=60_000,
    ),
    # The highest rate per minute anywhere, because it is the shortest hold
    # anywhere. Thirty honest seconds is a good set.
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=55.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=10_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see your feet and your hands at "
        "once. Clear the space behind you, hands about shoulder width, and "
        "come down the way you went up rather than falling out of it."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=6.5, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
)

GEN_DEAD_HANG = DrillSpec(
    key="gen_dead_hang",
    name="Dead Hang",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Hang from a bar with your arms straight and stay there. The clock "
        "runs while you are hanging, pull yourself up and it stops, because "
        "that is a different exercise and this one is about the grip."
    ),
    signal=SignalSpec(
        # The same head-against-hands measurement a pull-up counts on, held
        # still instead of cycled. The bands do not overlap: a pull-up finishes
        # where this drill has already stopped counting.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="nose",
        reference="left_wrist",
        smoothing=0.35,
    ),
    counter=CounterSpec(
        # The top of this band is exactly where a pull-up arms. Set a shade
        # higher it overlapped the bottom of a pull-up, so the first fraction
        # of every rep of a different, harder exercise quietly banked hang
        # time as well.
        down_threshold=-0.55, up_threshold=-0.30, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=40.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=10_000,
    ),
    setup_hint=(
        "Phone side-on so it can see your head and your hands. Anything you "
        "can hang from that will hold you, a bar, a beam, a set of monkey "
        "bars. Shoulders active rather than sagging."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=5.0, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------

SOCCER = BallSpec(
    required=True,
    contact="body",
    parts=("left_ankle", "right_ankle", "left_knee", "right_knee"),
    min_gap_ms=200,
    min_speed=0.22,
    attribute_side=True,
    detector="vision",
    # White covers both the plain ball and the classic black-and-white one,
    # which is about three quarters white panel and clears the fill gate on
    # that alone. Yellow and orange are the winter balls -- hi-vis yellow for
    # dusk, orange for snow -- and between them the yellow centroid also
    # reaches the fluorescent yellow-green a modern match ball is often sold
    # in, which sits 0.044 from it against a tolerance of 0.055.
    colours=("white", "yellow", "orange"),
    diameter_cm=20.5,
)


SOC_JUGGLE = DrillSpec(
    key="soc_juggle",
    name="Juggling",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description="Keep it up. Counts every touch, and which foot took it.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=200, max_rep_ms=6_000,
    ),
    ball=BallSpec(
        required=True,
        contact="body",
        # Feet and thighs, and deliberately not the head.
        #
        # The head was in this list, which meant a child heading the ball in a
        # garden was counted and paid for it, with no age floor and no separate
        # volume anywhere. Youth football bans heading below about eleven and
        # limits it for years after, on concussion grounds -- and this app's
        # whole argument for the throwing axis is that repetitive volume nobody
        # counts is the thing that hurts children.
        #
        # A header now simply does not register. The touch is not punished and
        # nothing is said about it; it just earns nothing, which is the most
        # this drill should have to say about heading.
        parts=("left_ankle", "right_ankle", "left_knee", "right_knee"),
        min_gap_ms=200,
        min_speed=0.22,
        attribute_side=True,
        detector="vision",
        # Kept in step with SOCCER above, where the reasoning lives. A test
        # asserts every drill in a sport names the same colours, because an
        # athlete whose yellow winter ball counts in one drill and not the
        # next reads that as the app being broken.
        colours=("white", "yellow", "orange"),
        diameter_cm=20.5,
    ),
    scoring=ScoringSpec(xp_per_rep=0.9, daily_rep_cap=600, diminishing_after_reps=200),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=6),
    setup_hint="Prop the phone up anywhere it can see you and the ball. Any angle.",
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.6, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SOC_JUGGLE_WEAK = DrillSpec(
    key="soc_juggle_weak",
    name="Weak-Foot Juggling",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Weak foot only, for as long as you can keep it up. The app reads "
        "which foot took every touch, so this is one of the few things here it "
        "can genuinely confirm, and weak-side touches are paid at a premium "
        "wherever you do them."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=220, max_rep_ms=6_000,
    ),
    # The same rule the weak-hand pound uses, reading a foot instead of a hand.
    ball=replace(SOCCER, alternation="same_hand", min_gap_ms=220),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=400, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=8),
    setup_hint=(
        "Weak foot only, if the other one touches it, start the count again. "
        "Phone low enough to see your feet and the ball."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.6, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SOC_JUGGLE_ALT = DrillSpec(
    key="soc_juggle_alt",
    name="Alternating Juggling",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Left, right, left, right, without letting it drop. The app checks the "
        "ball really is changing feet, if it settles onto your strong side it "
        "counts as ordinary juggling, and says so."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=240, max_rep_ms=6_000,
    ),
    ball=replace(SOCCER, alternation="alternating", min_gap_ms=240),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=400, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=2.8, min_reps=12),
    setup_hint=(
        "Every other touch on the other foot. Small touches, knee height, and "
        "stay on the balls of your feet."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.6, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SOC_THIGH = DrillSpec(
    key="soc_thigh",
    name="Thigh Juggling",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Off the thigh, not the foot. Only thigh touches register, a ball "
        "played off your laces is too far from your knee for this drill to see "
        "it, so it counts nothing."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=350, max_rep_ms=6_000,
    ),
    # Contact location is the whole discrimination, the same principle the
    # volleyball hands gate uses: a foot touch is nowhere near the knee, so it
    # simply is not a contact as far as this drill is concerned.
    ball=replace(
        SOCCER, parts=("left_knee", "right_knee"), min_gap_ms=350, min_speed=0.18,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=300, diminishing_after_reps=120),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=8),
    setup_hint=(
        "Thigh flat and level, knee up to about waist height. Phone side-on so "
        "it can see your thigh meet the ball."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.35, load_per_minute=1.5, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SOC_WALL_PASS = DrillSpec(
    key="soc_wall_pass",
    name="Wall Passing",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Pass firmly into a wall and control the return, over and over. This "
        "one has a strike-speed floor rather than a ceiling, a soft touch "
        "does not clear it, which is how the app knows it was a pass and not a "
        "juggle."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=500, max_rep_ms=8_000,
    ),
    # The speed floor is the verification. Nothing else separates a pass from a
    # juggling touch -- both are the ball coming off a foot -- and a struck pass
    # leaves the boot far faster than a touch that is only keeping it up.
    ball=replace(
        SOCCER, parts=("left_ankle", "right_ankle"),
        min_gap_ms=500, min_speed=0.60,
    ),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(max_reps_per_second=1.6, min_reps=10, min_duration_ms=20_000),
    setup_hint=(
        "Find a wall nobody parks a car behind. Two or three metres back, phone "
        "side-on. Strike it properly, a pass you would actually make in a game."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.5, load_per_minute=1.4, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
    sound=SOCCER_WALL_SOUND,
)

SOC_TOE_TAPS = DrillSpec(
    key="soc_toe_taps",
    name="Toe Taps",
    sport="soccer",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Ball still on the ground, tapping the top of it foot to foot as fast "
        "as you can hold it together. There is a speed floor here: a slow tap "
        "is standing on a ball, and it does not count."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=110, max_rep_ms=2_000,
    ),
    ball=replace(
        SOCCER, parts=("left_ankle", "right_ankle"),
        alternation="alternating", min_gap_ms=110, min_speed=0.10,
    ),
    scoring=ScoringSpec(xp_per_rep=0.4, daily_rep_cap=900, diminishing_after_reps=350),
    validation=ValidationSpec(
        max_reps_per_second=7.0,
        # The floor is what separates this from standing over a ball. Nobody
        # taps this fast by accident.
        min_reps_per_second=2.0,
        min_reps=30, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Ball still, phone low and in front. Stay on your toes and keep your "
        "chest up, if you are looking down at it, slow down."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.08, load_per_minute=2.2, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SOC_SHUFFLE = DrillSpec(
    key="soc_shuffle",
    name="Defending Shuffle",
    sport="soccer",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Side-on defending stance, shuffling across without crossing your feet. "
        "One rep is one push. It measures how far apart your feet get, and it "
        "can see when they cross, which is the moment a winger goes past you."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # Deliberately identical to the basketball slide. It is the same
        # movement measured the same way, and the app cannot tell a defender
        # jockeying a winger from a guard sliding -- so it must not pay
        # differently for the sport's name.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Stay "
        "side-on, do not cross your feet, and do not dive in."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.1, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)


# --------------------------------------------------------------------------
# Basketball
#
# The ball is the detector's easiest subject in the whole catalogue -- 23cm and
# orange against a driveway -- which is why this sport can afford `count` mode
# where lacrosse could not. The bounce is the rep.
#
# Every variant below differs from a plain dribble in something the app can
# actually check: the hands alternate, or they do not, or the tempo has a floor
# a slow dribble cannot clear. That is the lesson from the wall-ball family
# applied before the mistake rather than after it -- the one pattern here that
# is genuinely indistinguishable is marked `pattern_verified=False` and paid the
# plain rate.
# --------------------------------------------------------------------------

BASKETBALL = BallSpec(
    required=True,
    # The floor, not the hand: the bounce is the crisp, unambiguous event, and
    # the hand is read from whichever wrist is nearest at the time.
    contact="ground",
    parts=("left_wrist", "right_wrist"),
    min_gap_ms=150,
    min_speed=0.30,
    attribute_side=True,
    detector="vision",
    colours=("basketball",),
    diameter_cm=23.0,
)


BKB_DRIBBLE = DrillSpec(
    key="bkb_dribble",
    name="Dribbling",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description="Counts every bounce, and which hand is on it.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=140, max_rep_ms=4_000,
    ),
    ball=BASKETBALL,
    scoring=ScoringSpec(xp_per_rep=0.4, daily_rep_cap=900, diminishing_after_reps=300),
    validation=ValidationSpec(max_reps_per_second=5.0, min_reps=10),
    setup_hint="Prop the phone up so it can see your hands and the floor. Any angle.",
    quality=None,
    load=LoadSpec(load_per_rep=0.15, load_per_minute=1.4, tissue=Tissue.WHOLE_BODY),
    tracks_handedness=True,
    sound=DRIBBLE_SOUND,
)


BKB_CROSSOVER = DrillSpec(
    key="bkb_crossover",
    name="Crossover",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Push the ball hard from one hand to the other, low and in front of "
        "you, over and over. The app checks the ball actually keeps changing "
        "hands, if it stays on your strong hand it counts as dribbling, and "
        "says so."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=170, max_rep_ms=4_000,
    ),
    # The one thing hand attribution can genuinely establish, so this is the
    # one variant that has earned the right to pay more than a plain dribble.
    ball=replace(BASKETBALL, alternation="alternating", min_gap_ms=170),
    scoring=ScoringSpec(xp_per_rep=0.7, daily_rep_cap=600, diminishing_after_reps=250),
    validation=ValidationSpec(max_reps_per_second=4.0, min_reps=12),
    setup_hint=(
        "Phone where it can see the floor in front of your feet. Stay low and "
        "keep the ball below your knees, a high crossover is a stolen ball."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.2, load_per_minute=1.6, tissue=Tissue.WHOLE_BODY),
    tracks_handedness=True,
    sound=replace(DRIBBLE_SOUND, min_cycle_ms=170),
)

BKB_BETWEEN_LEGS = DrillSpec(
    key="bkb_between_legs",
    name="Between the Legs",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Same change of hands, through your legs instead of in front. The app "
        "counts the bounces and sees the hands swap, but it cannot see whether "
        "the ball went through your legs, so this earns the same as a "
        "crossover."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=200, max_rep_ms=4_000,
    ),
    ball=replace(BASKETBALL, alternation="alternating", min_gap_ms=200),
    # Deliberately identical to the crossover. The hands do a checkable thing;
    # the legs do not, and the wall-ball family is what happens when a
    # catalogue pays for the half it cannot see.
    pattern_verified=False,
    scoring=ScoringSpec(xp_per_rep=0.7, daily_rep_cap=500, diminishing_after_reps=200),
    validation=ValidationSpec(max_reps_per_second=3.5, min_reps=12),
    setup_hint=(
        "Phone low and square to you. Step into it, the ball goes through as "
        "your foot comes forward, not while you are standing still."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.25, load_per_minute=1.7, tissue=Tissue.WHOLE_BODY),
    tracks_handedness=True,
    sound=replace(DRIBBLE_SOUND, min_cycle_ms=200),
)

BKB_POUND_WEAK = DrillSpec(
    key="bkb_pound_weak",
    name="Weak-Hand Pound",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Hard, low dribbles on your weak hand only, for as long as you can "
        "stand it. The app reads which hand is on the ball, so this is one of "
        "the few things here it can genuinely confirm, and weak-hand reps "
        "are paid at a premium wherever you do them."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=130, max_rep_ms=3_000,
    ),
    ball=replace(BASKETBALL, alternation="same_hand", min_gap_ms=130),
    scoring=ScoringSpec(xp_per_rep=0.7, daily_rep_cap=500, diminishing_after_reps=200),
    validation=ValidationSpec(
        max_reps_per_second=5.5,
        # A pound dribble is hard and fast by definition. This floor is what
        # separates it from standing there patting the ball.
        min_reps_per_second=0.8,
        min_reps=15,
    ),
    setup_hint=(
        "Weak hand only. Knees bent, ball below your knee, and pound it, if "
        "it is coming back above your waist you are patting it, not pounding."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.2, load_per_minute=1.8, tissue=Tissue.WHOLE_BODY),
    tracks_handedness=True,
    sound=replace(DRIBBLE_SOUND, min_cycle_ms=130),
)

BKB_POUND_LOW = DrillSpec(
    key="bkb_pound_low",
    name="Low Pound",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Both hands, ball below the knee, as hard and as fast as you can keep "
        "it. This one has a speed floor rather than a ceiling: a slow dribble "
        "does not clear it, which is how the app knows it was a pound."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=120, max_rep_ms=2_500,
    ),
    ball=replace(BASKETBALL, min_gap_ms=120),
    scoring=ScoringSpec(xp_per_rep=0.6, daily_rep_cap=700, diminishing_after_reps=300),
    validation=ValidationSpec(
        max_reps_per_second=6.0,
        # The floor is the whole verification. Nothing else here distinguishes
        # a low pound from an ordinary dribble, and a rate this high is not
        # something a standing dribble reaches.
        min_reps_per_second=1.2,
        min_reps=20,
    ),
    setup_hint=(
        "Phone low so it can see the ball at knee height. Wide base, chest up, "
        "and drive it into the floor."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.2, load_per_minute=2.0, tissue=Tissue.WHOLE_BODY),
    tracks_handedness=True,
    sound=DRIBBLE_SOUND,
)

BKB_WALL_PASS = DrillSpec(
    key="bkb_wall_pass",
    name="Wall Passes",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Two-hand chest pass into a wall and catch it clean. The only drill "
        "here the app can tell apart from dribbling without ambiguity: the "
        "ball comes off your hands rather than off the floor."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=350, max_rep_ms=5_000,
    ),
    # Contact off the body rather than the ground, which is a different event
    # entirely and needs no inference to separate.
    ball=replace(
        BASKETBALL, contact="body", min_gap_ms=350, min_speed=0.45,
        attribute_side=False,
    ),
    scoring=ScoringSpec(xp_per_rep=0.9, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(max_reps_per_second=2.5, min_reps=10),
    setup_hint=(
        "Stand about two metres off a solid wall, phone side-on. Step into "
        "each pass. Do not use a garage door somebody parks a car behind."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=0.4, load_per_minute=1.2,
        # Chest passes are a push, not an overhead throw, so this does not
        # touch the throwing axis a shoulder advisory reads.
        throws_per_rep=0.0, tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
    sound=BASKETBALL_WALL_SOUND,
)



BKB_FORM_SHOT = DrillSpec(
    key="bkb_form_shot",
    name="Form Shooting",
    sport="basketball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "One hand, close to a wall or straight up to yourself. Dip, rise, "
        "release, hold the follow-through. It counts your shots and watches "
        "one thing: whether your elbow stayed under the ball. It has no idea "
        "whether anything went in, there is no hoop in this drill and the "
        "app cannot see one."
    ),
    signal=SignalSpec(
        # Picks the shooting arm per frame rather than naming a side, because a
        # left-handed shooter with both arms visible would otherwise be measured
        # on the arm that is not shooting -- and handedness cannot live in a
        # spec that every athlete shares.
        kind=SignalKind.SHOOTING_ARM,
        smoothing=0.30,
    ),
    counter=CounterSpec(
        # Elbow flexed into the dip, then extended through release. A shooting
        # pocket sits near 60 degrees; a released arm is nearly straight.
        down_threshold=95.0,
        up_threshold=155.0,
        min_rep_ms=600,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    # Confirm, never count. The pose finds the shot; the ball's job is only to
    # establish there was one, and a missed detection is a note rather than a
    # refusal -- the same rule every lacrosse drill follows.
    ball=replace(
        BASKETBALL, mode="confirm", required=False, contact="body",
        min_gap_ms=600, min_speed=0.35, attribute_side=False,
        min_track_quality=0.30,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=250, diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=1.5, min_reps_per_second=0.05,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone square in front of you at chest height, close enough to see "
        "your shooting elbow clearly. Turned sideways it cannot tell an elbow "
        "under the ball from one flared out. One hand only, the guide hand "
        "comes off."
    ),
    quality=QualitySpec(
        # Dip to release, in degrees of elbow extension.
        target_rom=85.0,
        # The tightest consistency target in the catalogue, and deliberately so:
        # form shooting is not about range or effort, it is about doing the
        # identical thing every time.
        consistency_target=0.10,
        consistency_ceiling=0.35,
        tempo_min_ms=600,
        tempo_max_ms=2_500,
        w_consistency=0.45,
        w_depth=0.25,
        w_tempo=0.15,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=0.5,
        # A shot is an overhead push, not a throw. It does not belong on the
        # axis a pitch count reads, and putting it there would make an evening
        # of form shooting look like an evening of throwing.
        throws_per_rep=0.0,
        tissue=Tissue.UPPER_BODY,
    ),
    # Records which hand shot, which is how a left-handed shooter shows up as
    # left rather than as an anomaly.
    tracks_handedness=True,
)

BKB_SLIDE = DrillSpec(
    key="bkb_slide",
    name="Defensive Slides",
    sport="basketball",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Push off the back foot, step out with the front, then slide the back "
        "foot in. One rep is one push. The app measures how far apart your "
        "feet are, so a step that never really goes anywhere does not count, "
        "and it can see when your feet cross, which is the one thing that "
        "makes a slide stop working."
    ),
    signal=SignalSpec(
        # The first horizontal signal in the catalogue, and the reason this
        # drill can exist at all. Everything else measures a height or an
        # angle, which is why the most common footwork in the sport had no
        # drill anywhere.
        kind=SignalKind.STANCE_WIDTH,
        # Light: the push is quick, and a heavy filter would flatten the step
        # out of it.
        smoothing=0.45,
    ),
    counter=CounterSpec(
        # A defensive stance is already wider than the shoulders -- around 1.3
        # torso lengths at the feet -- and a real slide step takes it past 1.8
        # before the trail foot catches up.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Get "
        "in your stance and slide, push off the back foot, do not hop, and "
        "never let your feet cross."
    ),
    quality=QualitySpec(
        # Ready stance to full extension and back, in torso lengths at the feet.
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=1.1,
        # Nothing overhead, so this must not touch throwing volume.
        throws_per_rep=0.0,
        tissue=Tissue.LOWER_BODY,
    ),
    # Which foot led the step, so a squad that can only slide one way shows up.
    tracks_handedness=True,
)

BKB_STANCE = DrillSpec(
    key="bkb_stance",
    name="Defensive Stance",
    sport="basketball",
    category=Category.CONDITIONING,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Sit in a real defensive stance and stay there. The clock only runs "
        "while your hips are actually down, stand up and it stops, which is "
        "the entire point of the drill."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    # A hold drill scores time inside a band rather than counting a cycle.
    # Above 0.78 the athlete has stood up; below 0.52 they have sat down on
    # their heels, which is a different exercise and not this one.
    counter=CounterSpec(
        down_threshold=0.52, up_threshold=0.78, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=26.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height so it can see how low you really "
        "are. Feet wide, chest up, hands out. No leaning on anything."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.4, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------
# Volleyball
#
# Unusually good for this catalogue, because the three basic skills contact the
# ball in three different places: a set above the head, a forearm pass below the
# shoulders, a hit off one hand overhead. Two of those are separated by the
# hands gate and the third by hand attribution, so every drill that pays more
# than the baseline has earned it on something checkable rather than on a name.
# --------------------------------------------------------------------------

VOLLEYBALL = BallSpec(
    required=True,
    contact="body",
    parts=("left_wrist", "right_wrist", "nose"),
    min_gap_ms=350,
    min_speed=0.28,
    attribute_side=False,
    detector="vision",
    # The competition ball is panelled blue, yellow and white in roughly equal
    # thirds, and no single colour covers enough of it to clear the fill gate.
    # The "volleyball" preset is a union of white and yellow rather than a new
    # centroid -- see ballvision.js for why the blue panels are left out.
    #
    # Plain white first, because that is still what most youth balls are and
    # it is the more selective of the two.
    colours=("white", "volleyball"),
    diameter_cm=21.0,
)


VB_SET = DrillSpec(
    key="vb_set",
    name="Setting",
    sport="volleyball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description="Set it straight up, over and over. Counts every clean contact.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=350, max_rep_ms=6_000,
    ),
    # Above the shoulders, which is what makes this a set and not a pass.
    ball=replace(VOLLEYBALL, hands="above_shoulders"),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=500, diminishing_after_reps=180),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=6),
    setup_hint="Prop the phone up so it can see you and the top of the ball's flight.",
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.4, tissue=Tissue.UPPER_BODY),
)

VB_PASS = DrillSpec(
    key="vb_pass",
    name="Forearm Passing",
    sport="volleyball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Bump the ball straight up off your platform, over and over. The app "
        "checks your hands are below your shoulders, a pass played up at "
        "head height is a set, and it counts as one."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=400, max_rep_ms=6_000,
    ),
    # The other side of the gate from the set. Between them they cover the two
    # skills that are otherwise the same event to the detector.
    ball=replace(
        VOLLEYBALL, hands="below_shoulders",
        parts=("left_elbow", "right_elbow", "left_wrist", "right_wrist"),
        min_gap_ms=400,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=500, diminishing_after_reps=180),
    validation=ValidationSpec(max_reps_per_second=2.5, min_reps=10),
    setup_hint=(
        "Phone square in front of you so it can see your arms and the ball. "
        "Platform flat, thumbs together, and move your feet rather than "
        "swinging your arms."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.5, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
)

VB_SERVE = DrillSpec(
    key="vb_serve",
    name="Serving",
    sport="volleyball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Toss and serve into a wall, one hand, over and over. The app reads "
        "which hand struck it, so a serve is genuinely tellable from a set, "
        "and it has no idea whether the ball would have gone in."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=1_200, max_rep_ms=12_000,
    ),
    # One hand, above the shoulders, and the same hand every time. All three
    # are checkable, which is why this one earns more than a set.
    ball=replace(
        VOLLEYBALL, hands="above_shoulders", attribute_side=True,
        alternation="same_hand", min_gap_ms=1_200, min_speed=0.45,
    ),
    scoring=ScoringSpec(xp_per_rep=1.6, daily_rep_cap=200, diminishing_after_reps=90),
    validation=ValidationSpec(max_reps_per_second=0.8, min_reps=8, min_duration_ms=30_000),
    setup_hint=(
        "Find a wall nobody parks a car behind and stand well back. Phone "
        "side-on so it sees your toss and your hitting arm. Same toss every "
        "time, that is the whole serve."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=1.0, load_per_minute=0.6,
        # A serve is the one volleyball action that genuinely belongs on the
        # throwing axis. It is the same overhead mechanism a pitch count exists
        # to watch, and a serving shoulder gets hurt the same way.
        throws_per_rep=1.0, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

VB_ARM_SWING = DrillSpec(
    key="vb_arm_swing",
    name="Arm Swing",
    sport="volleyball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The hitting swing on its own, no ball needed. Draw the elbow back and "
        "high, then swing through and finish. It watches your hitting arm and "
        "counts full swings, a lazy half swing does not register."
    ),
    signal=SignalSpec(
        # The same signal the basketball shot uses, and for the same reason: it
        # picks the swinging arm out of the frame rather than naming a side, so
        # a left-handed hitter is measured on the arm that is actually working.
        kind=SignalKind.SHOOTING_ARM,
        smoothing=0.28,
    ),
    counter=CounterSpec(
        # Elbow drawn back and flexed, then extended through contact.
        down_threshold=90.0,
        up_threshold=158.0,
        min_rep_ms=500,
        max_rep_ms=5_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=300, diminishing_after_reps=140),
    # Deliberately the same rate as the basketball form shot. Both are one
    # armed overhead extensions and the elbow angle cannot tell them apart --
    # the signal generalises across the two sports, and so does the ambiguity.
    # Paying one more than the other would be paying for the sport's name.
    validation=ValidationSpec(
        max_reps_per_second=1.8, min_reps_per_second=0.05,
        min_reps=12, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see your whole arm. "
        "Turned sideways it cannot tell a high elbow from a dropped one. No "
        "ball, this is the swing on its own."
    ),
    quality=QualitySpec(
        target_rom=80.0,
        # A hitter's swing has to be the same every time before it can be fast,
        # so consistency carries the most weight here.
        consistency_target=0.12,
        consistency_ceiling=0.38,
        tempo_min_ms=500,
        tempo_max_ms=2_200,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=0.6,
        # Overhead and repeated, so it belongs on the throwing axis even
        # without a ball. A hundred swings is a hundred swings to a shoulder.
        throws_per_rep=1.0, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

VB_APPROACH = DrillSpec(
    key="vb_approach",
    name="Approach Jump",
    sport="volleyball",
    category=Category.SPEED,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "The full approach and jump, landing balanced. Counts each jump from "
        "how far your hips travel, so a hop off two feet does not read as an "
        "approach."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # Deeper and higher than a squat jump: the approach loads further down
        # and the jump goes further up, and the band has to sit outside the
        # general jump drills or the two would count each other.
        down_threshold=0.38,
        up_threshold=1.12,
        min_rep_ms=900,
        max_rep_ms=8_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=2.2, daily_rep_cap=120, diminishing_after_reps=60),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps_per_second=0.03,
        min_reps=8, min_duration_ms=30_000,
    ),
    setup_hint=(
        "You need a few metres of run-up and a clear landing. Phone side-on "
        "at hip height. Land on two feet, bend your knees, and stop, the "
        "landing is the part that keeps you playing."
    ),
    quality=QualitySpec(
        target_rom=0.72,
        consistency_target=0.16,
        tempo_min_ms=900,
        tempo_max_ms=4_000,
        w_consistency=0.25,
        w_depth=0.35,
        w_tempo=0.10,
        w_endurance=0.30,
        min_reps=8,
    ),
    load=LoadSpec(
        # The heaviest landing in the catalogue, above a tuck jump, because a
        # maximal jump off a run-up comes down from higher than a standing one.
        # Jumper's knee is the injury this sport hands teenagers, and a hundred
        # approach jumps in a driveway is a real week's landing volume.
        load_per_rep=2.6,
        throws_per_rep=0.0, tissue=Tissue.LOWER_BODY,
    ),
    tracks_handedness=False,
)

VB_BLOCK_JUMP = DrillSpec(
    key="vb_block_jump",
    name="Block Jump",
    sport="volleyball",
    category=Category.SPEED,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "From a blocking stance: hands up, jump straight, press over, land "
        "where you took off. No approach and no swing, this one is about "
        "getting up quickly from standing and coming down under control."
    ),
    signal=SignalSpec(
        # Wrists against the shoulder line rather than hip height, because a
        # block is judged on the hands getting up rather than the feet leaving
        # the floor -- and that also keeps it clear of every jump drill in the
        # catalogue, which all read the hips.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_wrist",
        reference="right_shoulder",
        smoothing=0.30,
    ),
    counter=CounterSpec(
        down_threshold=0.20,
        up_threshold=0.62,
        min_rep_ms=700,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.5, daily_rep_cap=180, diminishing_after_reps=90),
    validation=ValidationSpec(
        max_reps_per_second=1.5, min_reps_per_second=0.04,
        min_reps=10, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone square in front of you so it can see both hands. Start with "
        "your hands already up at your shoulders, a block that starts from "
        "your waist is a block that arrives late."
    ),
    quality=QualitySpec(
        target_rom=0.46,
        consistency_target=0.15,
        tempo_min_ms=700,
        tempo_max_ms=3_000,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=10,
    ),
    load=LoadSpec(load_per_rep=1.6, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

VB_SET_WALL = DrillSpec(
    key="vb_set_wall",
    name="Wall Setting",
    sport="volleyball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Set against a wall from close range, quick and repeated. Faster than "
        "setting to yourself, which is the point. The app counts the contacts "
        "and cannot tell a wall from the ceiling, so this earns the same as "
        "any other set."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=280, max_rep_ms=4_000,
    ),
    ball=replace(VOLLEYBALL, hands="above_shoulders", min_gap_ms=280),
    # Hands above the shoulders and a ball off them: identical to a set in
    # everything the camera can reach. Only the wall differs, and there is no
    # wall in the skeleton.
    pattern_verified=False,
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=400, diminishing_after_reps=160),
    validation=ValidationSpec(
        max_reps_per_second=3.5,
        # The one thing that does separate it: wall setting is quick, and a
        # slow rally against a wall is just setting to yourself.
        min_reps_per_second=0.6,
        min_reps=15,
    ),
    setup_hint=(
        "Stand a metre off a wall with the phone side-on. Hands above your "
        "forehead the whole time, if they drop, you are passing."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=1.8, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
    sound=VOLLEYBALL_WALL_SOUND,
)


# --------------------------------------------------------------------------
# Baseball and softball
#
# The sport where the load model matters most and where it had the least to say.
# Youth throwing volume is the single most-studied injury risk in this catalogue
# and the model only had a week-on-week spike check -- blind to the athlete who
# throws a lot every week and always has, which is the pattern that actually
# hurts arms. `load.throw_ceiling` is the answer, and every throwing drill below
# feeds it.
#
# The two sports share almost everything and diverge at exactly one place: a
# softball pitcher throws underhand in a full arm circle, which is a different
# motion with a different injury profile, and gets its own drill.
# --------------------------------------------------------------------------

#: Sports whose plans legitimately draw on another sport's drills.
#:
#: A softball player throws, fields and hits with the same motions a baseball
#: player does, so five of the six diamond drills are keyed `bb_` and shared
#: rather than duplicated under a second prefix. Only the windmill is softball's
#: alone, because it is the one motion the two sports genuinely do not share.
#:
#: Declared rather than inferred from key prefixes, so a guard asking "does this
#: position prescribe any of its own sport's work" gets a true answer instead of
#: one that depends on how a drill happens to be named.
SHARES_DRILLS_WITH: dict[str, str] = {"softball": "baseball"}


def drill_sports(sport: str) -> frozenset[str]:
    """Every sport whose drills count as this sport's own work."""
    shared = SHARES_DRILLS_WITH.get(sport)
    return frozenset({sport} if shared is None else {sport, shared})


BASEBALL_BALL = BallSpec(
    required=True,
    contact="body",
    parts=("left_wrist", "right_wrist"),
    min_gap_ms=500,
    min_speed=0.35,
    attribute_side=True,
    detector="vision",
    # Baseball is the one sport here where the ball really is almost always
    # one colour, so this list is short on purpose rather than padded out to
    # match the others. Optic is for the safety and machine-pitch balls, which
    # are the same yellow as a softball.
    colours=("white", "optic"),
    # A baseball. Softball's is larger, but every drill sharing this spec is
    # one both sports do with a baseball-sized ball -- the windmill, which is
    # the genuinely softball-specific motion, is counted from the arm and needs
    # no ball at all.
    diameter_cm=7.4,
)


BB_WALL_THROW = DrillSpec(
    key="bb_wall_throw",
    name="Wall Throws",
    sport="baseball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description="Throw and field off a wall. Counts every catch.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=500, max_rep_ms=8_000,
    ),
    ball=BASEBALL_BALL,
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=400, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=1.6, min_reps=6),
    setup_hint="Prop the phone up so it can see you and the wall. Any angle.",
    quality=None,
    load=LoadSpec(
        load_per_rep=1.0,
        # Throwing volume is the number this whole load model was built to
        # watch, and it is the reason a young arm gets hurt.
        throws_per_rep=1.0,
        tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
    sound=DIAMOND_WALL_SOUND,
)

BB_LONG_TOSS = DrillSpec(
    key="bb_long_toss",
    name="Long Toss",
    sport="baseball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Back up and throw it properly, with a crow hop and a full arm. Fewer "
        "throws, harder ones. Every rep counts as a throw against the day's "
        "arm total, which is the number worth watching in this sport."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=2_500, max_rep_ms=20_000,
    ),
    # A long toss leaves the hand far faster than a catch-play throw, and the
    # gap between them is much longer. Both are checkable, which is what lets
    # this pay more than a wall throw.
    ball=replace(BASEBALL_BALL, min_gap_ms=2_500, min_speed=0.70),
    scoring=ScoringSpec(xp_per_rep=2.0, daily_rep_cap=80, diminishing_after_reps=40),
    validation=ValidationSpec(
        max_reps_per_second=0.4, min_reps=8, min_duration_ms=60_000,
    ),
    setup_hint=(
        "Somewhere with room and a partner or a net. Phone side-on. Crow hop "
        "into every one, if you are throwing flat-footed, come in closer."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=1.6,
        # Each of these is a harder throw than a wall throw, and the arm knows
        # it. Counting them one-for-one would understate the day.
        throws_per_rep=1.5, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

BB_QUICK_HANDS = DrillSpec(
    key="bb_quick_hands",
    name="Quick Hands",
    sport="baseball",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Short, quick transfers into the wall from close range, glove to "
        "hand to release. There is a speed floor here: a long toss cannot be "
        "done this fast, which is how the app knows these were transfers."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=700, max_rep_ms=5_000,
    ),
    ball=replace(BASEBALL_BALL, min_gap_ms=700, min_speed=0.40),
    scoring=ScoringSpec(xp_per_rep=0.9, daily_rep_cap=250, diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=1.6,
        # The verification. A proper throw cannot be repeated at this rate.
        min_reps_per_second=0.45,
        min_reps=20, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Close to the wall, phone side-on. Short arm action, this is about "
        "the transfer, not the throw. Feet moving the whole time."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=0.5,
        # Short and submaximal, but still overhead and still repeated, so it
        # belongs on the arm's ledger at a reduced rate rather than at none.
        throws_per_rep=0.4, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
    sound=replace(DIAMOND_WALL_SOUND, min_cycle_ms=550),
)

BB_TEE_SWING = DrillSpec(
    key="bb_tee_swing",
    name="Tee Swings",
    sport="baseball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Off a tee, same swing every time. It reads your hands travelling out "
        "from your body and back, so a full swing counts and a half-hearted "
        "one does not. It has no idea where the ball went."
    ),
    signal=SignalSpec(
        # The same signal the goalie save uses, which is not as odd as it
        # sounds: it measures how far the hands, TOGETHER, are from the chest.
        # A bat is held in two hands, so a swing is exactly that -- loaded back
        # near the shoulder, extended through the zone, and round.
        kind=SignalKind.SAVE_REACH,
        smoothing=0.35,
    ),
    counter=CounterSpec(
        # A batter's load is hands back at the rear shoulder, which is further
        # from the chest than a goalie's ready position -- not closer, which is
        # what 0.55 assumed. The subsumption guard caught it: at 0.55 this band
        # swallowed the goalie save's whole range, so a bat swing fired that
        # drill's thresholds and the app could not tell the two apart on reach
        # alone. Corrected upward to what a load actually is, which also puts
        # the two bands genuinely clear of one another.
        down_threshold=0.72,
        up_threshold=1.25,
        min_rep_ms=1_500,
        max_rep_ms=15_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=200, diminishing_after_reps=100),
    validation=ValidationSpec(
        max_reps_per_second=0.7, min_reps_per_second=0.02,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see your hands "
        "through the whole swing. Same tee height every rep, moving it "
        "around teaches you nothing."
    ),
    quality=QualitySpec(
        target_rom=0.65,
        # A swing has to be repeatable before it is worth making it violent.
        consistency_target=0.12,
        consistency_ceiling=0.38,
        tempo_min_ms=1_500,
        tempo_max_ms=6_000,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.10,
        w_endurance=0.20,
        min_reps=10,
    ),
    load=LoadSpec(
        load_per_rep=0.8,
        # A swing is rotation, not an overhead throw. Putting it on the arm's
        # ledger would make an afternoon of hitting read as an afternoon of
        # throwing and hide the number that matters.
        throws_per_rep=0.0, tissue=Tissue.CORE,
    ),
    tracks_handedness=False,
)

BB_FIELDING = DrillSpec(
    key="bb_fielding",
    name="Fielding Reps",
    sport="baseball",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Down into fielding position and back up, over and over, the "
        "footwork with no ball needed. It counts how far your hips travel, so "
        "bending at the waist does not register as getting down."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # Lower than a squat jump's band and nowhere near a burpee's floor: a
        # fielding position is deep but the athlete never leaves the ground,
        # so the top of the cycle is standing rather than airborne.
        down_threshold=0.42,
        up_threshold=0.88,
        min_rep_ms=900,
        max_rep_ms=8_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=250, diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=1.2, min_reps_per_second=0.05,
        min_reps=12, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone side-on at hip height. Get your hips down and your hands out in "
        "front, if your back is rounding, you are bending instead of "
        "getting down."
    ),
    quality=QualitySpec(
        # Measured at this drill's own tempo. It read 0.44 when the calibration
        # harness drove every drill at one rep a second regardless of its
        # refractory window -- which for a fielding rep is faster than the
        # movement is, and the smoothing filter clipped the excursion. Driven
        # inside its own band the same textbook rep measures 0.55, and the low
        # figure had been quietly marking honest reps as deeper than full.
        target_rom=0.55,
        consistency_target=0.16,
        tempo_min_ms=900,
        tempo_max_ms=3_500,
        w_consistency=0.25,
        w_depth=0.40,
        w_tempo=0.10,
        w_endurance=0.25,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.9, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

SB_WINDMILL = DrillSpec(
    key="sb_windmill",
    name="Windmill Pitching",
    sport="softball",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The full underhand circle, with or without a ball. It follows your "
        "pitching hand all the way round, so a half circle does not count. "
        "Every rep goes on the day's arm total, this is the highest-volume "
        "motion in the sport and the one nobody counts."
    ),
    signal=SignalSpec(
        # The pitching hand relative to the shoulder line. A windmill takes it
        # from below the hip, up over the head and back down, which is by far
        # the largest vertical excursion of any drill here -- and what makes it
        # unmistakable rather than merely different.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_wrist",
        reference="right_shoulder",
        smoothing=0.25,
    ),
    counter=CounterSpec(
        # From well below the shoulder at release to well above it at the top.
        down_threshold=-0.75,
        up_threshold=0.55,
        min_rep_ms=900,
        max_rep_ms=8_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.8, daily_rep_cap=120, diminishing_after_reps=60),
    validation=ValidationSpec(
        max_reps_per_second=1.2, min_reps_per_second=0.04,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on so it can see the whole circle, square to you it "
        "cannot tell a full circle from a half one. Same stride every pitch."
    ),
    quality=QualitySpec(
        # Hand at the hip on release to fully overhead at the top: about a
        # torso below the shoulder to nearly a torso above it. 1.30 was a
        # guess that undershot the real arc, and the sweep caught it.
        target_rom=1.60,
        consistency_target=0.10,
        consistency_ceiling=0.34,
        tempo_min_ms=900,
        tempo_max_ms=3_500,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.15,
        min_reps=10,
    ),
    load=LoadSpec(
        load_per_rep=1.4,
        # Underhand rather than overhead, and the shoulder loads differently --
        # but it is still a repeated maximal throw from a growing arm, and the
        # one thing a windmill pitcher does more than anything else. It goes on
        # the same ledger, because the ledger exists to count exactly this.
        throws_per_rep=1.0, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

BB_CATCHER_STANCE = DrillSpec(
    key="bb_catcher_stance",
    name="Catcher's Stance",
    sport="baseball",
    category=Category.CONDITIONING,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Down in the crouch and stay there. The clock only runs while your "
        "hips are actually low, stand up and it stops, which is the whole "
        "point of a drill for a position that spends two hours down."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        down_threshold=0.30, up_threshold=0.62, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=28.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height so it can see how low you really "
        "are. Heels down if you can, chest up, and do not lean on anything."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.2, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

SB_SLAP_FOOTWORK = DrillSpec(
    key="sb_slap_footwork",
    name="Slap Footwork",
    sport="softball",
    category=Category.SKILL,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "The slapper's crossover: from your stance, the back foot steps across "
        "in front of the front foot towards the pitcher, then you reset. It "
        "counts the moment your feet cross, which is the step the whole slap "
        "is built on. It cannot see the bat or where the ball would have gone."
    ),
    # The only signal here that goes negative when the feet cross. A slapper's
    # crossover is exactly that, which is why it is countable at all: a normal
    # stride never crosses, so it never reaches this drill's firing end.
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.4),
    counter=CounterSpec(
        # Fires at the cross. Set a little deeper than a soccer step-over on
        # purpose, so neither drill's band swallows the other's.
        down_threshold=-0.25,
        up_threshold=0.95,
        min_rep_ms=1_200,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=200, diminishing_after_reps=100),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.03,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone facing you at hip height, far enough back to see both feet. "
        "Take your stance square to it, step across, then walk back to your "
        "stance before the next one."
    ),
    quality=QualitySpec(
        target_rom=1.40,
        consistency_target=0.18,
        consistency_ceiling=0.50,
        tempo_min_ms=1_200,
        tempo_max_ms=4_000,
        w_consistency=0.40, w_depth=0.30, w_tempo=0.10, w_endurance=0.20,
        min_reps=10,
    ),
    load=LoadSpec(load_per_rep=0.3, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

SB_LEAP_DRAG = DrillSpec(
    key="sb_leap_drag",
    name="Leap and Drag",
    sport="softball",
    category=Category.SPEED,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "The pitcher's push off the rubber with no arm: drive out into a long "
        "stride, land, drag the back toe through, then reset. It counts how far "
        "your feet travel apart, so a short step does not register. No throw, "
        "so nothing goes on the day's arm total."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.35),
    counter=CounterSpec(
        # Feet together on the rubber out to a full stride. The widest band on
        # this signal: the defensive shuffles every sport uses sit inside it,
        # which the subsumption guard allows only because this pays more.
        down_threshold=0.70,
        up_threshold=2.05,
        min_rep_ms=1_500,
        max_rep_ms=12_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=120, diminishing_after_reps=60),
    validation=ValidationSpec(
        max_reps_per_second=0.6, min_reps_per_second=0.02,
        min_reps=8, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on to your stride, far enough back to see both feet at full "
        "stretch. Same starting spot every rep, and walk back to it."
    ),
    quality=QualitySpec(
        target_rom=1.60,
        consistency_target=0.12,
        consistency_ceiling=0.36,
        tempo_min_ms=1_500,
        tempo_max_ms=6_000,
        w_consistency=0.35, w_depth=0.35, w_tempo=0.10, w_endurance=0.20,
        min_reps=8,
    ),
    load=LoadSpec(load_per_rep=1.0, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

GEN_ARM_DRIVE = DrillSpec(
    key="gen_arm_drive",
    name="Sprint Arm Drive",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Standing tall, drive your arms like you are sprinting: hand from your "
        "hip pocket up to your chin and back, elbows at a right angle. It "
        "counts each time your right hand comes up from your hip, so both "
        "arms work and the right one is the one it watches."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_wrist",
        reference="right_shoulder",
        smoothing=0.25,
    ),
    counter=CounterSpec(
        # Hip pocket to chin. Entirely below the shoulder, which is what keeps
        # it clear of every throwing drill on the same measurement.
        down_threshold=-0.85,
        up_threshold=-0.05,
        min_rep_ms=300,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.3, daily_rep_cap=600, diminishing_after_reps=300),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=20, min_duration_ms=15_000),
    setup_hint=(
        "Phone side-on at chest height so it can see your right arm from the "
        "hip to above the shoulder. Stand tall, or kneel on one knee."
    ),
    quality=QualitySpec(
        target_rom=0.90,
        consistency_target=0.14,
        consistency_ceiling=0.40,
        tempo_min_ms=300,
        tempo_max_ms=1_200,
        w_consistency=0.35, w_depth=0.30, w_tempo=0.20, w_endurance=0.15,
        min_reps=20,
    ),
    load=LoadSpec(load_per_rep=0.05, throws_per_rep=0.0, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
)

GEN_WALL_DRIVE = DrillSpec(
    key="gen_wall_drive",
    name="Wall Drives",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Hands on a wall, body leaning in at a sprint start angle, and drive "
        "one knee up to hip height and back down, fast. A set on one leg, "
        "then the other. It counts the knee coming up past where a high knee "
        "stops, so a lazy lift does not count."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_knee",
        reference="left_hip",
        smoothing=0.25,
    ),
    counter=CounterSpec(
        # Foot down to the knee above hip height. Contains the high-knee band,
        # so it pays more than a high knee does.
        down_threshold=-0.40,
        up_threshold=0.08,
        min_rep_ms=400,
        max_rep_ms=4_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.5, daily_rep_cap=300, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=2.2, min_reps=12, min_duration_ms=15_000),
    setup_hint=(
        "Phone side-on, far enough back to see you and the wall. Your left "
        "side to the phone for the left-leg set, then turn round for the right."
    ),
    quality=QualitySpec(
        target_rom=0.60,
        consistency_target=0.14,
        consistency_ceiling=0.40,
        tempo_min_ms=400,
        tempo_max_ms=1_500,
        w_consistency=0.30, w_depth=0.35, w_tempo=0.20, w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.15, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

FB_STANCE_HOLD = DrillSpec(
    key="fb_stance_hold",
    name="Three-Point Stance Hold",
    sport="football",
    category=Category.CONDITIONING,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Down in your three-point stance, flat back, weight on the balls of your "
        "feet, and stay there. The clock only runs while your hips are down at "
        "stance height. It cannot see the get-off, which is horizontal, so it "
        "does not pretend to."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # A lineman's stance: hips around the height of a skater's, never a sit.
        down_threshold=0.45, up_threshold=0.75, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=28.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at knee height so it can see how low your hips are. One "
        "hand down, back flat, eyes up."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.4, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)


VB_SHUFFLE = DrillSpec(
    key="vb_shuffle",
    name="Passer's Shuffle",
    sport="volleyball",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Low in your passing stance, shuffle across to where the ball would be "
        "and back, without crossing your feet. One rep is one push. It measures "
        "how far apart your feet get, and it can see when they cross, which is "
        "when a passer ends up reaching instead of getting behind the ball."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # Deliberately identical to every other sport's shuffle. Same movement,
        # measured the same way, so it pays the same whatever it is called.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Stay "
        "low with your arms out in front, and keep your feet from crossing."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.1, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

VB_READY_HOLD = DrillSpec(
    key="vb_ready_hold",
    name="Ready Position Hold",
    sport="volleyball",
    category=Category.CONDITIONING,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Feet wider than your shoulders, knees bent, weight forward on the "
        "balls of your feet, arms out in front, and stay there. The clock only "
        "runs while your hips are actually low. A passer who stands up between "
        "serves is a passer who is late."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # A passing stance: a little higher than a basketball defensive stance,
        # never a sit.
        down_threshold=0.55, up_threshold=0.82, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=26.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height so it can see how low you really "
        "are. Chest up, heels just light, and nothing to lean on."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

HOC_CROSSOVER = DrillSpec(
    key="hoc_crossover",
    name="Dryland Crossovers",
    sport="hockey",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Low in your skating stance, step the outside foot over the inside one "
        "and push off it, the way you cross over on a turn, then reset. A set "
        "leading with each foot. It counts the moment your feet cross. It "
        "cannot see your edges, and there is no ice."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # The same measurement and band as a soccer step-over: feet crossing
        # is feet crossing, so it pays the same as one.
        down_threshold=-0.20,
        up_threshold=1.45,
        min_rep_ms=280,
        max_rep_ms=2_500,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.8,
        daily_rep_cap=500,
        diminishing_after_reps=200,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=15, min_duration_ms=12_000),
    setup_hint=(
        "Phone facing you at hip height, far enough back to see both feet. "
        "Stay down in your stance the whole set, standing up is skating tall."
    ),
    quality=QualitySpec(
        target_rom=1.98,
        consistency_target=0.26,
        consistency_ceiling=0.60,
        tempo_min_ms=280,
        tempo_max_ms=1_000,
        w_consistency=0.35, w_depth=0.25, w_tempo=0.25, w_endurance=0.15,
        min_reps=15,
    ),
    load=LoadSpec(load_per_rep=0.15, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

SWM_WALL_SLIDE = DrillSpec(
    key="swm_wall_slide",
    name="Wall Slides",
    sport="swimming",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Back, head and arms against a wall, elbows bent in a W at shoulder "
        "height. Slide your arms up the wall towards a streamline without "
        "your back or wrists coming off it, then back down. It counts each "
        "time your hands rise from shoulder height to over your head. This "
        "is the shoulder care the pool cannot give you."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_wrist",
        reference="left_shoulder",
        smoothing=0.3,
    ),
    counter=CounterSpec(
        # Hands at shoulder height up to well overhead. Starts above where a
        # jumping jack's hands spend most of their time and finishes far past
        # its top, so the two bands overlap without either containing the other.
        down_threshold=0.05,
        up_threshold=0.85,
        min_rep_ms=1_500,
        max_rep_ms=10_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.6, daily_rep_cap=150, diminishing_after_reps=60),
    validation=ValidationSpec(
        max_reps_per_second=0.6, min_reps=8, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Stand with your back flat against a wall and the phone facing you, "
        "far enough back to see your hands above your head. Feet a small step "
        "out from the wall."
    ),
    quality=QualitySpec(
        target_rom=1.00,
        consistency_target=0.14,
        consistency_ceiling=0.40,
        tempo_min_ms=1_500,
        tempo_max_ms=5_000,
        w_consistency=0.25, w_depth=0.40, w_tempo=0.20, w_endurance=0.15,
        min_reps=8,
    ),
    # The swimmer's shoulder, so it goes on the throwing tissue the way the
    # band pull and the streamline do; a slide up a wall is not a throw.
    load=LoadSpec(load_per_rep=0.2, throws_per_rep=0.0, tissue=Tissue.THROWING),
    tracks_handedness=False,
)
CHR_TOE_TOUCH = DrillSpec(
    key="chr_toe_touch",
    name="Toe-Touch Jumps",
    sport="cheer",
    category=Category.SKILL,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Jump and get your legs out wide to the sides at the top, then land "
        "together. It counts a rep when your feet get far enough apart, and "
        "it has no opinion about how the jump looked, which is your coach's job, not the app's. It "
        "cannot tell a jump from a wide stand, so jump every one."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.35),
    counter=CounterSpec(
        # Feet together out past the widest stride any other drill asks for.
        # The softball stride sits inside this band, which the subsumption
        # guard allows because this pays the same.
        down_threshold=0.70,
        up_threshold=2.60,
        min_rep_ms=1_200,
        max_rep_ms=10_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=100, diminishing_after_reps=50),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.02,
        min_reps=6, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone facing you, far enough back to see your feet at full width in the air. Soft floor or mat, and land with your knees bent."
    ),
    # Counted, never form-scored: in a judged sport a number about how the
    # body looked is the thing this product will not produce.
    quality=None,
    load=LoadSpec(load_per_rep=1.2, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # It cannot see whether you left the ground, so it pays no more than the
    # verified drill on its own signal.
    pattern_verified=False,
    tracks_handedness=False,
)

CHR_MOTIONS = DrillSpec(
    key="chr_motions",
    name="Sharp Motions",
    sport="cheer",
    category=Category.SKILL,
    stimulus=Stimulus.ENDURANCE,
    metric=Metric.REPS,
    description=(
        "Arms from low to high and back, motion after motion: low V, high V, "
        "touchdown, back to the hips. It counts each time your hands travel "
        "from below your shoulders to above them. Whether a motion was sharp "
        "or placed right is for your coach to say."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_wrist",
        reference="left_shoulder",
        smoothing=0.25,
    ),
    counter=CounterSpec(
        # Hands at the hips to above the head. Wider at both ends than a
        # jumping jack's arms, so a jack cannot be passed off as motions.
        down_threshold=-0.70,
        up_threshold=0.45,
        min_rep_ms=500,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.5, daily_rep_cap=400, diminishing_after_reps=200),
    validation=ValidationSpec(
        max_reps_per_second=2.0, min_reps=16, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone facing you at chest height, far enough back to see your hands "
        "above your head. Count it out loud like you would in a routine."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.1, throws_per_rep=0.0, tissue=Tissue.UPPER_BODY),
    tracks_handedness=False,
)

DNC_STRADDLE_JUMP = DrillSpec(
    key="dnc_straddle_jump",
    name="Dance Straddle Jumps",
    sport="dance",
    category=Category.SKILL,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Jump and get your legs out wide to the sides at the top, then land "
        "together. It counts a rep when your feet get far enough apart, and "
        "it has no opinion about how the jump looked, which is your teacher's job, not the app's. It "
        "cannot tell a jump from a wide stand, so jump every one."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.35),
    counter=CounterSpec(
        # Feet together out past the widest stride any other drill asks for.
        # The softball stride sits inside this band, which the subsumption
        # guard allows because this pays the same.
        down_threshold=0.70,
        up_threshold=2.60,
        min_rep_ms=1_200,
        max_rep_ms=10_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=100, diminishing_after_reps=50),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.02,
        min_reps=6, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone facing you, far enough back to see your feet at full width in the air. Sprung or soft floor, and land through your feet."
    ),
    # Counted, never form-scored: in a judged sport a number about how the
    # body looked is the thing this product will not produce.
    quality=None,
    load=LoadSpec(load_per_rep=1.2, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # It cannot see whether you left the ground, so it pays no more than the
    # verified drill on its own signal.
    pattern_verified=False,
    tracks_handedness=False,
)

DNC_KICK = DrillSpec(
    key="dnc_kick",
    name="Kicks",
    sport="dance",
    category=Category.SKILL,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Straight-leg kicks up in front of you and back down, one leg for a "
        "whole set. It counts a kick when your left foot gets above your hip, "
        "so face the phone with your left side and kick your left leg, then "
        "turn round for the right-leg set. Height is counted, not how it looked."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="left_hip",
        smoothing=0.25,
    ),
    counter=CounterSpec(
        # Foot on the floor to above the hip, on the LEFT leg: right ankle
        # against right hip belongs to the football punt alone.
        down_threshold=-1.00,
        up_threshold=0.45,
        min_rep_ms=700,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=160, diminishing_after_reps=80),
    validation=ValidationSpec(
        max_reps_per_second=1.4, min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see from your foot to above your "
        "head. Warm up first, and stand tall rather than leaning back to get "
        "the leg higher."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.5, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

GYM_STRADDLE_JUMP = DrillSpec(
    key="gym_straddle_jump",
    name="Straddle Jumps",
    sport="gymnastics",
    category=Category.SKILL,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Jump and get your legs out wide to the sides at the top, then land "
        "together. It counts a rep when your feet get far enough apart, and "
        "it has no opinion about how the jump looked, which is your coach's and a judge's job, not the app's. It "
        "cannot tell a jump from a wide stand, so jump every one."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.35),
    counter=CounterSpec(
        # Feet together out past the widest stride any other drill asks for.
        # The softball stride sits inside this band, which the subsumption
        # guard allows because this pays the same.
        down_threshold=0.70,
        up_threshold=2.60,
        min_rep_ms=1_200,
        max_rep_ms=10_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=100, diminishing_after_reps=50),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.02,
        min_reps=6, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone facing you, far enough back to see your feet at full width in the air. Mat or sprung floor, and stick the landing."
    ),
    # Counted, never form-scored: in a judged sport a number about how the
    # body looked is the thing this product will not produce.
    quality=None,
    load=LoadSpec(load_per_rep=1.2, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # It cannot see whether you left the ground, so it pays no more than the
    # verified drill on its own signal.
    pattern_verified=False,
    tracks_handedness=False,
)

GYM_LEG_RAISE = DrillSpec(
    key="gym_leg_raise",
    name="Hanging Leg Raises",
    sport="gymnastics",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Hang from a bar, lift both straight legs up in front of you to at "
        "least hip height, then lower them under control. It counts each "
        "time your feet come up past your hips. No swinging, if your whole "
        "body is moving, slow down. How the shape looked is for your coach to say."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="left_hip",
        smoothing=0.3,
    ),
    counter=CounterSpec(
        # Hanging straight down to feet level with the hips.
        down_threshold=-1.30,
        up_threshold=0.00,
        min_rep_ms=1_500,
        max_rep_ms=12_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.5, daily_rep_cap=80, diminishing_after_reps=40),
    validation=ValidationSpec(
        max_reps_per_second=0.6, min_reps=5, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see you from the bar to your feet. "
        "A bar you can hang from with straight arms and your feet clear of "
        "the floor."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=1.0, throws_per_rep=0.0, tissue=Tissue.CORE),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------
# Tennis
#
# The one sport here where the ball never touches the athlete. It comes off a
# racket head roughly sixty centimetres beyond the hand, and the detector
# attributes the contact to the nearest wrist -- so what these drills really
# measure is "the ball left from near this hand". That is enough to tell a
# forehand wing from a backhand one, and not enough to tell which is which, so
# nothing below claims to.
# --------------------------------------------------------------------------

TENNIS = BallSpec(
    required=True,
    contact="body",
    parts=("left_wrist", "right_wrist"),
    min_gap_ms=350,
    min_speed=0.45,
    attribute_side=True,
    detector="vision",
    colours=("optic",),
    diameter_cm=6.7,
)


TEN_WALL_RALLY = DrillSpec(
    key="ten_wall_rally",
    name="Wall Rally",
    sport="tennis",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description="Rally against a wall. Counts every shot you hit.",
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=350, max_rep_ms=6_000,
    ),
    # A tennis ball comes off the strings fast, which makes the impulse obvious
    # -- and lets the floor bounce in between be ignored.
    ball=TENNIS,
    scoring=ScoringSpec(xp_per_rep=0.8, daily_rep_cap=700, diminishing_after_reps=250),
    validation=ValidationSpec(max_reps_per_second=2.5, min_reps=8),
    setup_hint="Prop the phone up behind or beside you. It just needs to see the ball.",
    quality=None,
    load=LoadSpec(load_per_rep=0.5, load_per_minute=1.8, tissue=Tissue.UPPER_BODY),
    tracks_handedness=True,
    sound=TENNIS_SOUND,
)

TEN_ALTERNATE = DrillSpec(
    key="ten_alternate",
    name="Alternating Wings",
    sport="tennis",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Rally against the wall changing wing every shot, forehand, "
        "backhand, forehand. The app checks the ball really is leaving from "
        "alternate sides of you; if you settle onto one wing it counts as an "
        "ordinary rally and says so."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=450, max_rep_ms=6_000,
    ),
    ball=replace(TENNIS, alternation="alternating", min_gap_ms=450),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=12),
    setup_hint=(
        "Stand further off the wall than feels comfortable so you have time to "
        "turn. Phone square to you, from the side it cannot tell which wing "
        "the ball came off."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.6, load_per_minute=1.9, tissue=Tissue.UPPER_BODY),
    tracks_handedness=True,
    sound=TENNIS_SOUND,
)

TEN_ONE_WING = DrillSpec(
    key="ten_one_wing",
    name="One Wing",
    sport="tennis",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Every ball on the same wing, recovering to the middle between shots. "
        "The app checks the ball keeps leaving from the same side of you, it "
        "cannot tell a forehand from a backhand, so which wing you pick is "
        "yours to decide and worth making the weaker one."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=450, max_rep_ms=6_000,
    ),
    ball=replace(TENNIS, alternation="same_hand", min_gap_ms=450),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(max_reps_per_second=2.0, min_reps=12),
    setup_hint=(
        "Pick a wing and stay on it. Recover to the middle after every ball, "
        "standing still on one side is a different, much easier drill."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.6, load_per_minute=1.9, tissue=Tissue.UPPER_BODY),
    tracks_handedness=True,
    sound=TENNIS_SOUND,
)

TEN_VOLLEY = DrillSpec(
    key="ten_volley",
    name="Wall Volleys",
    sport="tennis",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Close to the wall, no bounce, short punchy blocks. This one has a "
        "speed floor rather than a ceiling: a groundstroke rally cannot be "
        "sustained this fast, which is how the app knows these were volleys."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=200, max_rep_ms=3_000,
    ),
    ball=replace(TENNIS, min_gap_ms=200, min_speed=0.35),
    scoring=ScoringSpec(xp_per_rep=1.1, daily_rep_cap=500, diminishing_after_reps=200),
    validation=ValidationSpec(
        max_reps_per_second=5.0,
        # The whole verification. Standing back and rallying cannot reach this
        # rate, and standing close and blocking cannot avoid it.
        min_reps_per_second=1.3,
        min_reps=20, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Two metres off the wall, racket up in front of you. Short blocks, no "
        "backswing, if you are taking one, you are too far back."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.3, load_per_minute=2.0, tissue=Tissue.UPPER_BODY),
    tracks_handedness=True,
    sound=TENNIS_VOLLEY_SOUND,
)

#: Sound-first. Nothing else in the drill makes a sound but the ball on the
#: strings, so it is the cleanest case for the ear in the whole sport.
TEN_RACKET_BOUNCE = DrillSpec(
    key="ten_racket_bounce",
    name="Racket Bounces",
    sport="tennis",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Bounce the ball straight up off your strings, low and steady, as "
        "many times as you can without letting it drop. Counted by the tick "
        "of the ball on the strings where the phone can hear it, and by the "
        "ball otherwise. Pickleball players can do it with a paddle."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.4),
    counter=CounterSpec(
        down_threshold=0.0, up_threshold=1.0, min_rep_ms=180, max_rep_ms=3_000,
    ),
    # The ball barely leaves the racket head, so contact speed is low and the
    # gap is short. Same ball as every other tennis drill.
    ball=replace(TENNIS, min_gap_ms=180, min_speed=0.20),
    scoring=ScoringSpec(
        # The lowest-paid tennis ball drill: touch and control, a warm-up
        # rather than a stroke. Below the rally, so bouncing it on the spot
        # is never the best-paying way to spend time against a wall.
        xp_per_rep=0.4, daily_rep_cap=800, diminishing_after_reps=300,
    ),
    validation=ValidationSpec(
        max_reps_per_second=5.0,
        # A ball kept going on the strings comes back at least this often.
        # Slower than this, it was being caught between touches.
        min_reps_per_second=1.2,
        min_reps=20, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone within a few metres, where it can see the racket and hear the "
        "ball. Racket face flat, ball no higher than your head."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.05, load_per_minute=0.8, tissue=Tissue.UPPER_BODY),
    # One hand holds the racket the whole time, and which one is the
    # athlete's choice rather than something to measure.
    tracks_handedness=False,
    sound=RACKET_BOUNCE_SOUND,
)

TEN_SERVE = DrillSpec(
    key="ten_serve",
    name="Serve Motion",
    sport="tennis",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Toss and serve into a fence or a wall. It watches your hitting arm "
        "rather than the ball, so it counts full service motions and not "
        "half-hearted ones, and it has no idea whether the serve would have "
        "gone in."
    ),
    signal=SignalSpec(
        # The same signal the basketball shot and the volleyball swing use, for
        # the same reason: it picks the hitting arm out of the frame rather
        # than naming a side, so a left-handed server is measured on the arm
        # that is actually serving.
        kind=SignalKind.SHOOTING_ARM,
        smoothing=0.28,
    ),
    counter=CounterSpec(
        # Racket dropped behind the back, then driven up through contact.
        down_threshold=85.0,
        up_threshold=162.0,
        min_rep_ms=1_200,
        max_rep_ms=12_000,
        rising_completes=True,
    ),
    # Confirm, never count: the arm finds the serve and the ball's only job is
    # to establish there was one.
    ball=replace(
        TENNIS, mode="confirm", required=False, min_gap_ms=1_200,
        min_speed=0.5, attribute_side=False, min_track_quality=0.28,
    ),
    scoring=ScoringSpec(xp_per_rep=1.8, daily_rep_cap=150, diminishing_after_reps=70),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.03,
        min_reps=8, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Somewhere you can hit into safely, phone square to you and far enough "
        "back to see your whole arm. Same toss every time, everything after "
        "it is just repeating."
    ),
    quality=QualitySpec(
        # Measured at this drill's own tempo rather than at one rep a second,
        # which is faster than anybody serves. See bb_fielding above -- the
        # same harness fix moved both, and for the same reason.
        target_rom=94.0,
        # A serve has to be repeatable before it is worth making it fast, so
        # consistency carries the most weight.
        consistency_target=0.11,
        consistency_ceiling=0.36,
        tempo_min_ms=1_200,
        tempo_max_ms=4_000,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.15,
        min_reps=10,
    ),
    load=LoadSpec(
        load_per_rep=1.2,
        # The serve is tennis's throwing action. It is the same overhead chain
        # a pitch count exists to watch, and a serving shoulder at fifteen gets
        # hurt exactly the way a pitching one does.
        throws_per_rep=1.0, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

TEN_SPLIT_STEP = DrillSpec(
    key="ten_split_step",
    name="Split Steps",
    sport="tennis",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "The small hop you land from just as your opponent hits. Land wide and "
        "balanced, then push off. It counts the hop, so a step that never "
        "leaves the ground does not register."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.32),
    counter=CounterSpec(
        # A split step is a small hop from an already-low stance, so it lives
        # high and narrow -- well clear of every jump drill in the catalogue,
        # which all start from standing and go much further.
        down_threshold=0.86,
        up_threshold=1.04,
        min_rep_ms=500,
        max_rep_ms=4_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.7, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(
        max_reps_per_second=2.0, min_reps_per_second=0.15,
        min_reps=15, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at hip height. Small hop, land with your feet wider "
        "than your shoulders, and push off straight away. If you are landing "
        "narrow you cannot go anywhere."
    ),
    quality=QualitySpec(
        # The counter band spans 0.18 and a real hop overshoots it slightly, so a
        # textbook rep covers about this much. 0.16 was guesswork and the
        # calibration sweep caught it.
        target_rom=0.20,
        consistency_target=0.16,
        tempo_min_ms=500,
        tempo_max_ms=2_500,
        w_consistency=0.35,
        w_depth=0.25,
        w_tempo=0.20,
        w_endurance=0.20,
        min_reps=15,
    ),
    load=LoadSpec(load_per_rep=0.5, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

TEN_RECOVERY = DrillSpec(
    key="ten_recovery",
    name="Recovery Shuffle",
    sport="tennis",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Side to side along the baseline without crossing your feet. One rep "
        "is one push. It measures how far apart your feet get, and it can see "
        "when they cross, which is the moment you stop being able to change "
        "direction."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # Identical to the basketball slide and the soccer shuffle. It is the
        # same movement measured the same way, and the app cannot tell a player
        # recovering across a baseline from a guard sliding -- so it must not
        # pay differently for the sport's name.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Stay "
        "low, shuffle, and never cross your feet."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.1, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)



# --------------------------------------------------------------------------
# Hockey
#
# The sport where the thing being trained happens somewhere the phone cannot
# go. Nobody props a phone on the boards and skates a drill past it, so every
# drill here is off-ice work -- which is not a compromise, it is what a hockey
# player's driveway hour actually is: a shooting pad, a stickhandling ball,
# and legs.
#
# **There is no puck spec anywhere in this section, and that is deliberate.**
# A puck is black, matte and usually on a dark surface. The vision detector
# works in normalised chroma, and black has no chroma at all -- it is not a
# colour, it is an absence of light. A black preset would match every shadow,
# every dark shoe and every gap under a garage door, and a detector that fires
# on shadows is worse than no detector, because it produces confident wrong
# numbers instead of honest silence. So these drills count from the body only,
# and nothing here claims a puck was ever seen.
#
# What replaces the ball check is the sweep signal's sign. A rep arms on one
# side of the body and fires on the other, so the three stick drills below are
# separated from each other by how far across the body the hands actually
# travelled -- a narrow handle physically cannot fire the wide one's
# thresholds -- and each pays more than the one it contains.
# --------------------------------------------------------------------------

HOC_STICKHANDLE = DrillSpec(
    key="hoc_stickhandle",
    name="Stickhandling",
    sport="hockey",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Ball or puck side to side in front of you, as quick as you can keep "
        "it clean. One rep is one trip across your body and back. It reads "
        "your hands, not the puck, so it counts the handle, and it has no "
        "idea whether the puck stayed on the blade."
    ),
    signal=SignalSpec(
        # The first horizontal hand measurement in the catalogue. Stickhandling
        # moves the hands almost purely sideways, so every height and angle
        # signal here reads it as an athlete standing still -- which is why the
        # defining skill of the sport had no drill anywhere.
        kind=SignalKind.HAND_SWEEP,
        # Light, because this is the fastest oscillation in the catalogue.
        # Tight handles run past three cycles a second, which is seven or eight
        # frames a cycle at 30fps, and a heavy filter simply erases them.
        smoothing=0.60,
    ),
    counter=CounterSpec(
        # Tight handles: the hands stay close to the middle of the chest and
        # the puck does the travelling. Narrow on purpose -- this is the band
        # the other two stick drills contain rather than the other way round.
        down_threshold=-0.18,
        up_threshold=0.18,
        min_rep_ms=220,
        max_rep_ms=2_500,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=1.0,
        daily_rep_cap=900,
        diminishing_after_reps=300,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=4.5,
        # The verification, and the reason this pays a full point. A wide
        # handle or a shot cannot be repeated at this rate, so a session that
        # sustains it was the drill it says it was.
        min_reps_per_second=0.90,
        min_reps=30,
        min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you at about chest height, far enough back "
        "to see both hands the whole way across. It needs to see you from the "
        "front, side-on it cannot tell forehand from backhand at all."
    ),
    quality=QualitySpec(
        target_rom=0.48,
        # Handles are about repeatability before they are about width.
        consistency_target=0.12,
        consistency_ceiling=0.36,
        tempo_min_ms=220,
        tempo_max_ms=900,
        w_consistency=0.40,
        w_depth=0.20,
        w_tempo=0.20,
        w_endurance=0.20,
        min_reps=25,
    ),
    load=LoadSpec(
        load_per_rep=0.12,
        load_per_minute=1.2,
        # Nothing here goes overhead. A hockey player's arm risk is not a
        # thrower's, and putting stick work on the throwing ledger would make
        # the one number that ledger exists to protect meaningless.
        throws_per_rep=0.0,
        tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
)

HOC_WIDE_HANDLES = DrillSpec(
    key="hoc_wide_handles",
    name="Wide Handles",
    sport="hockey",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The same handle, pushed right out to each side, full extension one "
        "way, full extension the other. Slower and much wider than tight "
        "handles, and the app can tell the difference, because a narrow handle "
        "never reaches these thresholds."
    ),
    signal=SignalSpec(kind=SignalKind.HAND_SWEEP, smoothing=0.50),
    counter=CounterSpec(
        # Hands out past the shoulder on each side. Contains the tight handle's
        # band, which is why it has to pay more than one -- see the subsumption
        # guard in tests/test_drills.py.
        down_threshold=-0.42,
        up_threshold=0.42,
        min_rep_ms=500,
        max_rep_ms=5_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(
        max_reps_per_second=2.0, min_reps_per_second=0.20,
        min_reps=15, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Same setup as tight handles, but stand back further, your hands go "
        "a long way out and the app only counts what it can see."
    ),
    quality=QualitySpec(
        target_rom=1.10,
        consistency_target=0.16,
        consistency_ceiling=0.45,
        tempo_min_ms=500,
        tempo_max_ms=2_200,
        # Width is the whole point of this one, so depth carries the weight
        # that consistency carries in the tight version.
        w_consistency=0.25,
        w_depth=0.40,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=15,
    ),
    load=LoadSpec(
        load_per_rep=0.30, load_per_minute=1.4,
        throws_per_rep=0.0, tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
)

HOC_SHOT = DrillSpec(
    key="hoc_shot",
    name="Wrist Shots",
    sport="hockey",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Off a pad into a net. It follows your hands sweeping the puck from "
        "behind your back foot right through to the follow-through, so a full "
        "shot counts and a flick of the wrists does not. It cannot see the "
        "puck and does not know where it went, what it knows is that your "
        "hands travelled the whole way."
    ),
    signal=SignalSpec(kind=SignalKind.HAND_SWEEP, smoothing=0.40),
    counter=CounterSpec(
        # The widest band on this signal: loaded behind the back foot, through
        # the release, out to a high follow-through across the body. Contains
        # both handle drills, so it pays more than either.
        down_threshold=-0.62,
        up_threshold=0.62,
        min_rep_ms=1_400,
        max_rep_ms=12_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=150, diminishing_after_reps=80),
    validation=ValidationSpec(
        max_reps_per_second=0.8, min_reps_per_second=0.03,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone in front of you, past the net and off to the side you are "
        "facing, high enough to see your hands finish. Same spot on the pad "
        "every shot, moving around teaches you nothing."
    ),
    quality=QualitySpec(
        target_rom=1.60,
        consistency_target=0.12,
        consistency_ceiling=0.40,
        tempo_min_ms=1_400,
        tempo_max_ms=6_000,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.10,
        w_endurance=0.20,
        min_reps=10,
    ),
    load=LoadSpec(
        load_per_rep=0.9,
        # A shot is rotation through the hips and core, not an overhead throw.
        # Deliberately off the arm's ledger for the same reason a bat swing is.
        throws_per_rep=0.0,
        tissue=Tissue.CORE,
    ),
    tracks_handedness=False,
)

HOC_BUTTERFLY = DrillSpec(
    key="hoc_butterfly",
    name="Butterfly Recoveries",
    sport="hockey",
    category=Category.AGILITY,
    stimulus=Stimulus.POWER,
    metric=Metric.REPS,
    description=(
        "Down into the butterfly and back up to your skates, over and over. "
        "It measures how far your hips travel, so dropping to a knee does not "
        "register as getting down, and getting back up is half the rep."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # Hips nearly to the floor and back to standing. The floor of this band
        # deliberately sits just above a burpee's, so a set of burpees does not
        # fire it -- a burpee is worth more per rep and the two must not be
        # interchangeable.
        down_threshold=0.28,
        up_threshold=0.92,
        min_rep_ms=1_000,
        max_rep_ms=9_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.7, daily_rep_cap=150, diminishing_after_reps=70),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps_per_second=0.04,
        min_reps=10, min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height, on a soft floor. Pads if you have "
        "them. This is the drop and the recovery, the app cannot see whether "
        "you sealed, only how far you went and how fast you got back."
    ),
    quality=QualitySpec(
        target_rom=0.62,
        consistency_target=0.14,
        tempo_min_ms=1_000,
        tempo_max_ms=4_000,
        # Getting back up is what a goalie runs out of, so endurance is
        # weighted harder here than anywhere else in this section.
        w_consistency=0.20,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.35,
        min_reps=10,
    ),
    load=LoadSpec(load_per_rep=1.6, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)

HOC_SHUFFLE = DrillSpec(
    key="hoc_shuffle",
    name="Zone Slides",
    sport="hockey",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Slide across the top of the zone without ever turning your hips. One "
        "rep is one push. It measures how far apart your feet are, so a step "
        "that goes nowhere does not count, and it can see when your feet "
        "cross, which off the ice is the exact moment you stop being able to "
        "change direction."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # Identical to the basketball slide, the soccer shuffle and the tennis
        # recovery step, because it is identical work: the same feet, the same
        # width, the same crossing error. Four sports on one measurement, all
        # paying the same, is the honest outcome rather than a coincidence.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Stay "
        "low, push off the outside foot, and never let them cross."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.1, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)

HOC_STANCE = DrillSpec(
    key="hoc_stance",
    name="Skater's Stance",
    sport="hockey",
    category=Category.CONDITIONING,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Knees bent, chest up, weight on the balls of your feet, and stay "
        "there. The clock only runs while your hips are actually down. Stand "
        "up out of it and it stops, which is the whole drill."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.35),
    counter=CounterSpec(
        # Lower than a basketball defensive stance and higher than a catcher's
        # crouch. A skating stance is a deep knee bend with the chest forward,
        # not a sit -- below 0.45 the athlete has dropped onto their heels,
        # which is a squat hold and a different exercise.
        down_threshold=0.45, up_threshold=0.72, min_rep_ms=400, max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=30.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone side-on at about knee height so it can see how low you really "
        "are. Chest up, back flat, and nothing to lean on."
    ),
    quality=None,
    load=LoadSpec(load_per_rep=0.0, load_per_minute=3.6, tissue=Tissue.LOWER_BODY),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------
# Football
#
# The sport that walks straight into a model built for a different one. The
# diamond build gave the load model an age-scaled daily throwing ceiling
# because youth pitching volume is the most-studied injury risk in this
# catalogue. A quarterback throws more in a week than most pitchers, into an
# off season that does not exist, and nobody counts any of it.
#
# **No ball spec anywhere in this sport, and for a different reason than
# hockey's.** A football is not a sphere. The vision detector finds a ball by
# fitting a circle of a known diameter, so an oblong brown object seen from an
# angle it never predicts is not a hard case for it -- it is the wrong shape of
# problem entirely. So these count from the body, and nothing claims otherwise.
#
# What is missing here is missing honestly. A lineman's get-off is horizontal
# explosion and the camera measures vertical hip travel, which is a squat jump
# with a different name; a backpedal and a hip flip need a depth the phone does
# not have. Those are not in the catalogue rather than being approximated.
# --------------------------------------------------------------------------

#: All three passing drills read the throwing hand against the shoulder on the
#: same side, and are separated from each other by how much of the arm action
#: the athlete actually used -- a quick release physically cannot reach a deep
#: ball's thresholds. Each pays more than the band it contains, and each costs
#: the arm more, which is the part that matters.
FB_THROW_SIGNAL = SignalSpec(
    kind=SignalKind.RELATIVE_HEIGHT,
    landmark="right_wrist",
    reference="right_shoulder",
    smoothing=0.40,
)

FB_QUICK_RELEASE = DrillSpec(
    key="fb_quick_release",
    name="Quick Release",
    sport="football",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Short, fast throws with a compact arm action, ball out before the "
        "front foot lands. There is a speed floor here: a full throw cannot be "
        "repeated this quickly, which is how the app knows these were quick "
        "ones."
    ),
    signal=FB_THROW_SIGNAL,
    counter=CounterSpec(
        # The narrowest of the three. The hand barely drops below the shoulder
        # before it comes back through.
        down_threshold=-0.10,
        up_threshold=0.40,
        min_rep_ms=700,
        max_rep_ms=5_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=0.8, daily_rep_cap=250, diminishing_after_reps=120),
    validation=ValidationSpec(
        max_reps_per_second=1.6,
        # The verification, and it has to clear the FULL throw's ceiling rather
        # than the deep ball's. At 0.40 a session of ordinary throws satisfied
        # this floor -- and because a quick release costs the arm half what a
        # throw does, mislabelling would have halved what the day's throwing
        # total ever saw. In this sport that is the one exploit that matters.
        min_reps_per_second=1.00,
        min_reps=20, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on so it can see your throwing arm through the whole "
        "motion. Close to the wall or the net, this is the release, not the "
        "throw."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=0.5,
        # Submaximal and short, but still overhead and still repeated, so it
        # belongs on the arm's ledger at a reduced rate rather than at none.
        throws_per_rep=0.5, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

FB_WALL_THROW = DrillSpec(
    key="fb_wall_throw",
    # Not "Wall Throws" -- baseball already has that name, and two drills with
    # one name is two drills a coach cannot tell apart in a menu.
    name="Pocket Throws",
    sport="football",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Ordinary throws into a wall or a net, at the distance you actually "
        "play at. It follows your throwing hand, so a full motion counts and a "
        "flick does not. Every rep goes on the day's arm total."
    ),
    signal=FB_THROW_SIGNAL,
    counter=CounterSpec(
        down_threshold=-0.18,
        up_threshold=0.48,
        min_rep_ms=1_200,
        max_rep_ms=10_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=200, diminishing_after_reps=100),
    validation=ValidationSpec(
        max_reps_per_second=0.9, min_reps_per_second=0.05,
        min_reps=12, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see your arm from the load to the "
        "follow-through. Same footwork every rep."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        # A throw has to be repeatable before it is worth making it hard.
        consistency_target=0.10,
        consistency_ceiling=0.34,
        tempo_min_ms=1_200,
        tempo_max_ms=5_000,
        w_consistency=0.40,
        w_depth=0.25,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.0, throws_per_rep=1.0, tissue=Tissue.THROWING),
    tracks_handedness=True,
)

FB_DEEP_BALL = DrillSpec(
    key="fb_deep_ball",
    name="Deep Balls",
    sport="football",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Fewer throws, all of them hard. Full drop, full turn, everything into "
        "it. Each one costs the arm more than a normal throw and the app "
        "counts it that way, which is the whole reason to keep the number "
        "small."
    ),
    signal=FB_THROW_SIGNAL,
    counter=CounterSpec(
        # The widest of the three: the hand drops further into the load and
        # finishes higher across the body.
        down_threshold=-0.28,
        up_threshold=0.58,
        min_rep_ms=2_500,
        max_rep_ms=20_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=2.0, daily_rep_cap=60, diminishing_after_reps=30),
    validation=ValidationSpec(
        max_reps_per_second=0.35, min_reps_per_second=0.02,
        min_reps=6, min_duration_ms=60_000,
    ),
    setup_hint=(
        "Somewhere with real room, phone side-on. If you are throwing these "
        "flat-footed you are throwing with your arm, and that is exactly what "
        "the day's total is trying to protect."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=1.8,
        # Each of these is a harder throw than a catch-play one, and the arm
        # knows it. Counting them one-for-one would understate the day.
        throws_per_rep=1.5, tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)

FB_KICK = DrillSpec(
    key="fb_kick",
    name="Kicking Swings",
    sport="football",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The full leg swing, with or without a ball. It follows your kicking "
        "foot from the ground to the top of the follow-through, so a half "
        "swing does not count. A punt is a punt in either code, so rugby "
        "kickers use this drill too, it is the highest-volume thing anybody "
        "on either field does alone, and until now nothing counted it."
    ),
    signal=SignalSpec(
        # The kicking foot against the hip on the same side. By far the largest
        # excursion of any leg measurement here -- a punt finishes with the
        # ankle above the hip, which nothing else in the catalogue ever does.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_ankle",
        reference="right_hip",
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=-1.10,
        up_threshold=0.55,
        min_rep_ms=1_500,
        max_rep_ms=15_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.6, daily_rep_cap=120, diminishing_after_reps=60),
    validation=ValidationSpec(
        max_reps_per_second=0.6, min_reps_per_second=0.02,
        min_reps=10, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on to your kicking leg, far enough back to see the whole "
        "swing. Same approach every rep, changing it teaches you nothing."
    ),
    quality=QualitySpec(
        # Measured, not guessed -- and the guess was badly low. Standing puts
        # the kicking ankle about 1.4 torso lengths below the hip and a punt
        # finishes nearly a torso above it, so a textbook swing covers 2.3.
        # At 1.55 every honest rep would have scored full depth with a third of
        # the swing missing, which is exactly the half a young kicker skips.
        target_rom=2.30,
        consistency_target=0.12,
        consistency_ceiling=0.38,
        tempo_min_ms=1_500,
        tempo_max_ms=6_000,
        w_consistency=0.40,
        w_depth=0.30,
        w_tempo=0.10,
        w_endurance=0.20,
        min_reps=10,
    ),
    load=LoadSpec(
        load_per_rep=1.5,
        # Nothing overhead, so this stays off the arm's ledger -- but a young
        # kicker's hip and groin take a beating that nobody counts either, and
        # the per-rep load says so.
        throws_per_rep=0.0, tissue=Tissue.LOWER_BODY,
    ),
    tracks_handedness=True,
)

FB_SHUFFLE = DrillSpec(
    key="fb_shuffle",
    name="Mirror Slides",
    sport="football",
    category=Category.AGILITY,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Slide across without turning your hips, a defensive back mirroring "
        "a receiver, or a tackle's kick-slide in pass protection. They are the "
        "same feet doing the same job, so they are one drill. One rep is one "
        "push, and it can see when your feet cross, which is the moment "
        "somebody gets past you."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # The fifth sport on this one band. Basketball's slide, soccer's
        # shuffle, tennis's recovery step, hockey's zone slide and this are the
        # same feet doing the same work, and they all pay the same.
        down_threshold=1.30,
        up_threshold=1.80,
        min_rep_ms=280,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=3.0, min_reps_per_second=0.15,
        min_reps=10, min_duration_ms=20_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both feet. Stay "
        "low, push off the outside foot, and never let them cross."
    ),
    quality=QualitySpec(
        target_rom=0.70,
        consistency_target=0.18,
        tempo_min_ms=280,
        tempo_max_ms=1_400,
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.20,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=1.1, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)


# --------------------------------------------------------------------------
# Rugby
#
# The sport where most of the game is unavailable to a solo camera, and saying
# so is most of the work. Tackling, rucking, scrummaging and lineout lifting
# all need at least one other person, and none of them should be practised
# alone by a fourteen-year-old in a garden. What is left is passing, kicking
# and conditioning -- which happens to be exactly what a rugby player's hour at
# home has always been.
#
# **Passing reads on the hockey sweep signal, and means something different on
# it.** A hockey player's short side is their backhand, which they will have
# for life. A rugby player is required to pass off both hands from anywhere,
# so a short side is a gap the sport finds inside one game. Same number,
# different conclusion -- which is why `sweep.py` reports the asymmetry and
# names neither side.
#
# The three drills below extend a ladder that now runs across two sports and
# six drills on one measurement. Every band contains the one below it, so every
# rate has to rise with it: there is no way to earn more by doing less.
# --------------------------------------------------------------------------

RUG_QUICK_HANDS = DrillSpec(
    key="rug_quick_hands",
    # Not "Quick Hands" -- baseball has that. A pop is what a rugby coach calls
    # a short ball anyway, so the sport's own word is also the unique one.
    name="Pop Passing",
    sport="rugby",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Catch and pass in one movement, close to the wall, both directions. "
        "One rep is one trip across your body. There is a speed floor here: a "
        "long pass cannot be repeated this fast, which is how the app knows "
        "these were quick ones."
    ),
    signal=SignalSpec(
        # The same measurement a stickhandle runs on: the hands crossing the
        # middle of the chest. A pass is that crossing done once and released.
        kind=SignalKind.HAND_SWEEP,
        smoothing=0.55,
    ),
    counter=CounterSpec(
        # The hands stay in tight. Narrow on purpose -- this is the band the
        # other two contain rather than the other way round.
        down_threshold=-0.22,
        up_threshold=0.22,
        min_rep_ms=350,
        max_rep_ms=3_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        xp_per_rep=1.1,
        daily_rep_cap=500,
        diminishing_after_reps=220,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=3.0,
        # The verification. A full pass cannot be repeated at this rate.
        min_reps_per_second=0.70,
        min_reps=25,
        min_duration_ms=25_000,
    ),
    setup_hint=(
        "Phone square in front of you at chest height. It has to see you from "
        "the front, side-on it cannot tell a pass left from a pass right at "
        "all, and this drill is entirely about the difference."
    ),
    quality=QualitySpec(
        target_rom=0.55,
        consistency_target=0.12,
        consistency_ceiling=0.36,
        tempo_min_ms=350,
        tempo_max_ms=1_400,
        w_consistency=0.40,
        w_depth=0.20,
        w_tempo=0.20,
        w_endurance=0.20,
        min_reps=25,
    ),
    load=LoadSpec(
        load_per_rep=0.15,
        load_per_minute=1.2,
        # A rugby pass is a chest-height push, not an overhead throw. Putting
        # it on the arm's ledger would fill the one number that ledger exists
        # to protect with work that does not threaten it.
        throws_per_rep=0.0,
        tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
)

RUG_WALL_PASS = DrillSpec(
    key="rug_wall_pass",
    # Not "Wall Passing" -- soccer has that.
    name="Catch and Pass",
    sport="rugby",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "Pass into a wall, catch it, pass it back the other way. A rep only "
        "counts if your hands actually cross your body, so passing off your "
        "good side all session does not register as passing."
    ),
    signal=SignalSpec(kind=SignalKind.HAND_SWEEP, smoothing=0.50),
    counter=CounterSpec(
        down_threshold=-0.38,
        up_threshold=0.38,
        min_rep_ms=600,
        max_rep_ms=6_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=400, diminishing_after_reps=180),
    validation=ValidationSpec(
        max_reps_per_second=1.6, min_reps_per_second=0.15,
        min_reps=15, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone square in front of you, far enough back to see both hands the "
        "whole way across. Stand further off the wall than feels necessary."
    ),
    quality=QualitySpec(
        target_rom=0.98,
        consistency_target=0.14,
        consistency_ceiling=0.42,
        tempo_min_ms=600,
        tempo_max_ms=2_500,
        w_consistency=0.35,
        w_depth=0.30,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=15,
    ),
    load=LoadSpec(
        load_per_rep=0.30, load_per_minute=1.3,
        throws_per_rep=0.0, tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
)

RUG_SPIN_PASS = DrillSpec(
    key="rug_spin_pass",
    name="Spin Passing",
    sport="rugby",
    category=Category.SKILL,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The long one, off both hands. Hands start behind your back hip and "
        "finish pointing at the target, which is the widest sweep in the "
        "sport, and the app can tell it from a short pass, because a short "
        "pass never gets there."
    ),
    signal=SignalSpec(kind=SignalKind.HAND_SWEEP, smoothing=0.45),
    counter=CounterSpec(
        down_threshold=-0.58,
        up_threshold=0.58,
        min_rep_ms=1_100,
        max_rep_ms=9_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.35, daily_rep_cap=250, diminishing_after_reps=110),
    validation=ValidationSpec(
        max_reps_per_second=0.9, min_reps_per_second=0.05,
        min_reps=12, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Room to throw it properly, phone square in front of you. If the pass "
        "is not travelling you are doing the short drill with a longer name."
    ),
    quality=QualitySpec(
        target_rom=1.50,
        consistency_target=0.14,
        consistency_ceiling=0.44,
        tempo_min_ms=1_100,
        tempo_max_ms=4_000,
        # Width is what makes a spin pass a spin pass.
        w_consistency=0.30,
        w_depth=0.35,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=12,
    ),
    load=LoadSpec(
        load_per_rep=0.45, load_per_minute=1.2,
        throws_per_rep=0.0, tissue=Tissue.UPPER_BODY,
    ),
    tracks_handedness=False,
)


# --------------------------------------------------------------------------
# Swimming
#
# The only sport here where the athlete is somewhere the phone cannot follow,
# and the only one whose drills are therefore ALL dryland by definition rather
# than by compromise. That is not a workaround -- a swimmer's dryland hour is a
# real and separately coached part of the sport, and it is the part that
# decides whether their shoulders survive the yardage.
#
# Nothing here counts a stroke, a length or a turn, and nothing pretends to.
# What the pool volume itself does is reach the load model through the training
# log, which is where swimming's actual injury risk lives.
# --------------------------------------------------------------------------

SWM_STREAMLINE = DrillSpec(
    key="swm_streamline",
    name="Streamline Hold",
    sport="swimming",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Arms locked overhead, one hand over the other, ears squeezed between "
        "your biceps, body in one straight line. The clock runs only while "
        "your hands are actually up, letting them drift forward stops it."
    ),
    signal=SignalSpec(
        # The hands against the shoulder line. This is the one position the
        # whole sport is built around: every push-off, every turn and every
        # start passes through it, and until now nothing in the catalogue
        # measured an arm held overhead at all.
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_wrist",
        reference="left_shoulder",
        smoothing=0.35,
    ),
    counter=CounterSpec(
        # Wrists well above the shoulder line. A jumping jack passes through
        # the bottom of this on the way up; a streamline lives at the top of
        # it, which is why the floor sits above where a jack ever reaches.
        down_threshold=0.55,
        up_threshold=1.15,
        min_rep_ms=400,
        max_rep_ms=60_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=30.0, daily_rep_cap=1_000),
    validation=ValidationSpec(
        max_reps_per_second=1.0, min_reps=0, min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on, far enough back to see your hands and your hips at "
        "once. Standing is fine. If your ribs are flaring out at the front you "
        "are arching rather than streamlining."
    ),
    quality=None,
    load=LoadSpec(
        load_per_rep=0.0,
        load_per_minute=3.0,
        throws_per_rep=0.0,
        # The same shoulder a throwing sport loads, reached a different way.
        # It goes on the tissue axis so a swimmer with a shoulder history gets
        # an earlier caution -- and NOT on the throw count, because that
        # ceiling is derived from pitch guidance and holding a position is not
        # a pitch.
        tissue=Tissue.THROWING,
    ),
    tracks_handedness=False,
)

SWM_PULL = DrillSpec(
    key="swm_pull",
    name="Dryland Pulls",
    sport="swimming",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Bands anchored high, bent forward, and pull from full reach through "
        "to your hip. It follows your hand the whole way, so a half pull does "
        "not count, and a half pull is what everybody does once the set gets "
        "long."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="right_wrist",
        reference="right_shoulder",
        smoothing=0.40,
    ),
    counter=CounterSpec(
        # Hand at the hip through to full extension in front of the shoulder.
        # Sits inside a softball windmill's band, which is why it pays less
        # than one -- see the subsumption guard.
        down_threshold=-0.60,
        up_threshold=0.40,
        min_rep_ms=900,
        max_rep_ms=8_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(xp_per_rep=1.2, daily_rep_cap=300, diminishing_after_reps=140),
    validation=ValidationSpec(
        max_reps_per_second=1.2, min_reps_per_second=0.06,
        min_reps=15, min_duration_ms=30_000,
    ),
    setup_hint=(
        "Phone side-on to the arm you are pulling with, far enough back to see "
        "it from full reach to your hip. Hinge at the hips so your back is "
        "flat, standing upright turns this into a different exercise."
    ),
    quality=QualitySpec(
        # Measured. Hinged forward, the hand starts about half a torso above
        # the shoulder line and finishes about 0.7 below it at the hip, so a
        # full pull covers roughly 1.15. The 0.90 I first wrote would have paid
        # full depth for a pull that stopped at the ribs.
        target_rom=1.15,
        consistency_target=0.12,
        consistency_ceiling=0.38,
        tempo_min_ms=900,
        tempo_max_ms=3_500,
        # Depth is the point. The back half of the pull is the half that
        # disappears when a swimmer gets tired, in the water and out of it.
        w_consistency=0.25,
        w_depth=0.40,
        w_tempo=0.15,
        w_endurance=0.20,
        min_reps=15,
    ),
    load=LoadSpec(
        load_per_rep=0.7,
        # Same reasoning as the streamline: the right tissue, and deliberately
        # not the pitch-derived throw count.
        throws_per_rep=0.0,
        tissue=Tissue.THROWING,
    ),
    tracks_handedness=True,
)


# ---------------------------------------------------------------------------
# The second wave of general work
#
# Every sport in the library draws on the general drills, so a gap here is a
# gap eleven times over. These fill the patterns that were missing rather than
# adding variations of what was already covered: a hip hinge (the whole
# posterior chain had no standing movement), single-leg strength, an
# anti-rotation core drill, balance, and skipping mechanics.
#
# And a skipping rope, which is the one piece of equipment every coach in
# every one of these sports already owns.
# ---------------------------------------------------------------------------

GEN_JUMP_ROPE = DrillSpec(
    key="gen_jump_rope",
    name="Jump Rope",
    sport="general",
    category=Category.CONDITIONING,
    stimulus=Stimulus.ENDURANCE,
    metric=Metric.REPS,
    description=(
        "Small, quick bounces over the rope, staying on the balls of your "
        "feet. Both feet together, elbows in, and let the wrists turn it "
        "rather than the arms."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.55),
    counter=CounterSpec(
        # A little deeper and a little slower than a pogo hop, which is the
        # honest difference between clearing a rope and bouncing on the spot.
        down_threshold=0.88,
        up_threshold=1.03,
        min_rep_ms=220,
        max_rep_ms=1_500,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        # Deliberately identical to pogo hops. See pattern_verified below: to
        # the camera these are the same movement, so paying them differently
        # would only teach an athlete which name to tap.
        xp_per_rep=0.6,
        daily_rep_cap=1_200,
        diminishing_after_reps=400,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        max_reps_per_second=4.5,
        min_reps_per_second=1.10,
        min_reps=30,
        min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on at about hip height, with your whole body in frame. "
        "Stay tall and quiet on your feet."
    ),
    quality=QualitySpec(
        target_rom=0.22,
        consistency_target=0.05,
        consistency_ceiling=0.16,
        tempo_min_ms=220,
        tempo_max_ms=700,
        w_consistency=0.40,
        w_depth=0.10,
        w_tempo=0.25,
        w_endurance=0.25,
        min_reps=30,
    ),
    load=LoadSpec(load_per_rep=0.08, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # The rope is not in the skeleton. A jump over a rope and a jump over
    # nothing are the same jump to one camera, and no future model changes
    # that, because the information is not in the frame. So this is a label
    # for the athlete's own practice, carrying its own cues, and it earns
    # exactly what the movement earns.
    pattern_verified=False,
    tracks_handedness=False,
    sound=JUMP_ROPE_SOUND,
)

#: Sound-first. See DOUBLE_UNDER_SOUND for what the rep is by ear.
GEN_DOUBLE_UNDER = DrillSpec(
    key="gen_double_under",
    name="Double Unders",
    sport="general",
    category=Category.CONDITIONING,
    stimulus=Stimulus.ENDURANCE,
    metric=Metric.REPS,
    description=(
        "The rope goes under twice for every jump. Jump a little higher than "
        "for single unders, stay tall, and let fast wrists do the work. "
        "Counted by the sound of the rope where the phone can hear it; one "
        "rep is one jump."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.55),
    counter=CounterSpec(
        # Above single unders at the top, because the rope needs twice the
        # airtime; the same shallow dip at the bottom. Every double under is
        # therefore also a single-under rep, which is why the two pay the
        # same (see scoring).
        down_threshold=0.87,
        up_threshold=1.09,
        min_rep_ms=380,
        max_rep_ms=2_000,
        rising_completes=True,
    ),
    scoring=ScoringSpec(
        # Identical to single unders and pogo hops, on purpose. Neither the
        # camera nor the ear can confirm the rope went round twice: a high
        # single under looks the same, and a clean double often slaps the
        # floor only once. So the name earns nothing the movement does not.
        xp_per_rep=0.6,
        daily_rep_cap=600,
        diminishing_after_reps=200,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(
        # 380ms is about the quickest a youth double under repeats.
        max_reps_per_second=2.6,
        # Doubles strung together cannot be done slowly; a session far under
        # this rate was single jumps with rests.
        min_reps_per_second=0.60,
        min_reps=15,
        min_duration_ms=15_000,
    ),
    setup_hint=(
        "Phone side-on at hip height, on the floor or a step where it can "
        "hear the rope land. Whole body in frame. Reps count by the sound of "
        "the rope, one per jump."
    ),
    quality=QualitySpec(
        # NOT measured. Scaled from single unders (a 0.23 sweep measures 0.22
        # at the same smoothing) to this drill's 0.32 sweep in
        # calibration.test.mjs; the JS harness could not be run when this was
        # written, so run it and replace this with the measured figure.
        target_rom=0.29,
        consistency_target=0.06,
        consistency_ceiling=0.18,
        tempo_min_ms=380,
        tempo_max_ms=1_000,
        w_consistency=0.40,
        w_depth=0.10,
        w_tempo=0.25,
        w_endurance=0.25,
        min_reps=15,
    ),
    # Higher landings than single unders, and calves and Achilles take them.
    load=LoadSpec(load_per_rep=0.14, throws_per_rep=0.0, tissue=Tissue.LOWER_BODY),
    # Same reason as jump rope: the rope is not in the skeleton, and the ear
    # hears a jump, not how many times the rope went round.
    pattern_verified=False,
    tracks_handedness=False,
    sound=DOUBLE_UNDER_SOUND,
)

GEN_HIP_HINGE = DrillSpec(
    key="gen_hip_hinge",
    name="Hip Hinge",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Push your hips back with a long, flat back and soft knees, until you "
        "feel it behind your thighs. Then stand tall by squeezing, not by "
        "pulling with your back. This is the shape every heavy lift starts in."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=95.0,
        up_threshold=172.0,
        min_rep_ms=900,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.0, daily_rep_cap=300, diminishing_after_reps=120),
    validation=ValidationSpec(max_reps_per_second=1.2, min_reps=5),
    setup_hint="Phone side-on at hip height so it can see your back stay flat.",
    quality=QualitySpec(
        target_rom=77.0,
        consistency_target=8.0,
        consistency_ceiling=26.0,
        tempo_min_ms=900,
        tempo_max_ms=3_500,
        w_consistency=0.25, w_depth=0.40, w_tempo=0.20, w_endurance=0.15,
        min_reps=5,
    ),
    load=LoadSpec(load_per_rep=0.7, tissue=Tissue.LOWER_BODY),
)

GEN_V_UP = DrillSpec(
    key="gen_v_up",
    name="V-Ups",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "Flat on your back, then lift your legs and your chest at the same "
        "time and reach for your toes. Down slowly. Harder than a sit-up "
        "because nothing is anchored."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=60.0,
        up_threshold=160.0,
        min_rep_ms=800,
        max_rep_ms=6_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.4, daily_rep_cap=250, diminishing_after_reps=100),
    validation=ValidationSpec(max_reps_per_second=1.4, min_reps=4),
    setup_hint="Phone side-on at floor level, far enough back to see head and feet.",
    quality=QualitySpec(
        target_rom=100.0,
        consistency_target=10.0,
        consistency_ceiling=30.0,
        tempo_min_ms=800,
        tempo_max_ms=3_000,
        w_consistency=0.25, w_depth=0.40, w_tempo=0.15, w_endurance=0.20,
        min_reps=4,
    ),
    load=LoadSpec(load_per_rep=0.8, tissue=Tissue.CORE),
)

GEN_SPLIT_SQUAT = DrillSpec(
    key="gen_split_squat",
    name="Split Squats",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "One foot forward, one back, and drop straight down so the back knee "
        "goes towards the floor. Most sport happens on one leg at a time, and "
        "this is the drill that trains it."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_hip", "left_knee", "left_ankle"),
        smoothing=0.35,
    ),
    counter=CounterSpec(
        down_threshold=95.0,
        up_threshold=165.0,
        min_rep_ms=900,
        max_rep_ms=8_000,
    ),
    scoring=ScoringSpec(xp_per_rep=1.3, daily_rep_cap=300, diminishing_after_reps=120),
    validation=ValidationSpec(max_reps_per_second=1.2, min_reps=5),
    setup_hint="Phone side-on at hip height, far enough back to see both knees.",
    quality=QualitySpec(
        target_rom=70.0,
        consistency_target=8.0,
        consistency_ceiling=26.0,
        tempo_min_ms=900,
        tempo_max_ms=3_500,
        w_consistency=0.30, w_depth=0.35, w_tempo=0.15, w_endurance=0.20,
        min_reps=5,
    ),
    load=LoadSpec(load_per_rep=0.85, tissue=Tissue.LOWER_BODY),
)

GEN_SHOULDER_TAP = DrillSpec(
    key="gen_shoulder_tap",
    name="Plank Shoulder Taps",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.REPS,
    description=(
        "In a push-up position, tap one hand to the opposite shoulder without "
        "letting your hips swing. The work is in the not-moving."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_wrist",
        reference="right_shoulder",
        smoothing=0.40,
    ),
    counter=CounterSpec(
        down_threshold=-0.30,
        up_threshold=-0.04,
        min_rep_ms=600,
        max_rep_ms=6_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.5, daily_rep_cap=400, diminishing_after_reps=150),
    validation=ValidationSpec(max_reps_per_second=1.6, min_reps=6),
    setup_hint="Phone in front of you at floor level, far enough back to see your hips.",
    quality=QualitySpec(
        target_rom=0.39,
        consistency_target=0.06,
        consistency_ceiling=0.18,
        tempo_min_ms=600,
        tempo_max_ms=2_500,
        w_consistency=0.40, w_depth=0.20, w_tempo=0.15, w_endurance=0.25,
        min_reps=6,
    ),
    load=LoadSpec(load_per_rep=0.35, tissue=Tissue.CORE),
    tracks_handedness=True,
)

GEN_A_SKIP = DrillSpec(
    key="gen_a_skip",
    name="A-Skips",
    sport="general",
    category=Category.SPEED,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "A skip with the knee driving up to hip height and the foot landing "
        "back under you. Not a run and not a march. This is the drill that "
        "teaches the shape sprinting wants."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_knee",
        reference="left_hip",
        smoothing=0.45,
    ),
    counter=CounterSpec(
        down_threshold=-0.30,
        up_threshold=0.15,
        min_rep_ms=300,
        max_rep_ms=2_500,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.4,
        daily_rep_cap=600,
        diminishing_after_reps=250,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(max_reps_per_second=3.2, min_reps=20, min_duration_ms=12_000),
    setup_hint="Phone side-on at hip height. Stay tall and land under yourself.",
    quality=QualitySpec(
        target_rom=0.58,
        consistency_target=0.07,
        consistency_ceiling=0.22,
        tempo_min_ms=300,
        tempo_max_ms=900,
        w_consistency=0.35, w_depth=0.25, w_tempo=0.25, w_endurance=0.15,
        min_reps=20,
    ),
    load=LoadSpec(load_per_rep=0.2, tissue=Tissue.LOWER_BODY),
)

GEN_SUPERMAN = DrillSpec(
    key="gen_superman",
    name="Superman Hold",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Face down, arms and legs lifted off the floor, holding still. The "
        "back of the body, which almost nothing else here trains on its own."
    ),
    signal=SignalSpec(
        kind=SignalKind.JOINT_ANGLE,
        joints=("left_shoulder", "left_hip", "left_knee"),
        smoothing=0.40,
    ),
    counter=CounterSpec(
        down_threshold=150.0,
        up_threshold=200.0,
        min_rep_ms=1_000,
        max_rep_ms=300_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=26.0),
    validation=ValidationSpec(min_reps=0),
    setup_hint="Phone side-on at floor level, far enough back to see hands and feet.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=300_000,
        w_consistency=0.30, w_depth=0.40, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=5.0, tissue=Tissue.CORE),
)

GEN_BEAR_CRAWL_HOLD = DrillSpec(
    key="gen_bear_crawl_hold",
    name="Bear Crawl Hold",
    sport="general",
    category=Category.STRENGTH,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "On hands and toes with your knees hovering an inch off the floor, "
        "back flat. Hold it. Everything switches on and nothing moves."
    ),
    signal=SignalSpec(kind=SignalKind.BODY_HEIGHT, smoothing=0.45),
    counter=CounterSpec(
        down_threshold=0.10,
        up_threshold=0.62,
        min_rep_ms=1_000,
        max_rep_ms=240_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=30.0),
    validation=ValidationSpec(min_reps=0),
    setup_hint="Phone side-on at floor level so it can see your knees hovering.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=240_000,
        w_consistency=0.35, w_depth=0.35, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=6.5, tissue=Tissue.WHOLE_BODY),
)

GEN_SINGLE_LEG_BALANCE = DrillSpec(
    key="gen_single_leg_balance",
    name="Single-Leg Balance",
    sport="general",
    category=Category.AGILITY,
    stimulus=Stimulus.STRENGTH,
    metric=Metric.HOLD_SECONDS,
    description=(
        "Stand on one leg and stay still. Boring, and one of the few things "
        "here with real evidence behind it for keeping ankles and knees out "
        "of trouble."
    ),
    signal=SignalSpec(
        kind=SignalKind.RELATIVE_HEIGHT,
        landmark="left_ankle",
        reference="right_ankle",
        smoothing=0.45,
    ),
    counter=CounterSpec(
        down_threshold=-0.60,
        up_threshold=0.60,
        min_rep_ms=1_000,
        max_rep_ms=180_000,
    ),
    scoring=ScoringSpec(xp_per_rep=0.0, xp_per_minute=18.0),
    validation=ValidationSpec(min_reps=0),
    setup_hint="Phone facing you at hip height, whole body in frame.",
    quality=QualitySpec(
        target_rom=1.0,
        tempo_min_ms=1_000,
        tempo_max_ms=180_000,
        w_consistency=0.45, w_depth=0.25, w_tempo=0.0, w_endurance=0.30,
    ),
    load=LoadSpec(load_per_rep=0.0, load_per_minute=2.5, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)


SOC_KEEPER_SET = DrillSpec(
    key="soc_keeper_set",
    name="Keeper Set Positions",
    sport="soccer",
    category=Category.SPEED,
    stimulus=Stimulus.SKILL,
    metric=Metric.REPS,
    description=(
        "The app calls a spot, high, hip or low, either side, and you drive "
        "both hands and your lead foot to it, then reset. There is no ball and "
        "no striker: this trains the path to the spot, not reading a shot, and "
        "it is not a save percentage. Reaching with one arm does not count, "
        "because the app measures your hands together."
    ),
    signal=SignalSpec(kind=SignalKind.SAVE_REACH, smoothing=0.55),
    counter=CounterSpec(
        down_threshold=0.70,
        up_threshold=0.95,
        min_rep_ms=320,
        max_rep_ms=2_200,
        rising_completes=True,
    ),
    cues=CueSpec(
        # Same omission as the lacrosse goalie for the same reason: a ball
        # straight at the keeper needs the hands to come forward, and forward
        # is the direction one phone camera reads worst. Still observable,
        # never asked for.
        zones=(
            "high_left", "high_right",
            "mid_left", "mid_right",
            "low_left", "low_right", "low_centre",
        ),
        lead_in_ms=4_000,
        period_ms=2_400,
        show_ms=900,
        quick_ms=700,
        late_ms=1_600,
    ),
    scoring=ScoringSpec(xp_per_rep=1.5, daily_rep_cap=200, diminishing_after_reps=80),
    validation=ValidationSpec(
        max_reps_per_second=1.5,
        min_reps_per_second=0.05,
        min_reps=10,
        min_duration_ms=40_000,
    ),
    tracks_handedness=True,
    setup_hint=(
        "Stand in your stance in the goal or against a wall, phone straight in "
        "front of you at hip height, far enough back that your whole body and "
        "both hands stay in frame. Face the phone square: turned sideways it "
        "cannot tell your left from your right. Wait for the first call."
    ),
    quality=QualitySpec(
        target_rom=0.75,
        consistency_target=0.16,
        tempo_min_ms=320,
        tempo_max_ms=1_600,
        w_consistency=0.30,
        w_depth=0.30,
        w_tempo=0.25,
        w_endurance=0.15,
        min_reps=12,
    ),
    load=LoadSpec(load_per_rep=0.9, throws_per_rep=0.0, tissue=Tissue.WHOLE_BODY),
)

SOC_STEP_OVER = DrillSpec(
    key="soc_step_over",
    name="Step-Overs",
    sport="soccer",
    category=Category.SKILL,
    stimulus=Stimulus.QUICKNESS,
    metric=Metric.REPS,
    description=(
        "Feet circling over the top of the ball, one then the other, staying "
        "on your toes. The move is sold with the shoulders, but it is bought "
        "with the feet, and the feet are the half you can practise alone."
    ),
    signal=SignalSpec(kind=SignalKind.STANCE_WIDTH, smoothing=0.45),
    counter=CounterSpec(
        # The one signal here that goes negative when the feet cross, which is
        # exactly what a step-over is. The shuffles sit entirely in the
        # positive band and never come near this one.
        down_threshold=-0.20,
        up_threshold=1.45,
        min_rep_ms=280,
        max_rep_ms=2_500,
    ),
    scoring=ScoringSpec(
        xp_per_rep=0.8,
        daily_rep_cap=500,
        diminishing_after_reps=200,
        diminishing_rate=0.35,
    ),
    validation=ValidationSpec(max_reps_per_second=3.0, min_reps=15, min_duration_ms=12_000),
    setup_hint=(
        "Phone facing you at hip height, far enough back to see both feet. "
        "Face it square so it can tell your feet apart."
    ),
    quality=QualitySpec(
        target_rom=1.98,
        consistency_target=0.26,
        consistency_ceiling=0.60,
        tempo_min_ms=280,
        tempo_max_ms=1_000,
        w_consistency=0.35, w_depth=0.25, w_tempo=0.25, w_endurance=0.15,
        min_reps=15,
    ),
    load=LoadSpec(load_per_rep=0.15, tissue=Tissue.LOWER_BODY),
    tracks_handedness=True,
)


ALL_DRILLS: tuple[DrillSpec, ...] = (
    SOC_KEEPER_SET,
    SOC_STEP_OVER,
    SB_SLAP_FOOTWORK,
    SB_LEAP_DRAG,
    VB_SHUFFLE,
    VB_READY_HOLD,
    HOC_CROSSOVER,
    SWM_WALL_SLIDE,
    CHR_TOE_TOUCH,
    CHR_MOTIONS,
    DNC_STRADDLE_JUMP,
    DNC_KICK,
    GYM_STRADDLE_JUMP,
    GYM_LEG_RAISE,
    GEN_ARM_DRIVE,
    GEN_WALL_DRIVE,
    FB_STANCE_HOLD,
    GEN_JUMP_ROPE,
    GEN_DOUBLE_UNDER,
    GEN_HIP_HINGE,
    GEN_V_UP,
    GEN_SPLIT_SQUAT,
    GEN_SHOULDER_TAP,
    GEN_A_SKIP,
    GEN_SUPERMAN,
    GEN_BEAR_CRAWL_HOLD,
    GEN_SINGLE_LEG_BALANCE,

    SOC_JUGGLE,
    SOC_JUGGLE_WEAK,
    SOC_JUGGLE_ALT,
    SOC_THIGH,
    SOC_WALL_PASS,
    SOC_TOE_TAPS,
    SOC_SHUFFLE,
    BKB_DRIBBLE,
    BKB_CROSSOVER,
    BKB_BETWEEN_LEGS,
    BKB_POUND_WEAK,
    BKB_POUND_LOW,
    BKB_WALL_PASS,
    BKB_STANCE,
    BKB_SLIDE,
    BKB_FORM_SHOT,
    VB_SET,
    VB_PASS,
    VB_SET_WALL,
    VB_SERVE,
    VB_ARM_SWING,
    VB_APPROACH,
    VB_BLOCK_JUMP,
    BB_WALL_THROW,
    BB_LONG_TOSS,
    BB_QUICK_HANDS,
    BB_TEE_SWING,
    BB_FIELDING,
    BB_CATCHER_STANCE,
    SB_WINDMILL,
    TEN_WALL_RALLY,
    TEN_ALTERNATE,
    TEN_ONE_WING,
    TEN_VOLLEY,
    TEN_RACKET_BOUNCE,
    TEN_SERVE,
    TEN_SPLIT_STEP,
    TEN_RECOVERY,
    HOC_STICKHANDLE,
    HOC_WIDE_HANDLES,
    HOC_SHOT,
    HOC_BUTTERFLY,
    HOC_SHUFFLE,
    HOC_STANCE,
    FB_QUICK_RELEASE,
    FB_WALL_THROW,
    FB_DEEP_BALL,
    FB_KICK,
    FB_SHUFFLE,
    RUG_QUICK_HANDS,
    RUG_WALL_PASS,
    RUG_SPIN_PASS,
    SWM_STREAMLINE,
    SWM_PULL,
    GEN_LUNGE,
    GEN_GLUTE_BRIDGE,
    GEN_MOUNTAIN_CLIMBER,
    GEN_TUCK_JUMP,
    GEN_DEAD_BUG,
    GEN_WALL_SIT,
    GEN_HOLLOW_HOLD,
    GEN_SIDE_PLANK,
    GEN_BUTT_KICK,
    GEN_KNEE_DRIVE_HOLD,
    GEN_POGO,
    GEN_SKATER_BOUND,
    GEN_CALF_RAISE,
    GEN_HANDSTAND_HOLD,
    GEN_DEAD_HANG,
    WALL_BALL,
    # Ground balls sat ninth, behind eight wall-ball variants that are all the
    # same movement with a different hand order. A lacrosse player opening the
    # picker scrolled past every one of them to reach the skill that decides
    # most youth games. Order here is the order they see.
    GROUND_BALL,
    EVERYDAY_GROUND_BALLS,
    SHOOTING,
    QUICK_STICK,
    WALL_BALL_STRONG,
    WALL_BALL_OFFHAND,
    WALL_BALL_ONE_HAND,
    WALL_BALL_CROSS,
    WALL_BALL_BTB,
    WALL_BALL_SPLIT,
    FACEOFF_CLAMP,
    GOALIE_SAVES,
    PUSH_UP,
    SQUAT,
    SIT_UP,
    PULL_UP,
    JUMPING_JACK,
    HIGH_KNEES,
    BURPEE,
    SQUAT_JUMP,
    LATERAL_BOUND,
    PLANK,
)

DRILLS_BY_KEY: dict[str, DrillSpec] = {d.key: d for d in ALL_DRILLS}


#: Drills belonging to no sport in particular. Every program gets these: a
#: squat is a squat whatever the athlete plays.
GENERAL = "general"


#: What a team's players see on day one, before any coach has picked: a short
#: starter list rather than the sport's whole shelf. Everything else on the
#: program list -- jump rope, the conditioning work, the wall-ball variants --
#: is there for a coach or director to switch on for a team. Chosen by the
#: club (2026-10): the everyday ground-ball routine, wall ball with each hand
#: on top, and shooting. A sport not listed here keeps the old behaviour and
#: offers its whole program list until a coach picks.
STARTER_DRILLS: dict[str, tuple[str, ...]] = {
    "lacrosse": (
        "lax_ground_ball_everyday",
        "lax_wall_ball_strong",
        "lax_wall_ball_offhand",
        "lax_shooting",
    ),
}


def starter_for(sport: str | None) -> tuple[str, ...] | None:
    """The drill keys a team in this sport starts with, or None to start with
    everything the program offers."""
    return STARTER_DRILLS.get(sport or "")


def for_sport(sport: str | None) -> tuple[DrillSpec, ...]:
    """The drills a program of this sport should actually be offered.

    Its own sport's work, the work of any sport it shares drills with, and the
    general conditioning everyone does. Nothing else: a lacrosse player has no
    use for soccer juggling, and a list of eighty-nine drills where fifty-three
    belong to other sports is a list nobody reads to the bottom of.

    The sport's own work comes first and the general conditioning after it.
    A lacrosse player opening "Pick a drill" should land on wall ball and
    ground balls, not on glute bridges -- the catalog's own order puts the
    general drills first, which is the wrong end for the person choosing.

    An unknown or missing sport gets the general drills alone rather than the
    whole catalog -- showing everything is what this function exists to stop,
    and it should not be the fallback for the case where we know least.
    """
    if not sport:
        return tuple(d for d in ALL_DRILLS if d.sport == GENERAL)
    own = drill_sports(sport)
    return (
        tuple(d for d in ALL_DRILLS if d.sport in own)
        + tuple(d for d in ALL_DRILLS if d.sport == GENERAL)
    )


def get_drill(key: str) -> DrillSpec:
    """Look up a drill, raising a clear error for an unknown key."""
    try:
        return DRILLS_BY_KEY[key]
    except KeyError:
        raise KeyError(
            f"unknown drill {key!r}; known drills: {sorted(DRILLS_BY_KEY)}"
        ) from None
