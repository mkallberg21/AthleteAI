"""SQLite storage layer.

Deliberately stdlib-only (`sqlite3`) -- no ORM. The schema is small and the
queries are mostly aggregations, so an ORM would add a dependency and a layer
of indirection without buying much. Swapping to Postgres later means changing
this module and nothing else.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import clock
from .config import CONFIG

SCHEMA_VERSION = 62

SCHEMA = """
PRAGMA foreign_keys = ON;

-- A program: a club, school athletic department, or organization.
CREATE TABLE IF NOT EXISTS organizations (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    sport       TEXT NOT NULL DEFAULT 'lacrosse',
    -- A club's own badge, as a filename under web/static/teams/. A path
    -- rather than a blob: a logo is served to every screen on every load,
    -- and a database is the wrong place to read an image from all day.
    logo_file   TEXT,
    -- Email to families is held until the director releases it. Connecting
    -- the server to a mail provider must never, by itself, start emailing
    -- parents.
    mail_hold   INTEGER NOT NULL DEFAULT 1,
    -- The one administrator who can add and remove the others and hand the program over (offdays/admins.py).
    -- NULL means the earliest active director, which is who started the program.
    owner_user_id INTEGER,
    -- One link for the whole program, for staff to paste into the team's own chat (offdays/team_link.py). NULL
    -- means there is none: a director makes it, and can replace it or turn it off. It is not a credential on its
    -- own (a parent must also match the roster), so it is kept as it is and can be shown again.
    team_link_code TEXT,
    team_link_made_at TEXT,
    -- Terms the director agreed to at sign-up, and the permission inside them
    -- to show the program's name and badge on the 0FFDAYS website. The wall
    -- only lists a program whose image 0FFDAYS has approved (showcase_ok_logo
    -- holds the file that was approved, so a new upload is not public until
    -- it is looked at again).
    terms_accepted_at TEXT,
    terms_version TEXT,
    showcase_ok INTEGER NOT NULL DEFAULT 0,
    showcase_approved_logo TEXT,
    -- Whether the built-in Lacrosse IQ shelf is offered to this program's
    -- players. On unless the director turns it off; the program's own clips
    -- always come first either way.
    default_shelf INTEGER NOT NULL DEFAULT 1,
    -- Game of the week (offdays/game_watch.py): '' off, 'm' men's games, 'w' women's games.
    game_watch  TEXT NOT NULL DEFAULT '',
    -- Age at which position-specific training guidance switches on. Below it,
    -- every athlete gets the general-athlete drill mix regardless of the
    -- position on their jersey.
    --
    -- Defaults to 15 because early single-sport, single-role specialisation is
    -- the pattern youth sports medicine warns about most consistently, and a
    -- twelve-year-old labelled a goalie who then trains only goalie work is
    -- how that starts. It is a program setting rather than a constant because
    -- the right answer differs between a rec league and a high-school program,
    -- and that call belongs to the director, not to us. Set above the oldest
    -- band (99) to keep every athlete on the general mix permanently.
    teamsnap_token      TEXT NOT NULL DEFAULT '',
    teamsnap_user       TEXT NOT NULL DEFAULT '',
    teamsnap_connected_at TEXT NOT NULL DEFAULT '',
    position_emphasis_min_age INTEGER NOT NULL DEFAULT 15,
    -- Where the program is in its year. Scales the self-directed weekly
    -- budget, because the age bands know how old a child is and not whether
    -- it is February. In-season the figure goes *down*: these budgets have
    -- only ever counted work on top of team practice, and in-season there is
    -- already a lot of that. Chosen, never inferred -- sports do not share a
    -- season, and a wrong guess quietly changes what every child is told.
    season_phase TEXT NOT NULL DEFAULT 'preseason',
    -- The day athlete access ends, ISO date, blank for none. A parent says
    -- yes once and the child is in until this date; after it their sign-in
    -- stops working until a director sets the next season's date. Parents
    -- and staff are never cut off, so the program can be set up for next
    -- year without anyone re-registering.
    season_ends_on TEXT NOT NULL DEFAULT '',
    -- Shots a day that count toward the day on the shooting drill, chosen by
    -- the director for the whole program. 0 means "each age's own ceiling".
    -- Whatever is chosen is still capped at the age ceiling for every child
    -- (ScoringSpec.daily_cap_by_age), so the director picks the target and
    -- the app keeps the arm; the rest is practice, not points.
    daily_shots INTEGER NOT NULL DEFAULT 0,
    -- The first billable day, chosen by the director alongside the end
    -- date. Never inferred from a roster upload: a test import in January
    -- must not start a February season. The season is [starts_on, ends_on]
    -- inclusive, and that day count is what the club is billed on.
    season_starts_on TEXT NOT NULL DEFAULT '',
    -- The director's "these are all the teams we are enrolling" (offdays/enrollment.py): when, and the team ids
    -- it covered (JSON). A team made afterwards undoes it. The operator is emailed to invoice while it stands.
    teams_confirmed_at TEXT NOT NULL DEFAULT '',
    teams_confirmed_ids TEXT NOT NULL DEFAULT '',
    -- Sponsorship rebate for this club, as a fraction of what it pays. Zero
    -- by default: there is no automatic rebate. It is granted one club at a
    -- time by the operator (scripts/set_rebate.py), never by a director, so
    -- it is a deliberate commercial decision with a name on it rather than
    -- a line every club gets.
    sponsorship_rebate_rate REAL NOT NULL DEFAULT 0,
    -- A senior figure in the program whose recognition carries extra weight --
    -- a director of player development, a former professional. Optional, and
    -- absent means every message comes from the athlete's own coach.
    voice_name  TEXT NOT NULL DEFAULT '',
    voice_title TEXT NOT NULL DEFAULT '',
    -- Whether this org is a club or school ('program') or one family running
    -- the app for their own children ('family').
    kind        TEXT NOT NULL DEFAULT 'program',
    -- Family accounts only. Off by default: ranking a nine-year-old against
    -- their thirteen-year-old sibling says nothing except which is older.
    -- A parent can turn it on, because parents know their own children.
    sibling_compare INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teams (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    season      TEXT NOT NULL DEFAULT '',
    -- The birth-year cohort two teams share when a club splits it by ability
    -- ("2031 Red" and "2031 Blue" are both '2031'). Free text because clubs
    -- name cohorts differently -- birth year here, "U14" elsewhere -- and a
    -- club that never splits a cohort can leave it empty.
    age_group   TEXT NOT NULL DEFAULT '',
    -- The day's wall-ball reps and shots for this team, filled in from the
    -- team's age when the director creates it and his to change. 0 = the
    -- drill's own per-age ceiling. Each child's ceiling still binds above
    -- these; they are the program's guidance, never shown as a figure to
    -- beat. Staff see them on the dashboard; athletes and parents do not.
    daily_wall_ball INTEGER NOT NULL DEFAULT 0,
    daily_shots     INTEGER NOT NULL DEFAULT 0,
    -- What the coach has promised the team for reaching the weekly team goal (offdays/challenges.py). Empty = none.
    goal_reward     TEXT NOT NULL DEFAULT '',
    -- Game of the week for this team: '' follows the program, 'off', 'm' or 'w' is the team's own choice.
    game_watch      TEXT NOT NULL DEFAULT '',
    -- Team leaderboard (offdays/team_board.py): the director lets this team's players, and separately their
    -- parents, see XP rankings among teammates. Both off by default.
    board_players   INTEGER NOT NULL DEFAULT 0,
    board_parents   INTEGER NOT NULL DEFAULT 0,
    -- Athletes self-serve onboarding with this code; no email needed, which
    -- matters when the athletes are 12 and do not have school email.
    join_code   TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_teams_org ON teams(org_id);

CREATE TABLE IF NOT EXISTS users (
    id               INTEGER PRIMARY KEY,
    org_id           INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('athlete','coach','director','guardian')),
    display_name     TEXT NOT NULL,
    email            TEXT,
    birth_year       INTEGER,
    -- Timestamp of recorded guardian consent. NULL for a minor means their
    -- name is withheld from shared leaderboards.
    guardian_consent_at TEXT,
    -- Athlete's stated dominant hand, so the scorer knows which side is the
    -- off-hand rather than assuming right.
    dominant_hand    TEXT CHECK (dominant_hand IN ('left','right')),
    -- Preferred language. Per person rather than per program: a
    -- Spanish-speaking household inside an English-speaking club is the
    -- common case, and a consent screen somebody cannot read is not consent.
    locale           TEXT NOT NULL DEFAULT 'en',
    token_hash       TEXT NOT NULL UNIQUE,
    created_at       TEXT NOT NULL,
    active           INTEGER NOT NULL DEFAULT 1,
    -- Identifier from whatever system the roster came out of (TeamSnap,
    -- SportsEngine, a school SIS). Present only when the import file carried
    -- one; it is what makes re-importing an edited file update rather than
    -- duplicate.
    external_id      TEXT,
    -- Short code an athlete types once to claim their account. A bulk import
    -- creates hundreds of logins at once and a token shown once on screen is
    -- unusable at that scale -- the coach prints a sheet of these instead.
    phone            TEXT,
    claim_code_hash  TEXT UNIQUE,
    claim_expires_at TEXT,
    -- True when birth year was estimated from a grade column rather than
    -- given. Estimates are treated as minors, never as adults.
    birth_year_estimated INTEGER NOT NULL DEFAULT 0,
    -- The lens of the phone this athlete shoots with, as a share of the
    -- frame's short side, learned from sessions where the camera's distance
    -- and the paced distance agreed (offdays/distance.py). NULL = not yet.
    camera_focal     REAL,
    -- Family funnel, athletes only. When a parent last issued this child's
    -- sign-in link (guardians.athlete_signin_link), and when the child last
    -- signed in with it. Together with the invite and consent tables these
    -- say which family is stuck where, and who the director should nudge.
    link_sent_at     TEXT,
    last_seen_at     TEXT,
    -- When the sign-in code was last replaced (offdays/signin_life.py). Empty: it is the one made with the account.
    token_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_users_external ON users(org_id, external_id);
CREATE INDEX IF NOT EXISTS idx_users_org_role ON users(org_id, role);
CREATE INDEX IF NOT EXISTS idx_users_token ON users(token_hash);

CREATE TABLE IF NOT EXISTS team_members (
    team_id     INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    jersey      TEXT,
    position    TEXT,
    joined_at   TEXT NOT NULL,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_team_members_user ON team_members(user_id);

-- The other sports an athlete plays. Drives how cautious the specialisation
-- gate is and how much solo training the weekly budget expects: a kid playing
-- three sports is already moving plenty, and none of that shows up here.
--
-- Seasons rather than hours, because a twelve-year-old can answer "which
-- seasons do you play basketball" and cannot answer "how many hours a year".
CREATE TABLE IF NOT EXISTS athlete_sports (
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sport       TEXT NOT NULL,
    -- Comma-joined subset of fall/winter/spring/summer, normalised on write.
    seasons     TEXT NOT NULL DEFAULT '',
    is_primary  INTEGER NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (athlete_id, sport)
);
CREATE INDEX IF NOT EXISTS idx_athlete_sports ON athlete_sports(athlete_id);

-- A daily "how do you feel". Deliberately one row and one word: a check-in a
-- kid completes in two taps gets completed, and a six-question wellness
-- questionnaire gets clicked through at random.
--
-- Counts toward a streak exactly as a recovery day does. An athlete who loses
-- something by reporting soreness stops reporting soreness, and the data then
-- becomes a record saying everyone is healthy.
CREATE TABLE IF NOT EXISTS wellness_checkins (
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    soreness    TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (athlete_id, day)
);

-- Something specific that hurts. `note` is the athlete's own words and is
-- readable by them and their guardian only -- never by a coach, and the form
-- says so before they type.
CREATE TABLE IF NOT EXISTS discomfort_reports (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    area        TEXT NOT NULL,
    side        TEXT NOT NULL DEFAULT '',
    severity    TEXT NOT NULL,
    flags       TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    -- Severity before the most recent change, so direction of travel
    -- survives. Repeat reports on one area update the row rather than stacking
    -- new ones, so without this there is no earlier row to compare against and
    -- "getting worse" -- the signal that matters most -- can never fire.
    previous_severity TEXT,
    started_on  TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    resolved_on TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_discomfort_open
    ON discomfort_reports(athlete_id, resolved_on);

-- The ramp back after something serious. This app never clears anyone: a
-- return after an injury is a human decision, and these rows record that a
-- named adult made it on a named date. `clinician_name` is what a guardian
-- typed, attesting that a healthcare professional said yes -- unverifiable by
-- us, and stored as an attestation rather than a fact about the clinician.
CREATE TABLE IF NOT EXISTS return_plans (
    id              INTEGER PRIMARY KEY,
    athlete_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    report_id       INTEGER,
    area            TEXT NOT NULL,
    stage           TEXT NOT NULL,
    clearance       TEXT NOT NULL,
    cleared_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    cleared_by_name TEXT NOT NULL DEFAULT '',
    clinician_name  TEXT NOT NULL DEFAULT '',
    cleared_on      TEXT,
    setbacks        INTEGER NOT NULL DEFAULT 0,
    started_on      TEXT NOT NULL,
    stage_started_on TEXT NOT NULL,
    completed_on    TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_return_plans_open
    ON return_plans(athlete_id, completed_on);

-- Append-only history of everything that happened to a plan. A return after an
-- injury is the one place in this product where "who decided what, and when"
-- may genuinely need answering later.
CREATE TABLE IF NOT EXISTS return_plan_events (
    id          INTEGER PRIMARY KEY,
    plan_id     INTEGER NOT NULL REFERENCES return_plans(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    actor_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_name  TEXT NOT NULL DEFAULT '',
    day         TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_return_plan_events ON return_plan_events(plan_id);

-- A curated film clip. Stores a provider and an id, never the video: the
-- athlete's browser plays it from the provider's own embed, nothing is
-- downloaded or re-hosted.
CREATE TABLE IF NOT EXISTS clips (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    provider    TEXT NOT NULL DEFAULT 'youtube',
    video_id    TEXT NOT NULL,
    title       TEXT NOT NULL,
    -- What to watch for. The difference between film study and watching telly.
    focus       TEXT NOT NULL DEFAULT '',
    start_s     INTEGER NOT NULL DEFAULT 0,
    end_s       INTEGER,
    positions   TEXT NOT NULL DEFAULT '',
    min_age     INTEGER NOT NULL DEFAULT 0,
    max_age     INTEGER NOT NULL DEFAULT 200,
    question    TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    -- '' = a clip this program's own staff added. 'default' = a clip from the
    -- built-in shelf (offdays/iq_shelf.py), copied in the first time a player
    -- opens film so watches, questions and coverage work on it like any other.
    shelf       TEXT NOT NULL DEFAULT '',
    -- Whose video it is, shown to the player ("From Lacrosse Film Room").
    credit      TEXT NOT NULL DEFAULT '',
    -- How many players' phones could not play it. A video can be taken down or
    -- stop allowing embedding at any time; three of these and it stops being offered.
    unavailable_n INTEGER NOT NULL DEFAULT 0,
    -- provider 'upload' only (offdays/staff_film.py): the size of the coach's file, for the program's allowance,
    -- and when the coach confirmed it is theirs to share.
    media_bytes INTEGER NOT NULL DEFAULT 0,
    rights_ok_at TEXT,
    -- Who it is for (offdays/clip_for.py). Both empty: everyone in the program. A team: only athletes on it.
    -- An athlete: only that athlete.
    for_team_id INTEGER,
    for_athlete_id INTEGER,
    -- Set on a copy another coach sent to their own team (offdays/clip_share.py): the clip first sent.
    shared_from INTEGER
);
CREATE INDEX IF NOT EXISTS idx_clips_org ON clips(org_id, active);

-- One athlete watching one clip. Heartbeats update this row in place rather
-- than writing their own -- a beat every few seconds would be the largest
-- table in the database within a season, and the aggregate is what anyone
-- ever reads.
CREATE TABLE IF NOT EXISTS clip_watches (
    id           INTEGER PRIMARY KEY,
    athlete_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    clip_id      INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
    day          TEXT NOT NULL,
    position_s   REAL NOT NULL DEFAULT 0,
    watched_s    REAL NOT NULL DEFAULT 0,
    audible_s    REAL NOT NULL DEFAULT 0,
    focused_s    REAL NOT NULL DEFAULT 0,
    wall_s       REAL NOT NULL DEFAULT 0,
    seeks        INTEGER NOT NULL DEFAULT 0,
    max_rate     REAL NOT NULL DEFAULT 1,
    -- Whole seconds of the clip actually seen, so rewatching the first ten
    -- seconds forty times does not read as having watched it.
    seen_json    TEXT NOT NULL DEFAULT '[]',
    verdict      TEXT NOT NULL DEFAULT 'partial',
    -- How many deliberate passes through the clip this row represents. A
    -- second look is the point of the film module rather than a failure of
    -- it, so it is counted rather than prevented -- and counted here, on the
    -- watch, so that no separate table has to be kept in step with it.
    looks        INTEGER NOT NULL DEFAULT 1,
    -- The player's phone could not play the video. Kept on the row (not deleted)
    -- so the clip is not offered to them again, and ignored when counting the
    -- day's allowance so a dead link never costs them one of their few clips.
    unplayable   INTEGER NOT NULL DEFAULT 0,
    answered     INTEGER,
    answer_ok    INTEGER,
    xp_awarded   INTEGER NOT NULL DEFAULT 0,
    started_at   TEXT NOT NULL,
    last_beat_at TEXT NOT NULL,
    UNIQUE (athlete_id, clip_id, day)
);
CREATE INDEX IF NOT EXISTS idx_clip_watches_day ON clip_watches(athlete_id, day);

-- Videos the weekly scan (offdays/video_scout.py) found on YouTube. A suggestion is only ever a row a
-- coach reads; it reaches an athlete only if a coach taps Add, which creates an ordinary clip. Global,
-- not per program: the same find is offered to every program, and each decides for itself.
CREATE TABLE IF NOT EXISTS video_suggestions (
    id         INTEGER PRIMARY KEY,
    video_id   TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    channel    TEXT NOT NULL DEFAULT '',
    seconds    INTEGER NOT NULL,
    min_age    INTEGER NOT NULL DEFAULT 0,
    concept    TEXT NOT NULL DEFAULT '',
    reason     TEXT NOT NULL DEFAULT '',
    score      REAL NOT NULL DEFAULT 0,
    views      INTEGER NOT NULL DEFAULT 0,
    published  TEXT NOT NULL DEFAULT '',
    -- Set when a later scan finds the video is no longer public or embeddable.
    withdrawn  INTEGER NOT NULL DEFAULT 0,
    found_at   TEXT NOT NULL
);

-- One program's answer to one suggestion. Kept (not deleted) so a rescan never brings back what a
-- coach said no to, and so Add cannot be pressed twice.
CREATE TABLE IF NOT EXISTS video_suggestion_decisions (
    org_id        INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    suggestion_id INTEGER NOT NULL REFERENCES video_suggestions(id) ON DELETE CASCADE,
    decision      TEXT NOT NULL CHECK (decision IN ('added', 'dismissed')),
    decided_by    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at    TEXT NOT NULL,
    PRIMARY KEY (org_id, suggestion_id)
);

-- A coach's own words for a milestone. Absent means the shipped default is
-- used, so a program that never opens this screen still sends something.
-- No video from a player is stored anywhere. There was once a table of clips a player chose to send a coach
-- (`shared_clips`); the feature was taken out and migrate() drops the table.

-- A team wired up to wherever its roster actually lives.
--
-- `token` reaches back into a system holding children's contact details, so it
-- is write-only everywhere above this line: it goes in, is used by the sync,
-- and is never returned to a dashboard, an API response, or a log.
CREATE TABLE IF NOT EXISTS roster_links (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    team_id     INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    provider    TEXT NOT NULL,
    token       TEXT NOT NULL DEFAULT '',
    remote_ref  TEXT NOT NULL,
    -- Off until a coach has seen one dry run and agreed with it. A sync that
    -- starts writing the moment it is connected is a sync nobody trusts.
    auto_sync   INTEGER NOT NULL DEFAULT 0,
    last_run_at TEXT,
    last_result TEXT NOT NULL DEFAULT '',
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    UNIQUE (team_id, provider)
);
CREATE INDEX IF NOT EXISTS idx_roster_links_org ON roster_links(org_id);

CREATE TABLE IF NOT EXISTS recognition_templates (
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    milestone   TEXT NOT NULL,
    body        TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    -- Whose name goes on it. 'coach' is the athlete's own coach; 'voice' is
    -- the program's senior figure, set below. Reserving the rarer milestones
    -- for the second is the point: a note from a former pro means something
    -- because it does not arrive every week.
    from_voice  TEXT NOT NULL DEFAULT 'coach',
    updated_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (org_id, milestone)
);

-- One recording. Contains no video and no frames -- only derived counts.
CREATE TABLE IF NOT EXISTS sessions (
    id               INTEGER PRIMARY KEY,
    athlete_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    drill_key        TEXT NOT NULL,
    -- Issued at session start and required at submit, so a replayed or
    -- fabricated payload cannot be posted twice.
    nonce            TEXT NOT NULL UNIQUE,
    started_at       TEXT NOT NULL,
    submitted_at     TEXT,
    duration_ms      INTEGER NOT NULL DEFAULT 0,
    reps_total       INTEGER NOT NULL DEFAULT 0,
    reps_left        INTEGER NOT NULL DEFAULT 0,
    reps_right       INTEGER NOT NULL DEFAULT 0,
    hold_ms          INTEGER NOT NULL DEFAULT 0,
    mean_confidence  REAL NOT NULL DEFAULT 0.0,
    cadence_cv       REAL NOT NULL DEFAULT 0.0,
    integrity_score  REAL NOT NULL DEFAULT 0.0,
    integrity_notes  TEXT NOT NULL DEFAULT '',
    xp_awarded       INTEGER NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'open'
                     CHECK (status IN ('open','counted','review','rejected')),
    client_version   TEXT NOT NULL DEFAULT '',
    device_label     TEXT NOT NULL DEFAULT '',
    -- When the athlete actually finished, as reported by their device. An
    -- offline session recorded Sunday and synced Monday must earn Sunday's
    -- credit, or every dead zone silently breaks a streak.
    completed_at     TEXT,
    -- Cached submit response, replayed verbatim if the client resends. An
    -- offline client that never saw its ack will retry, and it must get the
    -- original result rather than an error or a second score.
    result_json      TEXT,
    -- True when the nonce was handed out ahead of time for offline use.
    reserved         INTEGER NOT NULL DEFAULT 0,
    -- Form quality, 0-100. NULL when the session was too short to judge or the
    -- client reported no per-rep shape data.
    quality_score    INTEGER,
    quality_json     TEXT,
    -- Marked for ever on a session the camera could not count. Kept out of
    -- any statistic that needs a measured number, counted for turning up.
    self_reported    INTEGER NOT NULL DEFAULT 0,
    -- What the camera counted; reps_total is what counted toward the day
    -- after the rep cap. NULL means the same as reps_total.
    reps_seen        INTEGER,
    -- Stamped by the clean-up on a session started and never finished. The session stays 'open'.
    abandoned_at     TEXT,
    -- Set on a copy made for a linked program: the session it was copied from. A copy is never
    -- copied again, and the same source is copied into a program once.
    mirrored_from    INTEGER REFERENCES sessions(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_athlete ON sessions(athlete_id, submitted_at);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);

-- Per-rep timings, retained briefly for integrity review then pruned.
CREATE TABLE IF NOT EXISTS rep_events (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    t_ms        INTEGER NOT NULL,
    hand        TEXT CHECK (hand IN ('left','right','none')),
    confidence  REAL NOT NULL DEFAULT 0.0,
    -- Shape of the rep: the signal's extreme, the range of motion covered,
    -- and how long the cycle took. This is what form scoring reads.
    peak        REAL,
    rom         REAL,
    cycle_ms    INTEGER,
    -- Cued drills only: which of the nine cells the hands reached. Null on
    -- every self-paced drill, and 'unknown' when the camera could not tell --
    -- which is deliberately not the same value as a wrong cell.
    zone        TEXT,
    -- Stance-width drills only: 1 when the feet crossed during this rep.
    crossed     INTEGER,
    -- Shooting drills only: elbow offset from the wrist at release, in torso
    -- lengths. Null when the release could not be read.
    flare       REAL
);
CREATE INDEX IF NOT EXISTS idx_rep_events_session ON rep_events(session_id);

-- Training an athlete did that no camera saw.
--
-- The load model was blind to the single thing that hurts endurance athletes.
-- Every other sport's training load arrives through a counted session; a
-- runner's arrives through their feet on a road and a swimmer's through four
-- thousand yards of water, both miles from any phone. So a fifty-mile week and
-- a five-mile week produced the SAME acute:chronic ratio, and the app would
-- cheerfully suggest more.
--
-- Self-reported and therefore unverifiable, which is normally the end of the
-- conversation in this codebase. It is admissible because of what it is wired
-- to: **a logged session earns nothing at all.** No XP, no streak, no
-- leaderboard, no badge. It feeds the load model and nothing else, and the
-- load model only ever produces cautions. Over-reporting buys a warning nobody
-- needed; under-reporting buys silence nobody wants. There is no direction in
-- which lying pays, which is what makes an unverifiable number safe to accept
-- here and nowhere else.
--
-- `activity` is what was done, because the same minute costs different things.
-- An hour of running is bone loading; an hour of swimming is shoulder volume
-- and no bone loading at all. One rate for both would have been a number that
-- was wrong for whichever sport was not thought of first.
--
-- One row per athlete per day per activity, replaced on re-entry rather than
-- accumulated: somebody correcting yesterday is the common case, and two rows
-- for one session would count it twice.
CREATE TABLE IF NOT EXISTS training_log (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,          -- YYYY-MM-DD, athlete-local
    activity    TEXT NOT NULL,          -- 'run' | 'swim'
    minutes     INTEGER NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE(athlete_id, day, activity)
);
CREATE INDEX IF NOT EXISTS idx_training_log_athlete
    ON training_log(athlete_id, day);

-- Append-only XP record. Every leaderboard and streak is derived from this,
-- so a scoring bug can be audited and recomputed rather than guessed at.
CREATE TABLE IF NOT EXISTS xp_ledger (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    session_id  INTEGER REFERENCES sessions(id) ON DELETE CASCADE,
    amount      INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    day         TEXT NOT NULL,          -- YYYY-MM-DD, athlete-local
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_xp_athlete_day ON xp_ledger(athlete_id, day);

-- Which library drills a program actually offers.
--
-- The default is drills.for_sport(): the program's own sport plus the general
-- work. This table only records departures from that -- a drill a coach turned
-- off because they have no wall, or one they reached across sports for. Absent
-- means default, which keeps a club that never opens the library at zero rows.
CREATE TABLE IF NOT EXISTS org_drill_prefs (
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    drill_key   TEXT NOT NULL,
    offered     INTEGER NOT NULL,
    set_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_at      TEXT NOT NULL,
    PRIMARY KEY (org_id, drill_key)
);

-- A coach's own drills.
--
-- Every one borrows a movement from the catalog. That is not a limitation
-- worked around, it is the honest shape of the thing: the counter reads one
-- pose signal with tuned thresholds, and no text a coach types can conjure a
-- detector for a movement nobody has calibrated. So a custom drill is a
-- coach's name, words and setup for a movement the app already knows how to
-- count -- "Keeper Reaction Squats" counted as squats -- and it scores exactly
-- what the movement scores.
--
-- The alternative, a free-text drill the athlete self-certifies, already
-- exists for one narrow purpose (adaptive.may_self_report) and is deliberately
-- per-athlete. Opening it to every coach would make the cheapest route to a
-- streak an uncounted drill, which is the one thing the integrity layer is
-- for.
CREATE TABLE IF NOT EXISTS custom_drills (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    -- Namespaced by org, so two clubs can both have a "Wall Work" and the
    -- sessions table never has to guess which one it means.
    drill_key   TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    setup_hint  TEXT NOT NULL DEFAULT '',
    -- The catalog drill whose signal, thresholds and scoring this borrows.
    based_on    TEXT NOT NULL,
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL,
    active      INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_custom_drills_org ON custom_drills(org_id);

-- Drills a coach gave one player on top of what their team offers (a face off specialist's clamp work). Always chosen from the
-- program's list; a drill the director later takes off the list stops reaching the player with it.
CREATE TABLE IF NOT EXISTS athlete_drills (
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    drill_key   TEXT NOT NULL,
    set_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_at      TEXT NOT NULL,
    PRIMARY KEY (athlete_id, drill_key)
);

-- A program someone has asked to start but not yet verified the email for. Nothing exists (no program, no director) until the link
-- is opened and a password chosen; the details wait here, and an unfinished one is forgotten after a week. Only a hash of the link.
CREATE TABLE IF NOT EXISTS program_signups (
    id            INTEGER PRIMARY KEY,
    email         TEXT NOT NULL,
    org_name      TEXT NOT NULL,
    sport         TEXT NOT NULL,
    director_name TEXT NOT NULL,
    phone         TEXT NOT NULL DEFAULT '',
    token_hash    TEXT NOT NULL UNIQUE,
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    used_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_program_signups_email ON program_signups(email, created_at);

CREATE TABLE IF NOT EXISTS badges (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    badge_key   TEXT NOT NULL,
    awarded_at  TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    UNIQUE (athlete_id, badge_key)
);

-- A coach's prescription. This is what turns free-form logging into a
-- program: the athlete sees what was asked of them, and the coach sees who
-- did it.
-- Which parts of the camera analysis do not fit how an athlete trains.
--
-- Deliberately not a disability record and deliberately not a diagnosis. Every
-- column here describes what *our tool* cannot do for this athlete, which is
-- the honest framing and also the only one that keeps this table out of the
-- territory of health data about a minor.
CREATE TABLE IF NOT EXISTS adaptive_profiles (
    athlete_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    -- Comma-separated accommodation keys. See adaptive.ACCOMMODATIONS.
    accommodations TEXT NOT NULL DEFAULT '',
    -- Logistics only: "uses a chair for lower-body work" is training
    -- information. Anything more belongs with the family and their clinician.
    note           TEXT NOT NULL DEFAULT '',
    set_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_by_name    TEXT NOT NULL DEFAULT '',
    updated_at     TEXT NOT NULL
);

-- A holiday, a tournament weekend, a school trip.
--
-- These days are *removed from the timeline* rather than credited as training.
-- An athlete comes back to the streak they earned, not a bigger one: a
-- fortnight away must not turn a 7-day streak into 21, or the number stops
-- meaning anything and the streak stops being worth protecting.
--
-- Set by a parent or a coach, never by the athlete. A child who can declare
-- their own absence has a button that undoes a missed day, which is the same
-- thing as not having streaks at all.
CREATE TABLE IF NOT EXISTS planned_absences (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    starts_on   TEXT NOT NULL,
    ends_on     TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    set_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_by_name TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_absences_athlete
    ON planned_absences(athlete_id, starts_on);

-- A number a squad chases together.
--
-- The shape matters more than the fields. `target_athletes` is a count of
-- people, and `per_athlete_days`/`per_athlete_sessions` is a small personal
-- bar each of them has to clear. Contribution is therefore binary and capped:
-- the committed athlete doing six sessions adds exactly what the quiet one
-- doing three does, so the only way the number moves is somebody new turning
-- up. A goal denominated in reps would do the opposite -- it would let one
-- athlete carry the squad, and make a quiet one visibly the shortfall.
CREATE TABLE IF NOT EXISTS team_goals (
    id                   INTEGER PRIMARY KEY,
    org_id               INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    team_id              INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    created_by           INTEGER REFERENCES users(id) ON DELETE SET NULL,
    title                TEXT NOT NULL,
    target_athletes      INTEGER NOT NULL,
    per_athlete_days     INTEGER NOT NULL DEFAULT 0,
    per_athlete_sessions INTEGER NOT NULL DEFAULT 0,
    starts_on            TEXT NOT NULL,
    ends_on              TEXT NOT NULL,
    created_at           TEXT NOT NULL,
    active               INTEGER NOT NULL DEFAULT 1,
    -- 1 on the goal the app makes for each team each Monday (offdays/challenges.py); 0 on one a coach set by hand.
    auto                 INTEGER NOT NULL DEFAULT 0,
    -- The coach's own promise for reaching it, copied from the team when the week's goal is made.
    reward               TEXT NOT NULL DEFAULT '',
    -- When the team was told it got there, so it is told once.
    met_at               TEXT
);
CREATE INDEX IF NOT EXISTS idx_team_goals_team ON team_goals(team_id, active);

-- A challenge an athlete has earned: Rookie Week once (period ''), a weekly challenge once per week (period = that
-- Monday). The row is what stops the same win being announced twice.
CREATE TABLE IF NOT EXISTS challenge_wins (
    id            INTEGER PRIMARY KEY,
    athlete_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind          TEXT NOT NULL,
    period        TEXT NOT NULL DEFAULT '',
    challenge_key TEXT NOT NULL,
    earned_at     TEXT NOT NULL,
    UNIQUE (athlete_id, kind, period)
);

CREATE TABLE IF NOT EXISTS assignments (
    id              INTEGER PRIMARY KEY,
    org_id          INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    team_id         INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    created_by      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    drill_key       TEXT NOT NULL,
    title           TEXT NOT NULL,
    notes           TEXT NOT NULL DEFAULT '',
    -- Any target may be 0, meaning "not part of this assignment".
    target_reps     INTEGER NOT NULL DEFAULT 0,
    target_sessions INTEGER NOT NULL DEFAULT 0,
    -- Minimum share of reps on the athlete's weaker hand, 0..1.
    min_offhand     REAL NOT NULL DEFAULT 0.0,
    starts_on       TEXT NOT NULL,
    due_on          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    active          INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_assignments_team ON assignments(team_id, active);

-- Optional narrowing: rows here restrict an assignment to specific athletes.
-- No rows means it applies to the whole team, which is the common case.
CREATE TABLE IF NOT EXISTS assignment_athletes (
    assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    athlete_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (assignment_id, athlete_id)
);

-- Generated nudges. Stored regardless of whether a push channel is
-- configured, so the in-app feed works with no third-party service at all.
CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    link        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    read_at     TEXT,
    pushed_at   TEXT,
    -- When this alert was handed to the push service for the phone app (offdays/app_push.py).
    app_pushed_at TEXT,
    -- Collapses repeat nudges: one "streak at risk" per athlete per day, not
    -- one per cron tick.
    dedupe_key  TEXT NOT NULL,
    -- Which athlete this is about. Set on a guardian's copy so a parent with
    -- two children can tell which one a message concerns, and on the
    -- athlete's own row so the two can be matched up.
    about_athlete_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    -- True on the guardian's copy. Every message an athlete receives is
    -- mirrored to their guardians, and the copy says so rather than reading
    -- as a message addressed to the parent.
    is_copy     INTEGER NOT NULL DEFAULT 0,
    -- Which wording of a recognition message went out, so the next athlete
    -- to cross the same milestone can be given a different one. Null on
    -- every other kind of notification.
    variant     INTEGER,
    -- Who it is from, when it is from a person. Recognition messages carry a
    -- coach's name because being noticed by a person is the point.
    from_name   TEXT NOT NULL DEFAULT '',
    UNIQUE (user_id, dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, created_at);

-- Web Push endpoints, one row per device an athlete has opted in on.
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint    TEXT NOT NULL UNIQUE,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    failed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_push_user ON push_subscriptions(user_id);

-- A phone with the 0FFDAYS app on it, and who is signed in there (offdays/app_push.py). The token is the push
-- service's name for that phone. A phone belongs to whoever signed in on it last.
CREATE TABLE IF NOT EXISTS device_tokens (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token       TEXT NOT NULL UNIQUE,
    platform    TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    seen_at     TEXT NOT NULL,
    failed_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_device_tokens_user ON device_tokens(user_id);

-- Game of the week (offdays/game_watch.py). The TV schedule as last read; nothing about any person.
CREATE TABLE IF NOT EXISTS tv_games (
    game_id       TEXT PRIMARY KEY,
    league        TEXT NOT NULL,
    side          TEXT NOT NULL,          -- 'm' | 'w'
    title         TEXT NOT NULL,
    starts_at     TEXT NOT NULL,
    channels      TEXT NOT NULL DEFAULT '[]',
    note          TEXT NOT NULL DEFAULT '',
    link          TEXT NOT NULL DEFAULT '',
    international INTEGER NOT NULL DEFAULT 0,
    best_rank     INTEGER NOT NULL DEFAULT 99,
    off           INTEGER NOT NULL DEFAULT 0,   -- postponed, canceled or already played
    repeat        INTEGER NOT NULL DEFAULT 0,   -- a repeat of a game already played, from ESPN's TV guide
    seen_at       TEXT NOT NULL
);
-- One pick a week for each side, and what became of it for each team: 'sent' or 'skipped'.
CREATE TABLE IF NOT EXISTS game_picks (
    id        INTEGER PRIMARY KEY,
    week      TEXT NOT NULL,              -- the Monday
    side      TEXT NOT NULL,
    game_id   TEXT NOT NULL,
    picked_at TEXT NOT NULL,
    UNIQUE (week, side)
);
CREATE TABLE IF NOT EXISTS game_pick_teams (
    pick_id  INTEGER NOT NULL REFERENCES game_picks(id) ON DELETE CASCADE,
    team_id  INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    status   TEXT NOT NULL,
    at       TEXT NOT NULL,
    by_user  INTEGER,
    UNIQUE (pick_id, team_id)
);

-- A day the athlete deliberately rested while carrying enough load to warrant
-- it. These count toward a streak.
--
-- Without this the streak mechanic punishes resting, which turns the whole
-- gamification layer into a risk factor: the athlete most in need of a day off
-- is exactly the one with the longest streak to protect.
CREATE TABLE IF NOT EXISTS recovery_days (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    UNIQUE (athlete_id, day)
);
CREATE INDEX IF NOT EXISTS idx_recovery_athlete ON recovery_days(athlete_id, day);

-- Who is responsible for a minor. Many-to-many on purpose: a child can have
-- two parents, and a parent can have three kids in the program.
CREATE TABLE IF NOT EXISTS guardians (
    guardian_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    athlete_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    relationship  TEXT NOT NULL DEFAULT 'parent',
    linked_at     TEXT NOT NULL,
    PRIMARY KEY (guardian_id, athlete_id)
);
CREATE INDEX IF NOT EXISTS idx_guardians_athlete ON guardians(athlete_id);

-- Every parent the program knows about, whether or not they ever made an
-- account. The roster is the source: a club's parent list is a real asset
-- (sponsors, fundraising, the next season's sign-up) and it should not
-- depend on which parents happened to tap an invite. One row per
-- (athlete, parent); a second parent on the roster is a second row.
-- `guardian_id` is filled in when that parent redeems an invite, so the
-- record and the account are one thing rather than two lists to reconcile.
-- Whether any of this may be used for sponsor messages is a consent scope
-- ('marketing'), off until the parent switches it on in their portal.
CREATE TABLE IF NOT EXISTS guardian_contacts (
    id            INTEGER PRIMARY KEY,
    org_id        INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    athlete_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    guardian_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    name          TEXT NOT NULL DEFAULT '',
    email         TEXT NOT NULL DEFAULT '',
    phone         TEXT NOT NULL DEFAULT '',
    relationship  TEXT NOT NULL DEFAULT 'parent',
    source        TEXT NOT NULL DEFAULT 'roster'
                  CHECK (source IN ('roster','invite','portal')),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    UNIQUE (athlete_id, email)
);
CREATE INDEX IF NOT EXISTS idx_guardian_contacts_org ON guardian_contacts(org_id);
CREATE INDEX IF NOT EXISTS idx_guardian_contacts_guardian ON guardian_contacts(guardian_id);

-- Single-use, expiring invitations. A code that reaches the wrong person grants
-- access to a child's data, so these are short-lived, revocable, and stored
-- hashed like any other credential.
-- Every roster file applied, and which athletes it created, so a wrong
-- upload can be taken back. Updated (already-existing) athletes are counted
-- but not reverted: a file that only touched someone cannot say what they
-- looked like before.
CREATE TABLE IF NOT EXISTS roster_imports (
    id           INTEGER PRIMARY KEY,
    org_id       INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    team_id      INTEGER REFERENCES teams(id) ON DELETE SET NULL,
    filename     TEXT NOT NULL DEFAULT '',
    created_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at   TEXT NOT NULL,
    created_ids  TEXT NOT NULL DEFAULT '[]',
    updated_n    INTEGER NOT NULL DEFAULT 0,
    deleted_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_roster_imports_org ON roster_imports(org_id);

CREATE TABLE IF NOT EXISTS guardian_invites (
    id          INTEGER PRIMARY KEY,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_by  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL UNIQUE,
    email       TEXT,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    redeemed_at TEXT,
    redeemed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    revoked_at  TEXT,
    -- How the invite reached the parent when it was not the usual way: 'team_link' for one handed out through
    -- the program's shared link, so a director can see (and undo) the accounts that came that way.
    via         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_invites_athlete ON guardian_invites(athlete_id);

-- Granular, revocable consent. Replaces a single boolean a coach ticked, which
-- was never a consent record -- it recorded that an adult clicked something,
-- not who agreed to what, or when, or whether they later changed their mind.
CREATE TABLE IF NOT EXISTS consents (
    id           INTEGER PRIMARY KEY,
    athlete_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    guardian_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    scope        TEXT NOT NULL,
    granted      INTEGER NOT NULL DEFAULT 1,
    granted_at   TEXT NOT NULL,
    -- What they actually agreed to, so a later policy change cannot be applied
    -- retroactively to a consent given under different terms.
    policy_version TEXT NOT NULL DEFAULT '1',
    method       TEXT NOT NULL DEFAULT 'guardian_portal'
);
CREATE INDEX IF NOT EXISTS idx_consents_athlete ON consents(athlete_id, scope);

-- Deletion leaves the data gone but the fact recorded, so a program can show
-- an auditor that a request was honoured without retaining what was deleted.
CREATE TABLE IF NOT EXISTS erasure_log (
    id            INTEGER PRIMARY KEY,
    athlete_ref   TEXT NOT NULL,
    requested_by  TEXT NOT NULL,
    scope         TEXT NOT NULL,
    rows_removed  INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

-- A person's role in a program. Authoritative; `users.org_id` is kept as the
-- home org a token defaults to.
--
-- Many-to-many because it genuinely is: a school coach who also runs a club
-- side is one person with two jobs, and making them keep two logins is how a
-- roster ends up half-maintained.
CREATE TABLE IF NOT EXISTS memberships (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    org_id     INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('athlete','coach','director','guardian')),
    created_at TEXT NOT NULL,
    active     INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (user_id, org_id)
);
CREATE INDEX IF NOT EXISTS idx_memberships_org ON memberships(org_id, role);

-- Which teams a coach is responsible for.
--
-- Without this every coach in a program can read every athlete in it. At a
-- club with four hundred children that is not a product gap, it is a
-- safeguarding one: access should follow responsibility.
CREATE TABLE IF NOT EXISTS team_staff (
    team_id    INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL DEFAULT 'coach',
    created_at TEXT NOT NULL,
    PRIMARY KEY (team_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_team_staff_user ON team_staff(user_id);

-- One row per clocked shooting session: the session's typical shot speed,
-- kept so an athlete's standing among teammates and peers can be worked out
-- without reopening every stored result. Only the session median is held --
-- never a ranked list -- and it goes when the session or the athlete does.
CREATE TABLE IF NOT EXISTS shot_speeds (
    session_id  INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    athlete_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    median_mph  REAL NOT NULL,
    timed       INTEGER NOT NULL,
    distance_yd REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shot_speeds_athlete ON shot_speeds(athlete_id, day);

-- The drills one team trains, picked from the program's list by its coach.
--
-- Strict: a team with any rows here sees exactly these drills and nothing
-- else, so a squad trains the same work rather than a couple of players on
-- jump rope and a few on something else. A team with no rows sees the whole
-- program list, which is how every team worked before this existed.
CREATE TABLE IF NOT EXISTS team_drills (
    team_id    INTEGER NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    drill_key  TEXT NOT NULL,
    set_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_at     TEXT NOT NULL,
    PRIMARY KEY (team_id, drill_key)
);

-- A director's decision that a coach may NOT choose their teams' drills.
-- Absent means they may, which is the default. Only the exception is stored,
-- the same way org_drill_prefs stores only departures from the default.
CREATE TABLE IF NOT EXISTS coach_drill_locks (
    org_id     INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    set_by     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    set_at     TEXT NOT NULL,
    PRIMARY KEY (org_id, user_id)
);

-- One row per program. Absent means the free plan.
-- A club's sponsorship fund: credit earned on what they have paid, and drawn
-- down when they cover a family who cannot afford the season.
--
-- A ledger rather than a balance column so the club can see where it came from
-- and where it went. Accrued rather than netted off the invoice on purpose: a
-- discount disappears into a smaller number nobody looks at, and a fund with a
-- balance is something a director can point at and spend on a named family.
CREATE TABLE IF NOT EXISTS sponsorship_credits (
    id           INTEGER PRIMARY KEY,
    org_id       INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    -- Positive is earned, negative is spent.
    amount_cents INTEGER NOT NULL,
    reason       TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sponsorship_org ON sponsorship_credits(org_id);

-- What one child's family has bought, under a club-free plan.
--
-- Per athlete rather than per guardian: a household with two children in
-- different clubs is one family and two entitlements, and a guardian-level row
-- would have to invent an answer for which club it applied to.
--
-- `source` distinguishes paid, sponsored (the club covered it), hardship
-- (granted free, no questions) and trial. That distinction is for the family
-- and for reconciliation; it is never surfaced anywhere a coach can see, and a
-- test enforces that. A dashboard that quietly showed which children came from
-- paying households would break the promise that this product does not score
-- what a family can afford.
CREATE TABLE IF NOT EXISTS household_subscriptions (
    athlete_id   INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    source       TEXT NOT NULL DEFAULT 'paid'
                 CHECK (source IN ('paid','sponsored','hardship','trial')),
    status       TEXT NOT NULL DEFAULT 'active'
                 CHECK (status IN ('active','lapsed','canceled')),
    period_start TEXT NOT NULL,
    period_end   TEXT NOT NULL,
    external_ref TEXT NOT NULL DEFAULT '',
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_household_status
    ON household_subscriptions(status, period_end);

CREATE TABLE IF NOT EXISTS subscriptions (
    org_id             INTEGER PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
    plan_code          TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'trialing'
                       CHECK (status IN ('trialing','active','past_due','canceled')),
    seats_purchased    INTEGER NOT NULL DEFAULT 0,
    trial_ends_at      TEXT,
    period_start       TEXT NOT NULL,
    period_end         TEXT NOT NULL,
    -- Identifier from whatever processor is attached. Empty while billing is
    -- being kept manually.
    external_ref       TEXT NOT NULL DEFAULT '',
    updated_at         TEXT NOT NULL
);

-- Append-only billing history: plan changes, seat changes, invoices raised.
-- Append-only because a billing dispute is settled by what happened and when,
-- not by the current state of a row.
-- The operator's invoices to programs, one row per Stripe invoice. Never shown
-- to a director, coach, parent or athlete. A season invoice charges the whole
-- roster for the whole season; a catch-up charges only athletes added since.
CREATE TABLE IF NOT EXISTS stripe_customers (
    org_id             INTEGER PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
    stripe_customer_id TEXT NOT NULL,
    email              TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS org_invoices (
    id                INTEGER PRIMARY KEY,
    org_id            INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    kind              TEXT NOT NULL CHECK (kind IN ('season','catch_up')),
    stripe_invoice_id TEXT NOT NULL,
    status            TEXT NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft','sent','paid','overdue','void')),
    athletes          INTEGER NOT NULL DEFAULT 0,
    days              INTEGER NOT NULL DEFAULT 0,
    amount_cents      INTEGER NOT NULL DEFAULT 0,
    hosted_url        TEXT NOT NULL DEFAULT '',
    email             TEXT NOT NULL DEFAULT '',
    note              TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    sent_at           TEXT,
    paid_at           TEXT,
    updated_at        TEXT,
    -- Wire invoices (offdays/wire_invoice.py) carry their own number and due day; Stripe's carry neither here.
    number            TEXT NOT NULL DEFAULT '',
    due_on            TEXT NOT NULL DEFAULT '',
    method            TEXT NOT NULL DEFAULT 'stripe'
);
CREATE INDEX IF NOT EXISTS idx_org_invoices_org ON org_invoices(org_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_invoices_stripe ON org_invoices(stripe_invoice_id);
-- The operator's wire instructions, printed on every wire invoice (offdays/wire_invoice.py). One row. Read only by
-- that module and the master admin page; the full account number is never sent back to the page.
CREATE TABLE IF NOT EXISTS wire_settings (
    id                  INTEGER PRIMARY KEY CHECK (id = 1),
    beneficiary_name    TEXT NOT NULL DEFAULT '',
    beneficiary_address TEXT NOT NULL DEFAULT '',
    bank_name           TEXT NOT NULL DEFAULT '',
    bank_address        TEXT NOT NULL DEFAULT '',
    routing_number      TEXT NOT NULL DEFAULT '',
    account_number      TEXT NOT NULL DEFAULT '',
    swift               TEXT NOT NULL DEFAULT '',
    verify_phone        TEXT NOT NULL DEFAULT '',
    due_days            INTEGER NOT NULL DEFAULT 30,
    updated_at          TEXT NOT NULL
);
-- The invoice exactly as it was emailed, kept under the program. Base64 text, not BLOB: no table may have a
-- binary column (tests/test_api.py, test_submissions_store_no_imagery), and an invoice is a few kilobytes.
CREATE TABLE IF NOT EXISTS invoice_documents (
    invoice_id  INTEGER PRIMARY KEY REFERENCES org_invoices(id) ON DELETE CASCADE,
    filename    TEXT NOT NULL,
    pdf_b64     TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoiced_athletes (
    invoice_id INTEGER NOT NULL REFERENCES org_invoices(id) ON DELETE CASCADE,
    athlete_id INTEGER NOT NULL,
    days       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (invoice_id, athlete_id)
);
-- Stripe events already applied, so a retried delivery changes nothing.
-- The operator's customer list (offdays/crm.py): notes from calls and a day to follow up. Operator only; no
-- director, coach, parent or athlete route reads these.
CREATE TABLE IF NOT EXISTS crm_notes (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    author      TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_crm_notes_org ON crm_notes(org_id);

CREATE TABLE IF NOT EXISTS crm_accounts (
    org_id          INTEGER PRIMARY KEY REFERENCES organizations(id) ON DELETE CASCADE,
    follow_up_on    TEXT NOT NULL DEFAULT '',
    follow_up_what  TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL
);

-- The operator's prospect list (offdays/prospects.py): clubs that have not signed up yet. Operator only. No link to
-- organizations is stored: a prospect that signed up is found by name on every read, so the launch wipe, which
-- restarts program ids, can never attach a prospect to the wrong club. Kept by the launch wipe.
CREATE TABLE IF NOT EXISTS prospects (
    id                INTEGER PRIMARY KEY,
    name              TEXT NOT NULL,
    name_key          TEXT NOT NULL UNIQUE,
    sport             TEXT NOT NULL DEFAULT 'lacrosse',
    tier              INTEGER,
    ranked_teams      INTEGER NOT NULL DEFAULT 0,
    size_note         TEXT NOT NULL DEFAULT '',
    gender            TEXT NOT NULL DEFAULT '',
    states            TEXT NOT NULL DEFAULT '',
    contact_name      TEXT NOT NULL DEFAULT '',
    contact_email     TEXT NOT NULL DEFAULT '',
    contact_phone     TEXT NOT NULL DEFAULT '',
    website           TEXT NOT NULL DEFAULT '',
    source            TEXT NOT NULL DEFAULT '',
    status            TEXT NOT NULL DEFAULT 'new',
    notes             TEXT NOT NULL DEFAULT '',
    last_contacted_on TEXT NOT NULL DEFAULT '',
    follow_up_on      TEXT NOT NULL DEFAULT '',
    -- A master admin ticked "Name and email checked" (offdays/prospects.py). Changing either clears it.
    contact_verified_at TEXT NOT NULL DEFAULT '',
    contact_verified_by TEXT NOT NULL DEFAULT '',
    -- Other people at the club (offdays/prospects.py): a JSON list of {name, role, email, phone}. The director above
    -- stays the one contact that "Ready to email" and "Name and email checked" are about.
    more_contacts     TEXT NOT NULL DEFAULT '[]',
    -- Social media accounts (offdays/prospects.py, offdays/socials.py): {platform: address}. `socials` is what a person
    -- typed or a sheet held ("" = none, on purpose); `socials_found` is what was read off the club's own website on
    -- `socials_checked_at`. What a person typed always wins.
    socials           TEXT NOT NULL DEFAULT '{}',
    socials_found     TEXT NOT NULL DEFAULT '{}',
    socials_checked_at TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stripe_events (
    id          TEXT PRIMARY KEY,
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS billing_events (
    id          INTEGER PRIMARY KEY,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    amount_cents INTEGER NOT NULL DEFAULT 0,
    seats       INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_billing_org ON billing_events(org_id, created_at);

-- Outbound mail, queued before it is sent.
--
-- Queued rather than sent inline because a weekly job that emails a hundred
-- coaches inside one SMTP connection loses the whole week when the ninetieth
-- times out. Composition and delivery are separate steps, and delivery retries.
CREATE TABLE IF NOT EXISTS email_outbox (
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    to_email        TEXT NOT NULL,
    subject         TEXT NOT NULL,
    html_body       TEXT NOT NULL,
    text_body       TEXT NOT NULL,
    kind            TEXT NOT NULL,
    -- A message sent by 0FFDAYS on behalf of a coach or director: the name shown as sender ("Matt (Nashville
    -- Dogs) via 0FFDAYS"; the address is always the program's own mail domain) and where a reply goes.
    from_name       TEXT NOT NULL DEFAULT '',
    reply_to        TEXT NOT NULL DEFAULT '',
    -- What to attach when it is sent, by name ("parent_guide:<program id>"), never the file itself.
    attachment      TEXT NOT NULL DEFAULT '',
    -- Makes queueing idempotent. A cron that fires twice on a Monday must not
    -- send the same digest twice.
    dedupe_key      TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued','sent','failed','suppressed')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT NOT NULL DEFAULT '',
    queued_at       TEXT NOT NULL,
    next_attempt_at TEXT NOT NULL,
    sent_at         TEXT
);
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON email_outbox(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS idx_outbox_user ON email_outbox(user_id, kind);

-- Addresses that must not be written to again: hard bounces, and anyone who
-- unsubscribed. Repeatedly mailing a dead address is how a sending domain
-- loses its reputation, and mailing someone who opted out is worse than that.
CREATE TABLE IF NOT EXISTS email_suppressions (
    email      TEXT PRIMARY KEY,
    reason     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Per-person, per-kind opt-out. Absent means opted in.
CREATE TABLE IF NOT EXISTS email_preferences (
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    enabled    INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, kind)
);

-- Every delivery event a mail provider has told us about.
--
-- Kept raw as well as normalized: when a coach says they never got the digest,
-- the provider's own words are what settles it, and a normalization bug should
-- not destroy the evidence of what actually arrived.
CREATE TABLE IF NOT EXISTS webhook_events (
    id          INTEGER PRIMARY KEY,
    provider    TEXT NOT NULL,
    -- The provider's own id for this event. Providers retry webhooks, and a
    -- retried soft bounce counted twice pushes a live address off the list.
    event_id    TEXT NOT NULL UNIQUE,
    event_type  TEXT NOT NULL,
    email       TEXT NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    message_id  TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL DEFAULT '',
    received_at TEXT NOT NULL,
    action      TEXT NOT NULL DEFAULT '',
    raw         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_webhook_email ON webhook_events(email, event_type, received_at);

-- Pre-fetched OCSP responses for certificates we expect to verify.
--
-- The point of stapling: someone fetches the responder's answer ahead of time
-- and attaches it, so verification reads a fresh local answer instead of
-- making a network call while a request waits. That moves the freshness
-- problem off the request path, which is what makes refusing an unproven
-- certificate practical rather than an availability risk.
CREATE TABLE IF NOT EXISTS ocsp_staples (
    id            INTEGER PRIMARY KEY,
    -- Certificate serial and issuer, which together identify what the
    -- response is about.
    serial        TEXT NOT NULL,
    issuer_key_id TEXT NOT NULL,
    subject       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    response      BLOB NOT NULL,
    this_update   TEXT NOT NULL DEFAULT '',
    -- After this the staple is stale and must not be believed.
    next_update   TEXT NOT NULL DEFAULT '',
    fetched_at    TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'prefetch',
    UNIQUE (serial, issuer_key_id)
);
CREATE INDEX IF NOT EXISTS idx_staples_next ON ocsp_staples(next_update);

-- Wrong guesses at codes, per source address and per code. See throttle.py.
-- Rows are short-lived: cleared on a successful sign-in, pruned after a quiet
-- window. Never holds a code, only a hash prefix of the guess.
CREATE TABLE IF NOT EXISTS auth_attempts (
    key              TEXT PRIMARY KEY,
    failures         INTEGER NOT NULL DEFAULT 0,
    first_failure_at TEXT NOT NULL,
    locked_until     TEXT
);

-- Email-and-password sign-in for coaches and directors (offdays/passwords.py).
-- Nothing secret is stored: the password is a salted scrypt hash, and the
-- recovery code, reset code and session tokens are SHA-256 digests. Deleted with
-- the account. Deliberately NOT in the program export allow-list.
CREATE TABLE IF NOT EXISTS credentials (
    user_id       INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email         TEXT NOT NULL UNIQUE,
    pw_hash       TEXT NOT NULL,
    recovery_hash TEXT,
    reset_hash    TEXT,
    reset_expires TEXT,
    -- When the person opened the link sent to this address. A reset link is only
    -- ever emailed to an address that has been confirmed, so a typo cannot hand
    -- a stranger the account.
    email_verified_at TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
-- Links emailed to a staff member: one to confirm an address, one to choose a new
-- password. Single use, short lived, stored only as a SHA-256 digest. At most one
-- live link per person per purpose (asking again replaces it), so an old email
-- cannot be used after a newer one is sent. Never in a program export.
CREATE TABLE IF NOT EXISTS email_tokens (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose    TEXT NOT NULL CHECK (purpose IN ('confirm','reset')),
    email      TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_email_tokens_user ON email_tokens(user_id, purpose);
-- The address a coach or director's messages to parents are sent on behalf of, and where a reply goes. It is used
-- only once they have clicked the link emailed to it (confirmed_at). Only a hash of the link is kept.
CREATE TABLE IF NOT EXISTS sender_emails (
    user_id      INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email        TEXT NOT NULL,
    confirmed_at TEXT,
    token_hash   TEXT UNIQUE,
    expires_at   TEXT,
    window_start TEXT,
    sent_count   INTEGER NOT NULL DEFAULT 0
);
-- A link to finish creating an email and password login (offdays/create_login.py). Only a hash is kept.
CREATE TABLE IF NOT EXISTS login_links (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email      TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT
);
CREATE INDEX IF NOT EXISTS idx_login_links_user ON login_links(user_id);
-- An athlete with no working link asks a coach to let them in (offdays/access_requests.py). The phone that asked
-- holds a secret; only its hash is kept, and the hash of the sign-in it was swapped for once a coach said yes.
-- athlete_id is NULL when the typed name matched nobody: the row exists so the phone cannot tell the difference.
-- Never in a program export.
CREATE TABLE IF NOT EXISTS access_requests (
    id           INTEGER PRIMARY KEY,
    athlete_id   INTEGER REFERENCES users(id) ON DELETE CASCADE,
    org_id       INTEGER REFERENCES organizations(id) ON DELETE CASCADE,
    device_hash  TEXT NOT NULL,
    source_hash  TEXT NOT NULL DEFAULT '',
    pair_code    TEXT NOT NULL,
    typed_name   TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied','claimed')),
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    decided_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at   TEXT,
    session_hash TEXT
);
CREATE INDEX IF NOT EXISTS idx_access_requests_device ON access_requests(device_hash);
CREATE INDEX IF NOT EXISTS idx_access_requests_org ON access_requests(org_id, status);
CREATE INDEX IF NOT EXISTS idx_access_requests_athlete ON access_requests(athlete_id);
-- A parent's way back in: a one-time link emailed to an address the program gave us.
-- Only a hash of the link is kept.
CREATE TABLE IF NOT EXISTS parent_links (
    id          INTEGER PRIMARY KEY,
    guardian_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email       TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    used_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_parent_links_guardian ON parent_links(guardian_id, created_at);
-- Master admins: the people who run 0FFDAYS and can look at every program (offdays/master.py). Not users: they
-- belong to no program. Only a hash of each key and of each pass is kept.
CREATE TABLE IF NOT EXISTS master_admins (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    key_hash     TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL,
    revoked_at   TEXT,
    last_used_at TEXT,
    -- Where this admin's daily "ready to invoice" email goes (offdays/enrollment.py). Blank: no email.
    alert_email  TEXT NOT NULL DEFAULT ''
);
-- A short-lived pass to look at one program. admin_id is NULL for the operator key from the environment.
CREATE TABLE IF NOT EXISTS master_passes (
    id          INTEGER PRIMARY KEY,
    token_hash  TEXT NOT NULL UNIQUE,
    admin_id    INTEGER REFERENCES master_admins(id) ON DELETE CASCADE,
    admin_name  TEXT NOT NULL,
    org_id      INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
-- A master admin who signs in with an email and password instead of a key (offdays/master_login.py). Only hashes
-- are kept: of the password (scrypt), of the one-time invitation, of each session, code and remembered device.
CREATE TABLE IF NOT EXISTS master_logins (
    admin_id          INTEGER PRIMARY KEY REFERENCES master_admins(id) ON DELETE CASCADE,
    email             TEXT NOT NULL UNIQUE,
    pw_hash           TEXT NOT NULL DEFAULT '',
    invite_hash       TEXT UNIQUE,
    invite_expires_at TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS master_sessions (
    id          INTEGER PRIMARY KEY,
    token_hash  TEXT NOT NULL UNIQUE,
    admin_id    INTEGER NOT NULL REFERENCES master_admins(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS master_codes (
    id             INTEGER PRIMARY KEY,
    challenge_hash TEXT NOT NULL UNIQUE,
    admin_id       INTEGER NOT NULL REFERENCES master_admins(id) ON DELETE CASCADE,
    code_hash      TEXT NOT NULL,
    device_hash    TEXT NOT NULL,
    tries          INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    expires_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS master_devices (
    admin_id     INTEGER NOT NULL REFERENCES master_admins(id) ON DELETE CASCADE,
    device_hash  TEXT NOT NULL,
    last_used_at TEXT NOT NULL,
    PRIMARY KEY (admin_id, device_hash)
);
-- Every time a master admin opened a program, and anything they tried to change while looking (refused).
-- Names are copied in so the record outlives the program and the admin.
CREATE TABLE IF NOT EXISTS master_log (
    id          INTEGER PRIMARY KEY,
    admin_id    INTEGER,
    admin_name  TEXT NOT NULL,
    org_id      INTEGER,
    org_name    TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    at          TEXT NOT NULL
);
-- One athlete in several programs: each program keeps its own athlete record; a parent links the
-- records, and a counted session is then counted in each (see offdays/linked.py).
CREATE TABLE IF NOT EXISTS athlete_links (
    athlete_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    group_id   INTEGER NOT NULL,
    linked_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    linked_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_athlete_links_group ON athlete_links(group_id);
CREATE TABLE IF NOT EXISTS staff_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_staff_sessions_user ON staff_sessions(user_id);

-- A device a coach or director has finished signing in on with the emailed code (offdays/second_step.py).
-- Only a hash of the device's own random name is kept.
CREATE TABLE IF NOT EXISTS trusted_devices (
    id           INTEGER PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_hash  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_used_at TEXT NOT NULL,
    UNIQUE (user_id, device_hash)
);

-- A sign-in waiting for its emailed code. Short lived; hashes only.
CREATE TABLE IF NOT EXISTS login_challenges (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash   TEXT NOT NULL,
    device_hash TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    tries       INTEGER NOT NULL DEFAULT 0
);

-- Who opened one player's record, one line per viewer, player and day (offdays/access_log.py). The viewer's name
-- is kept as it was, so the line still reads true after a coach leaves.
CREATE TABLE IF NOT EXISTS access_log (
    id         INTEGER PRIMARY KEY,
    org_id     INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    staff_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    viewer     TEXT NOT NULL,
    role       TEXT NOT NULL,
    athlete_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day        TEXT NOT NULL,
    looks      INTEGER NOT NULL DEFAULT 1,
    last_at    TEXT NOT NULL,
    UNIQUE (viewer, role, athlete_id, day)
);
CREATE INDEX IF NOT EXISTS idx_access_log_athlete ON access_log(athlete_id, day);
CREATE INDEX IF NOT EXISTS idx_access_log_org ON access_log(org_id, day);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def hash_token(token: str) -> str:
    """Tokens are stored hashed so a database leak is not a credential leak."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    """A six-character sign-in code a kid can type from a slip of paper.

    Letter first, then five digits -- easy to read aloud, hard to misread,
    short enough that a twelve-year-old will not lose it in their pocket.
    """
    letter = secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")
    digits = "".join(secrets.choice("0123456789") for _ in range(5))
    return f"{letter}{digits}"


def fresh_token(conn: sqlite3.Connection) -> str:
    """A sign-in code not already in use.

    The code space is small on purpose -- one letter and five digits, because
    a twelve-year-old types it off a slip of paper -- so a draw that is already
    taken is ordinary rather than exotic. Every path that writes users.token_hash
    goes through here, so a guardian redeeming an invite and an athlete claiming
    an account get the same protection a coach creating a roster does.

    The UNIQUE constraint is still the thing that guarantees correctness under
    a race; this only stops the common case from reaching it.
    """
    for _ in range(20):
        token = new_token()
        taken = conn.execute(
            "SELECT 1 FROM users WHERE token_hash = ? LIMIT 1", (hash_token(token),)
        ).fetchone()
        if taken is None:
            return token
    raise RuntimeError("could not allocate a unique sign-in code")


def new_nonce() -> str:
    """A session nonce: machine-to-machine, so it does not have to be typeable.

    Nonces used to come from new_token(), which is one letter and five digits
    because a child reads a sign-in code off a slip of paper. A nonce is never
    read by a person -- the client is handed one and hands it straight back --
    so that alphabet bought nothing and cost a great deal. Every session ever
    recorded consumes one, and at a few thousand sessions a birthday collision
    stops being unlikely and becomes expected: a club's second season would
    have athletes meeting "could not start session" for no reason they could
    see or fix.
    """
    return secrets.token_urlsafe(18)


def new_join_code() -> str:
    """Six-character team code an athlete types to join a team.

    Letter first, then five digits -- same shape as the sign-in token so a kid
    who has one does not get confused by the other. Uses the full 0-9 range
    (the join-code alphabet in new_token is unambiguous enough at six characters).
    """
    letter = secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ")
    digits = "".join(secrets.choice("0123456789") for _ in range(5))
    return f"{letter}{digits}"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or CONFIG.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL lets the coach dashboard read while athletes are submitting.
    conn.execute("PRAGMA journal_mode = WAL")
    # local_day(ts) and local_hour(ts): the program's calendar day and hour for a UTC timestamp (offdays/clock.py).
    clock.register(conn)
    return conn


def path_of(conn: sqlite3.Connection) -> str:
    """The file this connection has open, so a background job can open its own connection to the same database
    instead of sharing a transaction with a request. Empty for a database that is not a file."""
    for row in conn.execute("PRAGMA database_list"):
        if row["name"] == "main":
            return row["file"] or ""
    return ""


# Columns added to existing tables after their initial release. `CREATE TABLE
# IF NOT EXISTS` silently skips these on a database that already exists, so
# they have to be applied explicitly or an upgraded deployment reads a schema it
# does not have.
ADDED_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "program_signups": [
        ("phone", "TEXT NOT NULL DEFAULT ''"),
    ],
    "prospects": [
        ("size_note", "TEXT NOT NULL DEFAULT ''"),
        ("gender", "TEXT NOT NULL DEFAULT ''"),
        ("contact_verified_at", "TEXT NOT NULL DEFAULT ''"),
        ("contact_verified_by", "TEXT NOT NULL DEFAULT ''"),
        ("more_contacts", "TEXT NOT NULL DEFAULT '[]'"),
        ("socials", "TEXT NOT NULL DEFAULT '{}'"),
        ("socials_found", "TEXT NOT NULL DEFAULT '{}'"),
        ("socials_checked_at", "TEXT NOT NULL DEFAULT ''"),
    ],
    "org_invoices": [
        ("number", "TEXT NOT NULL DEFAULT ''"),
        ("due_on", "TEXT NOT NULL DEFAULT ''"),
        ("method", "TEXT NOT NULL DEFAULT 'stripe'"),
    ],
    "master_admins": [
        ("alert_email", "TEXT NOT NULL DEFAULT ''"),
    ],
    "email_outbox": [
        ("from_name", "TEXT NOT NULL DEFAULT ''"),
        ("reply_to", "TEXT NOT NULL DEFAULT ''"),
        # What to attach when it is sent, by name ("parent_guide:<program id>"), never the file itself: the
        # PDF is made at send time, so the queue holds a few bytes instead of a megabyte per parent.
        ("attachment", "TEXT NOT NULL DEFAULT ''"),
    ],
    "teams": [
        ("age_group", "TEXT NOT NULL DEFAULT ''"),
        ("daily_wall_ball", "INTEGER NOT NULL DEFAULT 0"),
        ("daily_shots", "INTEGER NOT NULL DEFAULT 0"),
        ("goal_reward", "TEXT NOT NULL DEFAULT ''"),
        ("game_watch", "TEXT NOT NULL DEFAULT ''"),
        ("board_players", "INTEGER NOT NULL DEFAULT 0"),
        ("board_parents", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "team_goals": [
        ("auto", "INTEGER NOT NULL DEFAULT 0"),
        ("reward", "TEXT NOT NULL DEFAULT ''"),
        ("met_at", "TEXT"),
    ],
    "sessions": [
        ("completed_at", "TEXT"),
        ("result_json", "TEXT"),
        ("reserved", "INTEGER NOT NULL DEFAULT 0"),
        ("quality_score", "INTEGER"),
        ("quality_json", "TEXT"),
        # Marked for ever on a session the camera could not count. Kept out of
        # any statistic that needs a measured number, counted for turning up.
        ("self_reported", "INTEGER NOT NULL DEFAULT 0"),
        # What the camera counted. reps_total is what counted toward the day
        # after the rep cap; this is the number before it. NULL on sessions
        # from before the cap existed, which means "the same as reps_total".
        ("reps_seen", "INTEGER"),
        # A copy made for a linked program: the session it came from (offdays/linked.py).
        ("mirrored_from", "INTEGER REFERENCES sessions(id) ON DELETE SET NULL"),
        # Set by the clean-up on a session started and never finished (offdays/health.py). The session stays
        # 'open', so a phone that was offline can still hand it in days later and have it count.
        ("abandoned_at", "TEXT"),
    ],
    "rep_events": [
        ("peak", "REAL"),
        ("rom", "REAL"),
        ("cycle_ms", "INTEGER"),
        ("zone", "TEXT"),
        ("crossed", "INTEGER"),
        ("flare", "REAL"),
    ],
    "users": [
        ("phone", "TEXT"),
        ("external_id", "TEXT"),
        ("claim_code_hash", "TEXT"),
        ("claim_expires_at", "TEXT"),
        ("birth_year_estimated", "INTEGER NOT NULL DEFAULT 0"),
        # Per person, not per program: a Spanish-speaking household inside an
        # English-speaking club is the common case, not the edge one.
        ("locale", "TEXT NOT NULL DEFAULT 'en'"),
        ("camera_focal", "REAL"),
        ("link_sent_at", "TEXT"),
        ("last_seen_at", "TEXT"),
        ("token_at", "TEXT"),
    ],
    # One entry per table. A dict literal keeps only the LAST duplicate key,
    # so a second "organizations" block here would silently drop the first
    # one's columns from every upgraded deployment -- which is exactly what
    # happened once. tests/test_db_upgrade.py guards against it.
    # The credentials table shipped before email links existed, so a database
    # that has it needs this column added in place.
    "credentials": [
        ("email_verified_at", "TEXT"),
    ],
    "guardian_invites": [
        ("via", "TEXT NOT NULL DEFAULT ''"),
    ],
    "organizations": [
        ("game_watch", "TEXT NOT NULL DEFAULT ''"),
        ("owner_user_id", "INTEGER"),
        ("team_link_code", "TEXT"),
        ("team_link_made_at", "TEXT"),
        ("teamsnap_token", "TEXT NOT NULL DEFAULT ''"),
        ("teamsnap_user", "TEXT NOT NULL DEFAULT ''"),
        ("teamsnap_connected_at", "TEXT NOT NULL DEFAULT ''"),
        ("position_emphasis_min_age", "INTEGER NOT NULL DEFAULT 15"),
        ("default_shelf", "INTEGER NOT NULL DEFAULT 1"),
        ("voice_name", "TEXT NOT NULL DEFAULT ''"),
        ("voice_title", "TEXT NOT NULL DEFAULT ''"),
        ("kind", "TEXT NOT NULL DEFAULT 'program'"),
        ("sibling_compare", "INTEGER NOT NULL DEFAULT 0"),
        ("season_phase", "TEXT NOT NULL DEFAULT 'preseason'"),
        ("season_ends_on", "TEXT NOT NULL DEFAULT ''"),
        ("season_starts_on", "TEXT NOT NULL DEFAULT ''"),
        ("teams_confirmed_at", "TEXT NOT NULL DEFAULT ''"),
        ("teams_confirmed_ids", "TEXT NOT NULL DEFAULT ''"),
        ("daily_shots", "INTEGER NOT NULL DEFAULT 0"),
        ("sponsorship_rebate_rate", "REAL NOT NULL DEFAULT 0"),
        # A club's own badge. The file lives under web/static/teams/ and this
        # is its name -- a path rather than a blob, because a logo is served
        # to every screen on every load and a database is the wrong place to
        # read an image from a thousand times a day.
        ("logo_file", "TEXT"),
        # Email to families is held until the director says otherwise. Turning
        # outbound mail on for the server must never, by itself, start
        # emailing parents: the director opens that door on purpose.
        ("mail_hold", "INTEGER NOT NULL DEFAULT 1"),
        ("terms_accepted_at", "TEXT"),
        ("terms_version", "TEXT"),
        ("showcase_ok", "INTEGER NOT NULL DEFAULT 0"),
        ("showcase_approved_logo", "TEXT"),
    ],
    "notifications": [
        # Which wording went out, so the next athlete can be given a
        # different one. Null on everything that is not recognition.
        ("variant", "INTEGER"),
        ("about_athlete_id", "INTEGER"),
        ("is_copy", "INTEGER NOT NULL DEFAULT 0"),
        ("from_name", "TEXT NOT NULL DEFAULT ''"),
        # When this alert was handed to the push service for the phone app. Separate from pushed_at, which the
        # browser push and the log channel use.
        ("app_pushed_at", "TEXT"),
    ],
    "recognition_templates": [
        ("from_voice", "TEXT NOT NULL DEFAULT 'coach'"),
    ],
    "discomfort_reports": [
        ("previous_severity", "TEXT"),
    ],
    "clip_watches": [
        ("looks", "INTEGER NOT NULL DEFAULT 1"),
        ("unplayable", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "clips": [
        ("shelf", "TEXT NOT NULL DEFAULT ''"),
        ("credit", "TEXT NOT NULL DEFAULT ''"),
        ("unavailable_n", "INTEGER NOT NULL DEFAULT 0"),
        ("media_bytes", "INTEGER NOT NULL DEFAULT 0"),
        ("rights_ok_at", "TEXT"),
        ("for_team_id", "INTEGER"),
        ("for_athlete_id", "INTEGER"),
        ("shared_from", "INTEGER"),
    ],
    "tv_games": [
        ("repeat", "INTEGER NOT NULL DEFAULT 0"),
    ],
}


def _existing_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            continue
        present = _existing_columns(conn, table)
        for name, decl in columns:
            if name not in present:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _widen_user_roles(conn: sqlite3.Connection) -> None:
    """Allow the 'guardian' role on a database created before it existed.

    SQLite cannot alter a CHECK constraint, so this is the documented
    rebuild-and-rename dance. Guarded by an actual probe rather than a version
    number, so it is safe to run against any vintage of the schema.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='users'"
    ).fetchone()
    if row is None or "guardian" in (row[0] or ""):
        return

    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        columns = ", ".join(sorted(_existing_columns(conn, "users")))
        conn.executescript(
            SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS users ("):]
            .split(");", 1)[0]
            .replace("CREATE TABLE IF NOT EXISTS users (", "CREATE TABLE users_migrated (")
            + ");"
        )
        conn.execute(f"INSERT INTO users_migrated ({columns}) SELECT {columns} FROM users")
        conn.execute("DROP TABLE users")
        conn.execute("ALTER TABLE users_migrated RENAME TO users")
        conn.commit()
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


def _backfill_memberships(conn: sqlite3.Connection) -> None:
    """Give every existing user a membership row for their home org.

    Memberships became the authority for role and program access; a database
    predating them has that information only in `users.org_id`, and skipping
    this would leave every existing user with no access to anything.
    """
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memberships'"
    ).fetchone():
        return
    conn.execute(
        "INSERT OR IGNORE INTO memberships(user_id, org_id, role, created_at, active) "
        "SELECT id, org_id, role, created_at, active FROM users"
    )


def _utc_stamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def migrate(conn: sqlite3.Connection) -> int:
    """Bring an existing database up to the current schema.

    Idempotent and probe-driven rather than version-driven, because the version
    counter was being bumped for several releases before this runner existed
    and cannot be trusted to describe what is actually on disk.
    """
    before = conn.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    _widen_user_roles(conn)
    _add_missing_columns(conn)
    # A player's video is not accepted or kept: the clip-sending feature is gone, and so is anything it stored.
    conn.execute("DROP TABLE IF EXISTS shared_clip_views")
    conn.execute("DROP TABLE IF EXISTS shared_clips")
    # One copy of a session per linked program. After the column exists (see ADDED_COLUMNS).
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_mirror ON sessions(athlete_id, mirrored_from) "
                 "WHERE mirrored_from IS NOT NULL")
    _backfill_memberships(conn)
    # The day unused sign-ins started to expire here (offdays/signin_life.py). Set once: codes older than the rule
    # get their ninety days from this day, so the upgrade itself signs nobody out.
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('signin_expiry_from', ?)",
                 (_utc_stamp(),))
    conn.commit()

    # Existing programs get a plan matching what they already run, rather than
    # being dropped onto the free tier and finding half their teams blocked.
    try:
        from .billing import backfill_subscriptions

        backfill_subscriptions(conn)
    except Exception:  # noqa: BLE001 -- billing must never block opening the DB
        pass
    conn.commit()
    return int(before[0]) if before else 0


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    migrate(conn)
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Commit on success, roll back on any exception."""
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()
