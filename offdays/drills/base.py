"""Declarative drill specifications.

The whole point of this module is that adding a new exercise is a *data* change,
not a code change. A drill declares:

  * which one-dimensional signal to derive from the pose landmarks,
  * the hysteresis thresholds that turn that signal into rep counts,
  * how the rep is scored,
  * what makes a submitted session plausible.

The same spec is consumed twice: the browser uses it to count reps on-device,
and the server uses it to re-validate whatever the browser claims. Both read the
identical JSON, so the two can never drift apart.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Metric(str, Enum):
    """What the drill fundamentally measures."""

    REPS = "reps"          # wall ball, push-ups, squats
    HOLD_SECONDS = "hold"  # plank, wall sit
    DURATION = "duration"  # jog, jump rope -- time under work


class Category(str, Enum):
    SKILL = "skill"
    STRENGTH = "strength"
    SPEED = "speed"
    AGILITY = "agility"
    CONDITIONING = "conditioning"


class Stimulus(str, Enum):
    """What a drill actually develops, as opposed to what it looks like.

    `Category` exists and is not this. It groups drills the way a menu does --
    a burpee is filed under conditioning, a lateral bound under agility, a
    squat jump under speed -- which is fine for a screen and useless for the
    one question a coach actually needs answered: **is this athlete doing
    anything that makes them more explosive?**

    Asking that with `Category` gave the wrong answer. Ten position plans
    across seven sports turned out to contain no power or quickness work at
    all -- a baseball pitcher, a cheer base, a rugby prop, a ballet dancer --
    and nothing in the codebase could see it, because every one of those plans
    was full of drills that a category listing makes look varied.

    Kept deliberately coarse. Five values that a coach would recognise, and no
    field with a default: a new drill has to say which of these it is, so the
    guard can never be quietly bypassed by omission.
    """

    #: Move something as fast as you can, once. Jumps, bounds, throws for
    #: distance -- the quality with the shortest useful set and the longest
    #: rest.
    POWER = "power"

    #: Move the feet often and change direction. Slides, shuffles, high knees,
    #: reactive hops. Not the same as power and trained differently.
    QUICKNESS = "quickness"

    #: Move something heavy, or hold a position against gravity. Includes every
    #: isometric hold in the catalogue.
    STRENGTH = "strength"

    #: Keep going. Conditioning staples whose point is the duration rather than
    #: any single rep.
    ENDURANCE = "endurance"

    #: Do the thing the sport is made of. Every ball, stick and throwing drill
    #: is here regardless of how fast it is done -- a quick release is a skill
    #: drill with a speed check on it, not a quickness drill.
    SKILL = "skill"


#: The two that answer "is this athlete getting more explosive". Named once
#: here so the position guard, the drill catalogue and the coach-facing
#: summaries cannot drift apart on what counts.
EXPLOSIVE: frozenset[Stimulus] = frozenset({Stimulus.POWER, Stimulus.QUICKNESS})


class SignalKind(str, Enum):
    """How to collapse 33 pose landmarks into one number per frame."""

    # Interior angle at `joints[1]`, formed by joints[0]-joints[1]-joints[2].
    # Degrees. Used for push-ups (elbow), squats (knee), etc.
    JOINT_ANGLE = "joint_angle"

    # Vertical offset of `landmark` above `reference`, normalized by torso
    # length so it is scale- and distance-invariant. Positive means higher.
    RELATIVE_HEIGHT = "relative_height"

    # Signed vertical position of the athlete's hip midpoint, normalized by
    # torso length. Used for jumps and general body-height drills.
    BODY_HEIGHT = "body_height"

    # Interior elbow angle of whichever arm is actually shooting, picked per
    # frame as the one whose wrist is higher.
    #
    # A plain `joint_angle` names one side in the spec, and the mirror fallback
    # only swaps when the named side is out of frame -- so a left-handed shooter
    # with both arms visible would be measured on the arm that is not shooting.
    # Handedness cannot live in the spec either, because the spec is one record
    # shared by every athlete. Picking the arm from the frame is the only
    # version of this that works for a lefty.
    SHOOTING_ARM = "shooting_arm"

    # Signed distance from the left ankle to the right ankle, projected onto
    # the shoulder axis, in torso lengths. The first horizontal measurement in
    # the library -- everything else here is vertical or angular, which is why
    # a defensive slide, the most common footwork in several sports, had no
    # drill anywhere.
    #
    # Signed rather than absolute, and that sign is the interesting part. A
    # shuffle keeps the feet apart and the value stays comfortably positive; the
    # moment the feet cross, the ankles swap sides of the axis and it goes
    # negative. Crossing your feet is the one thing every defensive coach spends
    # the season shouting about, and this is the only signal here that can see
    # it happen.
    STANCE_WIDTH = "stance_width"

    # Distance of the leading hand from the chest, in torso lengths. Purpose-
    # built for cued drills, where the athlete is sent to a different place
    # every rep: a height signal rises for a high save and falls for a low one,
    # so no single threshold pair can count both. What every save has in common
    # is that the hands leave the ready position and come back, and that is an
    # oscillation in *reach* regardless of which way they went.
    SAVE_REACH = "save_reach"

    # Signed lateral offset of the hands from the middle of the chest,
    # projected onto the shoulder axis, in torso lengths. Positive is towards
    # the athlete's own right.
    #
    # The horizontal companion to `save_reach`: reach asks how far the hands
    # went from the body, sweep asks which *side* of it they went to. Hockey is
    # the sport that needs it, because everything a stick does off the ice --
    # stickhandling, a wrist shot, a saucer pass -- is the hands crossing the
    # body from one side to the other, and no vertical or angular measurement
    # sees any of it.
    #
    # Read from the MIDPOINT of the two wrists and null unless both are
    # visible, for the same reason `save_reach` is: a stick is held in two
    # hands, and a signal taken from the further wrist would pay one-handed
    # flailing at full rate.
    #
    # The sign does structural work rather than decorative work. A rep arms on
    # one side of the body and fires on the other, so a sweep that never leaves
    # the forehand side does not count at all -- the drill cannot be satisfied
    # one-handed, and nothing has to detect that and argue about it.
    HAND_SWEEP = "hand_sweep"

    # Purpose-built lacrosse wall-ball cycle detector. Tracks the top hand on
    # the stick through cock -> release -> catch. Needs bespoke logic because
    # a single threshold crossing cannot distinguish a throw from a catch.
    WALL_BALL_CYCLE = "wall_ball_cycle"

    # How much the athlete is moving, frame to frame: hips across the frame
    # plus hands up and down, in torso lengths per second, averaged over the
    # last second. For timed movement drills (metric HOLD_SECONDS) the clock
    # runs while this sits inside the counter's band -- i.e. while they are
    # actually working -- and stops while they stand still.
    #
    # Built for a ground-ball drill whose touches are wrist and stick work the
    # camera cannot see on the body (measured on reference footage: the stick
    # head was at the ball for 6-8 touches in a span where the hands dipped
    # twice). What one camera CAN see honestly is the footwork around them.
    FOOTWORK_MOTION = "footwork_motion"


# MediaPipe Pose landmark names, indexed as the model emits them. Kept here so
# drill specs reference readable names and the client maps them to indices.
LANDMARKS = (
    "nose", "left_eye_inner", "left_eye", "left_eye_outer", "right_eye_inner",
    "right_eye", "right_eye_outer", "left_ear", "right_ear", "mouth_left",
    "mouth_right", "left_shoulder", "right_shoulder", "left_elbow",
    "right_elbow", "left_wrist", "right_wrist", "left_pinky", "right_pinky",
    "left_index", "right_index", "left_thumb", "right_thumb", "left_hip",
    "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
    "left_heel", "right_heel", "left_foot_index", "right_foot_index",
)


@dataclass(frozen=True)
class SignalSpec:
    kind: SignalKind
    joints: tuple[str, ...] = ()
    landmark: str | None = None
    reference: str | None = None

    # Exponential smoothing applied to the raw signal before thresholding.
    # Pose landmarks are jittery; without this every drill double-counts.
    smoothing: float = 0.35

    def __post_init__(self) -> None:
        if self.kind is SignalKind.JOINT_ANGLE and len(self.joints) != 3:
            raise ValueError(
                f"joint_angle needs exactly 3 joints, got {len(self.joints)}"
            )
        if self.kind is SignalKind.RELATIVE_HEIGHT and not (
            self.landmark and self.reference
        ):
            raise ValueError("relative_height needs both landmark and reference")
        for name in (*self.joints, self.landmark, self.reference):
            if name is not None and name not in LANDMARKS:
                raise ValueError(f"unknown pose landmark: {name!r}")


@dataclass(frozen=True)
class CounterSpec:
    """Turns the signal into reps via a two-threshold state machine.

    Hysteresis (two thresholds rather than one) is what stops a signal hovering
    at the boundary from spraying dozens of phantom reps.
    """

    # The signal must fall to/below this to arm a rep...
    down_threshold: float
    # ...and then rise to/above this to complete it.
    up_threshold: float

    # Refractory period. Nobody does a legitimate push-up in 250ms.
    min_rep_ms: int = 400

    # A rep taking longer than this is a pause, not a rep, and resets state.
    max_rep_ms: int = 10_000

    # True when the signal *rises* to complete a rep (push-up: elbow angle
    # bottoms out, then extends). False inverts the machine.
    rising_completes: bool = True

    # True when BOTH ends of the swing are a rep. A lateral bound lands on the
    # right leg, then on the left: the ankle-against-ankle signal goes to one
    # end and then the other, and each end is a landing. The default machine
    # needs a full there-and-back to fire once, so it counted one rep per pair
    # of landings -- exactly half, on every real clip it was tried on.
    counts_both_ways: bool = False

    def __post_init__(self) -> None:
        if self.down_threshold >= self.up_threshold:
            raise ValueError(
                "down_threshold must be below up_threshold for hysteresis to "
                f"work (got {self.down_threshold} >= {self.up_threshold})"
            )
        if self.min_rep_ms >= self.max_rep_ms:
            raise ValueError("min_rep_ms must be below max_rep_ms")


@dataclass(frozen=True)
class ScoringSpec:
    xp_per_rep: float = 1.0
    xp_per_minute: float = 0.0

    # Per-drill share of the global daily cap, so one drill cannot eat an
    # athlete's whole day.
    daily_rep_cap: int = 1_000

    # Reps beyond this in a single session earn XP at a reduced rate. Rewards
    # showing up daily over one heroic Sunday.
    diminishing_after_reps: int = 300
    diminishing_rate: float = 0.35

    # Drills that are the same work under different names share one day's rep
    # budget. Without this a wall-ball cap is a wall-ball-variant cap, and an
    # athlete working through seven variants banks seven caps. The pool's
    # budget is the largest daily_rep_cap among its members; each member's own
    # cap still applies on top. None means the drill is its own pool.
    cap_pool: str | None = None

    # When set, the day's rep budget for this drill is this many minutes of
    # work at an age-appropriate pace (scoring.REPS_PER_MINUTE_BY_AGE) rather
    # than daily_rep_cap, which then acts only as the ceiling for the oldest
    # athletes. Set by the club for the two handed wall-ball drills: about
    # five minutes a day on each hand is what counts; the rest is practice.
    daily_cap_minutes: float | None = None

    # When set, the day's rep budget is read straight off this age table:
    # ((max_age, cap), ...) in ascending age, the last row applying to anyone
    # older. For work where every rep is a maximal effort and the right
    # number is a count, not a pace -- a shot is a pitch-shaped throw, and
    # youth throwing guidance is written as shots per day by age. An unknown
    # or estimated age takes the 11-12 row, as for the minute budgets. Never
    # above daily_rep_cap, which stays the ceiling for the oldest athletes.
    daily_cap_by_age: tuple[tuple[int, int], ...] | None = None

    def __post_init__(self) -> None:
        if self.daily_cap_minutes is not None and self.daily_cap_by_age is not None:
            raise ValueError("a drill is budgeted in minutes or by an age table, not both")
        if self.daily_cap_by_age is not None:
            ages = [a for a, _ in self.daily_cap_by_age]
            if not self.daily_cap_by_age or ages != sorted(ages) or len(set(ages)) != len(ages):
                raise ValueError("daily_cap_by_age must be ((max_age, cap), ...) in ascending age")
            if any(cap <= 0 or cap > self.daily_rep_cap for _, cap in self.daily_cap_by_age):
                raise ValueError("every age cap must be positive and within daily_rep_cap")


class Tissue(str, Enum):
    """What a drill mostly stresses.

    Overuse is tissue-specific: a week of heavy throwing and a week of heavy
    squatting are both "high load" and injure completely different things, so
    an advisory that cannot tell them apart is not much use to a coach.
    """

    THROWING = "throwing"       # shoulder / elbow -- the lacrosse risk axis
    LOWER_BODY = "lower_body"   # knees, ankles, hips
    UPPER_BODY = "upper_body"
    WHOLE_BODY = "whole_body"
    CORE = "core"


@dataclass(frozen=True)
class LoadSpec:
    """How much physical load one rep of this drill represents.

    Units are arbitrary and only meaningful relative to each other: 1.0 is
    roughly "one moderate bodyweight rep". They exist so that 200 wall balls
    and 200 burpees do not read as the same week's work, which is exactly the
    mistake a rep count makes.

    These are reasoned estimates, not measured values. Nothing here is a
    substitute for a clinician, and the advisories built on them are worded as
    prompts to a coach rather than diagnoses.
    """

    load_per_rep: float = 1.0
    load_per_minute: float = 0.0

    # Throws are counted separately from general load. Youth baseball has
    # decades of evidence behind pitch counts; lacrosse has the same repetitive
    # overhead motion and nobody counting it.
    throws_per_rep: float = 0.0

    tissue: Tissue = Tissue.WHOLE_BODY

    def __post_init__(self) -> None:
        if self.load_per_rep < 0 or self.load_per_minute < 0:
            raise ValueError("load values cannot be negative")
        if self.throws_per_rep < 0:
            raise ValueError("throws_per_rep cannot be negative")


@dataclass(frozen=True)
class QualitySpec:
    """What a *well executed* rep of this drill looks like.

    Counting reps is the easy half of the pose data. This is the half a coach
    cannot get from a stopwatch: whether the reps were any good, whether they
    stayed good, and whether the weak side looks like the strong one.

    Every threshold is expressed in the same units as the drill's signal, so a
    degree-based drill and a torso-normalized one both work without special
    cases.
    """

    # Range of motion a fully-executed rep produces. A half rep reads as a
    # fraction of this.
    target_rom: float

    # Rep-to-rep variability of that range. Below `consistency_target` the
    # movement is repeatable; at or above `consistency_ceiling` it is erratic.
    # Between them the score slides linearly.
    consistency_target: float = 0.14
    consistency_ceiling: float = 0.45

    # Controlled tempo band, in milliseconds per rep.
    tempo_min_ms: int = 500
    tempo_max_ms: int = 3_000

    # Component weights. Validated to sum to 1 so a drill cannot silently
    # under- or over-count part of its own score.
    w_consistency: float = 0.35
    w_depth: float = 0.35
    w_tempo: float = 0.10
    w_endurance: float = 0.20

    # Below this many reps there is not enough signal to say anything
    # trustworthy, and a confident-looking score from six reps is worse than
    # no score at all.
    min_reps: int = 8

    def __post_init__(self) -> None:
        if self.target_rom <= 0:
            raise ValueError("target_rom must be positive")
        if self.consistency_target >= self.consistency_ceiling:
            raise ValueError("consistency_target must be below consistency_ceiling")
        if self.tempo_min_ms >= self.tempo_max_ms:
            raise ValueError("tempo_min_ms must be below tempo_max_ms")
        total = self.w_consistency + self.w_depth + self.w_tempo + self.w_endurance
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"quality weights must sum to 1.0, got {total}")


@dataclass(frozen=True)
class ValidationSpec:
    """Plausibility envelope, enforced server-side."""

    # Reps per second. A wall-ball rep faster than ~3/s is not physically
    # possible with a real ball and stick.
    max_reps_per_second: float = 3.0
    min_reps_per_second: float = 0.02

    min_reps: int = 5
    min_duration_ms: int = 10_000


@dataclass(frozen=True)
class BallSpec:
    """What the ball has to do for this drill to count a rep.

    Ball drills are the one place in the catalog where the athlete can be
    doing the movement perfectly and the app should still refuse to count:
    juggling with no ball is not juggling. So `required` is the important
    field, and it is enforced rather than advisory -- a drill that quietly
    degraded to pose-only would report "42 juggles" for a kid standing still,
    which is worse than having no feature at all.
    """

    #: What the ball is for on this drill.
    #:
    #: 'count'   -- the ball *is* the rep. Juggling with no ball is not
    #:              juggling, so these refuse below the quality floor.
    #: 'confirm' -- the body still counts the reps and the ball corroborates.
    #:              For a drill whose pose signal already works, replacing the
    #:              counter would break every existing athlete's history for no
    #:              gain; the ball's job there is to catch the one thing pose
    #:              cannot see, which is that there was no ball.
    mode: str = "count"
    #: A rep is impossible without seeing the ball. Never true in confirm mode.
    required: bool = True
    #: Which contacts count. 'body' for juggling, 'ground' for dribbling.
    contact: str = "body"
    #: Landmarks that count as having touched it, nearest wins.
    parts: tuple[str, ...] = ()
    #: Refractory window, so one strike is not read as three.
    min_gap_ms: int = 180
    #: Outgoing speed, in frame-heights per second, below which it is a wobble.
    min_speed: float = 0.25
    #: Whether the contacting landmark's side is worth recording.
    attribute_side: bool = False
    #: Share of frames that must have a real detection behind them. Below
    #: this the session is held for review rather than counted.
    min_track_quality: float = 0.35
    #: Where the hands have to be for a contact to count.
    #:
    #: 'any'             -- no requirement.
    #: 'above_shoulders' -- both wrists above the shoulder line, which is a
    #:                      volleyball set and not a forearm pass.
    #: 'below_shoulders' -- both wrists below it, which is a forearm pass and
    #:                      not a set.
    #:
    #: Volleyball's three basic skills contact the ball in three different
    #: places, and this is what makes two of them tellable apart. Without it a
    #: set and a pass are the same event to the detector -- the wrist is the
    #: nearest listed part either way -- and the catalogue would be paying for
    #: a name again.
    hands: str = "any"

    #: What the hands are required to do across contacts.
    #:
    #: 'any'         -- no requirement. A plain dribble is a plain dribble.
    #: 'alternating' -- the ball has to keep changing hands, which is what
    #:                  makes a crossover a crossover.
    #: 'same_hand'   -- the ball has to stay on one hand, which is what makes
    #:                  a weak-hand pound worth doing.
    #:
    #: This exists so basketball does not repeat the wall-ball mistake. Paying
    #: more for a fancier pattern is only honest when the app can check the
    #: pattern, and hand attribution is the one thing here it genuinely sees --
    #: so the drills that ask something checkable of the hands can earn more,
    #: and the ones that do not are marked `pattern_verified=False` and paid the
    #: plain rate.
    alternation: str = "any"

    #: Which detector finds it.
    #:
    #: 'model'  -- the general object detector's "sports ball" class, which
    #:             knows basketballs and tennis balls.
    #: 'vision' -- the purpose-built colour-and-size detector, for balls the
    #:             general model does not know. Cheaper, runs every frame, and
    #:             uses the athlete's own torso to know how big the ball
    #:             should be -- which the general model cannot do.
    detector: str = "model"
    #: Colour presets to try, best guess first, when the athlete has not
    #: calibrated. Only meaningful for the vision detector.
    #:
    #: A tuple rather than one name because most balls come in one colour and
    #: a lacrosse ball does not: white is still the common case, but yellow and
    #: neon lime are ordinary now, and which one an athlete owns is whatever
    #: their club bought. Naming only white meant a child with a lime ball got
    #: a drill that never corroborated a single rep and no explanation why.
    #:
    #: The client tries each over the opening seconds and locks the winner --
    #: trying all of them on every frame would multiply the cost of the most
    #: expensive stage in the pipeline, and a ball does not change colour
    #: mid-session.
    colours: tuple[str, ...] = ("white",)
    #: Regulated diameter in centimetres. With the athlete's torso in the same
    #: frame this makes the ball's size in pixels a computed quantity rather
    #: than a guess, which is the single strongest filter the vision detector
    #: has and the one a general model cannot use at all.
    diameter_cm: float = 6.35

    def __post_init__(self) -> None:
        if self.alternation not in ("any", "alternating", "same_hand"):
            raise ValueError(f"unknown alternation rule: {self.alternation!r}")
        if self.hands not in ("any", "above_shoulders", "below_shoulders"):
            raise ValueError(f"unknown hands rule: {self.hands!r}")
        if self.alternation != "any" and not self.attribute_side:
            raise ValueError(
                "an alternation rule needs attribute_side, or there are no "
                "hands to check it against"
            )

    @property
    def counts(self) -> bool:
        return self.mode == "count"

    @property
    def confirms(self) -> bool:
        return self.mode == "confirm"

    @property
    def colour(self) -> str:
        """The best guess, which is what a single-colour ball has anyway."""
        return self.colours[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "required": self.required,
            "contact": self.contact,
            "parts": list(self.parts),
            "min_gap_ms": self.min_gap_ms,
            "min_speed": self.min_speed,
            "attribute_side": self.attribute_side,
            "min_track_quality": self.min_track_quality,
            "detector": self.detector,
            "colour": self.colour,
            "colours": list(self.colours),
            "diameter_cm": self.diameter_cm,
            "alternation": self.alternation,
            "hands": self.hands,
        }


@dataclass(frozen=True)
class SoundSpec:
    """Count this drill's reps from the sound of the ball, where there is one.

    Wall ball is the case this exists for. On real footage the pose counter
    got 0 of 16 and 3 of 15 on clips a person could count at a glance, because
    the stick hand was hidden or the releases were lower than a textbook
    throw; the rebounder's thump was on every rep and nothing else was close.
    The browser does the listening, on the phone, and sends only the times it
    heard -- see `web/static/sound.js`. Pose keeps running alongside for which
    hand was on top, and takes over if the microphone is refused.

    Other sports use it where one sharp sound is one rep -- a rope on the
    ground, a basketball on the floor, a ball on a wall or on strings. See the
    "Sound beyond lacrosse" block in `catalog.py` for which drills qualify and,
    as importantly, which do not.
    """

    #: A new cycle is not opened by a sound sooner than this after the last
    #: one, until the athlete's own rhythm has been measured. The floor that
    #: keeps a catch from counting as a second rep in the opening seconds.
    #:
    #: It is also the shortest gap the beat tracker will ever accept between
    #: two reps, for the whole session, so it must sit below the quickest
    #: honest cycle of the drill -- not just its typical one.
    min_cycle_ms: int = 700

    #: Where each sound rep's hand comes from. The ear hears *when*, never
    #: *which hand*, so this has to be borrowed from something that can see:
    #:
    #: 'wall_ball' -- the pose's top-hand reading (`wallBallSignal` in
    #:                counter.js): the highest top hand in the throw window
    #:                before the impact. The default, and correct only for a
    #:                two-handed stick, which is what that signal was written
    #:                for. On a dribble, a racket or a glove it would credit
    #:                whichever wrist happened to be higher -- a confident
    #:                answer to a question the drill never asked.
    #: 'ball'      -- the side the ball tracker attributed to its nearest
    #:                contact, on drills that track the ball with
    #:                `attribute_side`. 'none' where the tracker saw nothing.
    #: 'none'      -- every rep is hand 'none'. Honest wherever the side does
    #:                not matter or nothing can see it.
    hand_from: str = "wall_ball"

    #: Whether catch-to-next-throw ("release time") means anything on this
    #: drill. The phone offers a release for every heard rep that had a softer
    #: sound before it; only where that softer sound is a *catch* the athlete
    #: then throws from is it the time they held the ball. On a racket it is
    #: the racket hit, on a glove drill the pop can be louder than the wall and
    #: take the rep's place, and a dribble or a rope has no catch at all -- so
    #: the server ignores release there rather than coach a number that is not
    #: what it says. Lacrosse wall ball only, until another drill has real
    #: recordings to prove it.
    measures_release: bool = False

    def __post_init__(self) -> None:
        if self.min_cycle_ms <= 0:
            raise ValueError("min_cycle_ms must be positive")
        if self.hand_from not in SOUND_HAND_SOURCES:
            raise ValueError(f"unknown sound hand source: {self.hand_from!r}")

    def to_dict(self) -> dict[str, Any]:
        return {"min_cycle_ms": self.min_cycle_ms, "hand_from": self.hand_from,
                "measures_release": self.measures_release}


#: Where a sound-counted rep may take its hand from. See SoundSpec.hand_from.
SOUND_HAND_SOURCES = ("wall_ball", "ball", "none")


@dataclass(frozen=True)
class ShotSpec:
    """A shooting drill that gives each shot an approximate speed.

    Speed is the flight: the release, heard as the stick swings through (or
    seen, failing that), to the ball hitting the net or the wall, heard by the
    microphone, over a distance the athlete marked out. See
    `web/static/shotspeed.js` for the reasoning and `offdays/shotspeed.py` for
    the server's own check of it.

    With the microphone on, a shot is a swing and then a hit, so one wide of
    everything is not counted. With it refused, shots are counted by the
    camera alone and have no speed.
    """

    #: Distance the athlete is asked to shoot from, in yards. 8 is standard
    #: youth shooting distance and the number on most club practice plans.
    default_distance_yd: float = 8.0
    #: The range the athlete may set: 7 to 15 yards. The release is timed to
    #: a 10ms hop, and what that hop costs depends on how long the ball is in
    #: the air. From 7 yards a 75mph shot flies 190ms and a hop is about
    #: 4mph; from 4 it flies 110ms and a hop is 8, which is not a measurement.
    #: From 15 a hop is under 2mph, and the sound coming back (40ms) is
    #: already taken off; the limit there is the net being quieter, which the
    #: radar clips have to confirm before it goes further.
    min_distance_yd: float = 7.0
    max_distance_yd: float = 15.0

    def __post_init__(self) -> None:
        if not 0 < self.min_distance_yd <= self.default_distance_yd <= self.max_distance_yd:
            raise ValueError("shot distances must be min <= default <= max, all positive")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# The nine cells a cued drill can place the hands in: three height bands by
# three lateral bands. Named neutrally on purpose -- `low_centre` is what the
# geometry measures, and "five hole" is what a lacrosse coach calls it, so the
# translation belongs in the screen that renders the label rather than in the
# spec that defines the region.
CUE_BANDS = ("high", "mid", "low")
CUE_SIDES = ("left", "right", "centre")
CUE_CELLS = tuple(f"{b}_{s}" for b in CUE_BANDS for s in CUE_SIDES)

# Returned when the hands were not readable for a rep. Distinct from a wrong
# cell: "we could not see" and "you went to the wrong place" are different
# facts about the athlete and must not be averaged together.
CUE_UNREADABLE = "unknown"


@dataclass(frozen=True)
class CueSpec:
    """A drill where the *app* calls the target and times the answer.

    Self-paced drills ask "how many, how well". A cued drill asks a question
    the athlete cannot ask themselves: given a spot chosen for you, how fast
    and how accurately do the hands get there. That is the whole of a goalie's
    job and none of what a rep count measures.

    The sequence is derived from the session nonce (see `offdays.cues`), so
    both halves of the system know the targets and the cue times without either
    telling the other.
    """

    #: Which cells can be called. A subset of CUE_CELLS -- a drill is free to
    #: leave a cell out of the vocabulary while still being able to observe it,
    #: which is how "you drifted to the middle" stays reportable.
    zones: tuple[str, ...]

    #: Quiet time before the first cue, so the athlete can get set after
    #: pressing record rather than being caught walking back to the goal.
    lead_in_ms: int = 4_000

    #: Cue cadence. Fixed rather than random: a varying gap would measure
    #: anticipation as if it were reaction, and would cost the server its
    #: independent knowledge of when each cue appeared.
    period_ms: int = 2_400

    #: How long the cue stays lit. Display only.
    show_ms: int = 900

    #: A response at or under this is quick for the age group. Not a pass mark
    #: -- it is the boundary used to describe a pattern, never to grade a rep.
    quick_ms: int = 700

    #: Past this, the movement is no longer a response to the cue and is not
    #: attributed to it. Must sit below `period_ms` or two cues would compete
    #: for the same rep.
    late_ms: int = 1_600

    #: Height of the leading hand above the shoulder line, in torso lengths,
    #: at or above which the rep counts as a high save. Shoulder height is
    #: already a high shot in lacrosse, so this sits slightly below zero.
    high_above: float = -0.20

    #: ...and at or below which it counts as low. Hips sit at -1.0, so this is
    #: a hand roughly at knee height.
    low_below: float = -1.20

    #: Lateral offset from the chest, in torso lengths, beyond which the hands
    #: have genuinely gone to a side rather than staying in front of the body.
    side_beyond: float = 0.35

    #: Below this many cues there is not enough of a sequence to describe a
    #: pattern, and a confident-looking per-spot breakdown drawn from three
    #: reps is worse than saying nothing.
    min_cues: int = 14

    def __post_init__(self) -> None:
        if len(self.zones) < 2:
            raise ValueError("a cued drill needs at least two zones")
        if len(set(self.zones)) != len(self.zones):
            raise ValueError("duplicate zone in cue vocabulary")
        for zone in self.zones:
            if zone not in CUE_CELLS:
                raise ValueError(f"unknown cue zone: {zone!r}")
        if self.late_ms >= self.period_ms:
            raise ValueError(
                "late_ms must be below period_ms, or one rep could answer two "
                f"cues (got {self.late_ms} >= {self.period_ms})"
            )
        if self.quick_ms >= self.late_ms:
            raise ValueError("quick_ms must be below late_ms")
        if self.low_below >= self.high_above:
            raise ValueError("low_below must sit under high_above")
        if self.side_beyond <= 0:
            raise ValueError("side_beyond must be positive")
        if self.lead_in_ms < 0 or self.period_ms <= 0 or self.show_ms <= 0:
            raise ValueError("cue timings must be positive")
        if self.min_cues < 1:
            raise ValueError("min_cues must be at least 1")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["zones"] = list(self.zones)
        return data


@dataclass(frozen=True)
class DrillSpec:
    key: str
    name: str
    sport: str
    category: Category
    #: What the drill develops, as opposed to what menu it belongs on. No
    #: default on purpose -- see Stimulus. A new drill has to answer this.
    stimulus: Stimulus
    metric: Metric
    description: str
    signal: SignalSpec
    counter: CounterSpec
    scoring: ScoringSpec = field(default_factory=ScoringSpec)
    validation: ValidationSpec = field(default_factory=ValidationSpec)
    # Absent for drills where per-rep form cannot be read from pose alone.
    quality: QualitySpec | None = None
    load: LoadSpec = field(default_factory=LoadSpec)
    # Present only on drills that need the ball tracked. Absent means the
    # drill is read from the body alone, which is every drill shipped before
    # ball tracking existed.
    ball: BallSpec | None = None
    # Present only on drills whose reps are counted by ear when a microphone
    # is available. Absent means pose (or the ball tracker) counts, which is
    # every drill shipped before sound counting existed.
    sound: SoundSpec | None = None
    # Present only on drills where the app calls the target rather than the
    # athlete choosing it. Absent means self-paced, which is every drill
    # shipped before goalie work existed.
    cues: CueSpec | None = None
    # Present only on shooting drills that clock each shot. Absent means no
    # speed is measured, which is every drill shipped before shot speed.
    shot: ShotSpec | None = None

    #: Whether the app can actually confirm the athlete did *this* pattern
    #: rather than a simpler one sharing the same signal.
    #:
    #: False on the wall-ball variants, and the reason is physical: one camera,
    #: no stick, and the hands travel the same path whether the rep was a plain
    #: wall ball or a split dodge. Nothing in a future model fixes that, because
    #: the information is not in the frame.
    #:
    #: A drill that cannot be confirmed must not out-earn the plain version --
    #: otherwise the highest-paying thing an athlete can do is pick the fanciest
    #: name in the menu and then do the easy movement. So the pattern stays as a
    #: label for the athlete's own practice, carrying its own coaching cues, and
    #: the *reward* comes only from what is genuinely measured: which hand was on
    #: top, and how well the reps were shaped. `test_drills.py` enforces it.
    pattern_verified: bool = True

    # Whether left/right attribution is meaningful. True for wall ball and
    # single-arm lifts; false for squats.
    tracks_handedness: bool = False

    # Short coaching cue shown on the capture screen while recording.
    setup_hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe form, shipped verbatim to the browser."""
        data = asdict(self)
        data["category"] = self.category.value
        data["metric"] = self.metric.value
        data["signal"]["kind"] = self.signal.kind.value
        data["signal"]["joints"] = list(self.signal.joints)
        data["load"]["tissue"] = self.load.tissue.value
        if self.ball is not None:
            data["ball"] = self.ball.to_dict()
        if self.sound is not None:
            data["sound"] = self.sound.to_dict()
        if self.cues is not None:
            data["cues"] = self.cues.to_dict()
        if self.shot is not None:
            data["shot"] = self.shot.to_dict()
        return data

    @property
    def needs_ball(self) -> bool:
        """Whether a rep is impossible without seeing the ball."""
        return self.ball is not None and self.ball.counts and self.ball.required

    @property
    def confirms_ball(self) -> bool:
        """Whether the ball corroborates a rep the body already counted."""
        return self.ball is not None and self.ball.confirms

    @property
    def scores_quality(self) -> bool:
        return self.quality is not None

    @property
    def is_cued(self) -> bool:
        """Whether the app calls the targets rather than the athlete choosing."""
        return self.cues is not None
