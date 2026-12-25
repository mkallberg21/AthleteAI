"""Cheer, dance and gymnastics have drills of their own, and none of them scores how a body looked.

These are the judged sports: what an athlete is marked on is how the movement looks. The product
counts work in them (jumps, kicks, motions, leg raises) and never puts a number on a child's line
about the look of it. That rule lived in a comment in positions.py; these tests hold it.
"""
from __future__ import annotations

import pytest

from offdays import technique, transfer
from offdays.drills import ALL_DRILLS, for_sport
from offdays.positions import ALL_POSITIONS

JUDGED = ("cheer", "dance", "gymnastics")
OWN = [d for d in ALL_DRILLS if d.sport in JUDGED]


@pytest.mark.parametrize("sport", JUDGED)
def test_each_judged_sport_has_work_of_its_own(sport):
    own = [d for d in for_sport(sport) if d.sport == sport]
    assert len(own) >= 2, sport


@pytest.mark.parametrize("drill", OWN, ids=[d.key for d in OWN])
def test_nothing_in_a_judged_sport_is_form_scored(drill):
    assert drill.quality is None, f"{drill.key} would score how the movement looked"


@pytest.mark.parametrize("drill", OWN, ids=[d.key for d in OWN])
def test_every_one_says_the_look_is_not_its_job(drill):
    text = drill.description.lower()
    assert any(w in text for w in ("looked", "coach to say", "not the app", "for your coach")), drill.key


@pytest.mark.parametrize("drill", OWN, ids=[d.key for d in OWN])
def test_every_one_has_cues_and_transfers(drill):
    assert technique.cues_for(drill.key)
    assert transfer.for_drill(drill.key)


@pytest.mark.parametrize("sport", JUDGED)
def test_every_plan_in_the_sport_prescribes_its_own_work(sport):
    keys = {d.key for d in OWN if d.sport == sport}
    for pos in (p for p in ALL_POSITIONS if p.sport == sport):
        assert keys & set(pos.emphasis), pos.key


def test_a_jump_it_cannot_confirm_pays_no_more_than_the_stride_it_contains():
    # The straddle jumps cannot tell a jump from a wide stand, so they are marked unverified and
    # held to the pay of the verified drill on the same signal.
    by = {d.key: d for d in ALL_DRILLS}
    for key in ("chr_toe_touch", "dnc_straddle_jump", "gym_straddle_jump"):
        assert by[key].pattern_verified is False
        assert by[key].scoring.xp_per_rep <= by["sb_leap_drag"].scoring.xp_per_rep
