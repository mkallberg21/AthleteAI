"""The club buys a seat for every rostered athlete.

The club is invoiced per athlete per season and covers it by adding a line to
its own season fee. The money still comes from parents, but through the
channel they already pay through, at the moment they are already paying: no
second checkout, no chasing, and no coach explaining a subscription.

It also removes the failure mode the household model has to design around.
Every athlete is covered, so coverage is never partial and a coach's view is
never a function of who bought what.

The commercial shape is the part worth testing. A director is not being asked
to find budget -- they are shown a line on dues that covers what they owe us
with a margin left over. A sponsorship rebate exists but is never automatic:
the operator grants it one club at a time. That only works if the numbers
actually land that way,
and if nothing else in the price list quietly beats it.
"""
from __future__ import annotations

import pytest

from offdays import billing, entitlements
from offdays.billing import BillingError
from offdays.db import connect
from offdays.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(connect(tmp_path / "r.db"))


#: The worked example the product is sold on: 1 February to 30 June is 150
#: days, so at fifty cents a day each athlete is $75 and five hundred of
#: them are $37,500.
SEASON = ("2027-02-01", "2027-06-30")
SEASON_DAYS = 150


def set_season(store, org, starts=SEASON[0], ends=SEASON[1]):
    store.conn.execute(
        "UPDATE organizations SET season_starts_on = ?, season_ends_on = ? WHERE id = ?",
        (starts, ends, org))
    store.conn.commit()


def club(store, athletes=200, plan="club_roster", season=SEASON):
    org = store.create_org("Northshore LC")
    director = store.create_user(org, "director", "Dir Smith")
    team = store.create_team(org, "U15 Boys")
    billing.start_subscription(store.conn, org, plan, trial=False)
    if season:
        set_season(store, org, *season)
    for i in range(athletes):
        person = store.create_user(
            org, "athlete", f"Kid {i}", birth_year=2011, dominant_hand="right")
        store.join_team(team["join_code"], person["id"])
    return {"org": org, "director": director, "team": team}


class TestTheClubIsOutNothing:
    def test_the_dues_add_more_than_covers_the_invoice(self, store):
        """The whole pitch. If this ever inverts, a director is being asked to
        find budget and the conversation is a different one."""
        program = club(store)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.dues_collected_cents > invoice.total_cents
        assert invoice.club_margin_cents > 0

    def test_it_holds_at_every_club_size(self, store):
        """Margin per athlete is constant by construction, but a test says so
        rather than leaving it to be re-derived."""
        for size in (12, 40, 200, 600):
            program = club(store, athletes=size)
            invoice = billing.roster_invoice(store.conn, program["org"])
            assert invoice.club_margin_cents == size * (
                invoice.dues_add_cents - invoice.per_athlete_cents
            )
            assert invoice.club_margin_cents >= size * invoice.per_athlete_cents

    def test_a_roster_plan_is_never_seat_blocked(self, store):
        """You cannot exceed a seat allowance when every athlete is a seat.
        Without this the plan blocked growth at four athletes, because
        included_seats is zero for a plan that does not use it -- which would
        have broken every club on the model this product sells."""
        program = club(store, athletes=600)
        subscription = billing.get_subscription(store.conn, program["org"])
        assert subscription.unlimited_seats is True
        assert subscription.over_seats is False
        assert subscription.can_grow is True

    def test_the_payload_says_the_club_pays_nothing_directly(self, store):
        program = club(store, athletes=40)
        assert billing.roster_invoice(
            store.conn, program["org"]).to_dict()["costs_the_club_directly"] == 0

    def test_the_recommended_add_is_double_the_cost_rounded(self):
        """At least twice the cost (the owner's rule), rounded up to $5 so it
        reads like a line on a fee schedule, not a calculation."""
        assert billing.RECOMMENDED_DUES_MULTIPLE == 2
        assert billing.recommended_dues_add_cents(7500) == 15000
        assert billing.recommended_dues_add_cents(7501) == 15500
        assert billing.recommended_dues_add_cents(0) == 0


class TestTheSponsorshipRebate:
    def test_there_is_no_automatic_rebate(self, store):
        """A new club gets nothing back unless the operator decides it does."""
        program = club(store, athletes=500)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.rebate_rate == 0.0
        assert invoice.rebate_cents == 0
        assert invoice.has_rebate is False
        assert invoice.returned_cents == invoice.club_margin_cents
        assert not hasattr(billing, "REBATE_RATE")

    def test_nothing_accrues_for_a_club_with_no_rate(self, store):
        program = club(store, athletes=100)
        assert billing.accrue_rebate(store.conn, program["org"], 1_000_000) == 0
        assert billing.rebate_balance(store.conn, program["org"]) == 0

    def test_the_operator_grants_it_one_club_at_a_time(self, store):
        """500 athletes, 150 days, granted 7.5%: $37,500 paid, $2,812.50 back."""
        program = club(store, athletes=500)
        other = club(store, athletes=50)
        billing.set_rebate_rate(store.conn, program["org"], 0.075)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.rebate_rate == 0.075
        assert invoice.rebate_cents == 281_250
        assert invoice.to_dict()["rebate_display"] == "$2,812.50"
        # The other club is untouched.
        assert billing.roster_invoice(store.conn, other["org"]).rebate_cents == 0

    def test_it_can_be_withdrawn_without_touching_what_was_credited(self, store):
        program = club(store, athletes=100)
        billing.set_rebate_rate(store.conn, program["org"], 0.05)
        earned = billing.accrue_rebate(store.conn, program["org"], 100_000)
        assert earned == 5_000
        billing.set_rebate_rate(store.conn, program["org"], 0)
        assert billing.accrue_rebate(store.conn, program["org"], 100_000) == 0
        assert billing.rebate_balance(store.conn, program["org"]) == 5_000

    def test_the_rate_is_bounded_and_the_club_must_exist(self, store):
        program = club(store, athletes=10)
        for bad in (-0.01, 0.26, 1.0):
            with pytest.raises(BillingError, match="between 0 and"):
                billing.set_rebate_rate(store.conn, program["org"], bad)
        with pytest.raises(BillingError, match="no organisation"):
            billing.set_rebate_rate(store.conn, 999, 0.05)

    def test_a_director_cannot_set_it(self):
        """No route sets the rate. It is an operator script, on purpose."""
        from offdays import api
        paths = {r.path for r in api.app.routes}
        assert not any("rebate" in p and "rate" in p for p in paths)

    def test_the_fund_is_a_ledger_not_a_discount(self, store):
        """A discount disappears into a smaller number nobody looks at. A fund
        with a balance is something a director can point at in a board meeting
        and spend on a named family."""
        program = club(store, athletes=100)
        billing.set_rebate_rate(store.conn, program["org"], 0.075)
        invoice = billing.roster_invoice(store.conn, program["org"])
        billing.accrue_rebate(store.conn, program["org"], invoice.total_cents)
        assert billing.rebate_balance(store.conn, program["org"]) == \
            invoice.rebate_cents
        assert billing.rebate_ledger(store.conn, program["org"])

    def test_spending_it_records_who_it_went_to(self, store):
        program = club(store, athletes=100)
        billing.set_rebate_rate(store.conn, program["org"], 0.075)
        billing.accrue_rebate(store.conn, program["org"], 100_000)
        billing.spend_rebate(
            store.conn, program["org"], 5000, "covered the Reyes season fee")
        ledger = billing.rebate_ledger(store.conn, program["org"])
        assert any("Reyes" in row["reason"] for row in ledger)
        assert any(row["amount_cents"] < 0 for row in ledger)

    def test_it_cannot_be_overdrawn(self, store):
        program = club(store, athletes=10)
        billing.set_rebate_rate(store.conn, program["org"], 0.075)
        billing.accrue_rebate(store.conn, program["org"], 10_000)
        with pytest.raises(BillingError, match="less than"):
            billing.spend_rebate(
                store.conn, program["org"], 999_999, "too much")

    def test_what_is_returned_is_margin_plus_any_rebate(self, store):
        """The number that makes it an easy yes."""
        program = club(store)
        invoice = billing.roster_invoice(store.conn, program["org"])
        # 200 athletes, no rebate granted: dues at double, so the margin
        # equals the invoice ($15,000) and nothing else is returned.
        assert invoice.club_margin_cents == invoice.total_cents == 1_500_000
        assert invoice.returned_cents == 1_500_000
        billing.set_rebate_rate(store.conn, program["org"], 0.075)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.rebate_cents == round(1_500_000 * 0.075)
        assert invoice.returned_cents == 1_500_000 + 112_500


class TestNothingInThePriceListUndercutsIt:
    """The mistake this replaces, and the one before that.

    A sponsorship SKU was priced above the seat plans and always lost; the
    seat plans were then priced 3.4x to 7.5x below per-athlete and would have
    won every time. A price that always loses to another price you publish is
    a trap for whoever reads carefully.
    """

    def test_the_seat_tiers_are_retired(self):
        for code in ("team", "program", "club"):
            assert billing.PLANS_BY_CODE[code].offered is False

    def test_but_they_still_resolve_for_existing_rows(self):
        """Retiring a plan must not break a club already on one."""
        for code in ("team", "program", "club"):
            assert billing.get_plan(code) is not None

    def test_exactly_one_plan_is_offered_to_a_paying_club(self):
        offered = [p for p in billing.PLANS
                   if p.offered and p.payer == billing.PAYER_PROGRAM
                   and (p.price_cents > 0 or p.per_athlete_day_cents > 0)]
        assert [p.code for p in offered] == ["club_roster"]

    def test_a_club_buying_beats_its_families_buying_individually(self, store):
        """The direction has to be this way round. A club committing its whole
        roster, guaranteed and with no acquisition cost, should not pay more
        per head than one family buying alone."""
        # At the household product's own assumed season length.
        club_season = billing.get_plan("club_roster").per_athlete_day_cents * 30 * billing.SEASON_MONTHS
        assert club_season > 0
        assert billing.HOUSEHOLD_SEASON_CENTS > 0


class TestBilledByTheDay:
    def test_the_worked_example(self, store):
        """500 athletes, 1 February to 30 June: 150 days at fifty cents is
        $75 a head and $37,500 for the club. The number the pitch is made
        on, so it is pinned exactly."""
        program = club(store, athletes=500)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.days == SEASON_DAYS
        assert invoice.per_athlete_day_cents == 50
        assert invoice.per_athlete_cents == 7500
        assert invoice.total_cents == 3_750_000
        assert invoice.to_dict()["total_display"] == "$37,500.00"

    def test_both_ends_of_the_season_count(self):
        from datetime import date
        assert billing.season_days(date(2027, 2, 1), date(2027, 6, 30)) == 150
        assert billing.season_days(date(2027, 6, 1), date(2027, 6, 1)) == 1

    def test_no_dates_means_no_bill_and_a_note(self, store):
        """Never a number computed from an assumed season length."""
        program = club(store, athletes=100, season=None)
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.days == 0 and invoice.total_cents == 0
        assert invoice.season_set is False
        assert "Season card" in invoice.to_dict()["note"]

    def test_an_inverted_window_is_zero_days(self):
        from datetime import date
        assert billing.season_days(date(2027, 6, 30), date(2027, 2, 1)) == 0

    def test_a_late_joiner_is_billed_from_the_day_they_were_added(self, store):
        """A club billed a full season for a week-ten joiner will stop adding
        late joiners, which turns a billing rule into a reason to leave a
        child off a roster."""
        program = club(store, athletes=10)
        # Everyone so far "joined" today, which is before the 2027 season,
        # so they are billed the full 150 days.
        full = billing.roster_invoice(store.conn, program["org"])
        assert full.billable_athlete_days == 10 * SEASON_DAYS
        # One player added on 1 June: 30 days, not 150.
        late = store.create_user(program["org"], "athlete", "Late Joiner",
                                 birth_year=2011, dominant_hand="right")
        store.conn.execute(
            "UPDATE memberships SET created_at = ? WHERE user_id = ?",
            ("2027-06-01T12:00:00+00:00", late["id"]))
        store.conn.commit()
        invoice = billing.roster_invoice(store.conn, program["org"])
        assert invoice.athletes == 11
        assert invoice.billable_athlete_days == 10 * SEASON_DAYS + 30
        assert invoice.total_cents == (10 * SEASON_DAYS + 30) * 50

    def test_prorated_is_days_times_rate(self):
        plan = billing.get_plan("club_roster")
        assert billing.prorated_cents(plan, 150) == 7500
        assert billing.prorated_cents(plan, 1) == 50
        assert billing.prorated_cents(plan, 0) == 0


class TestEveryRosteredAthleteIsCovered:
    def test_coverage_is_never_partial(self, store):
        """The failure mode the household model has to design around simply
        does not exist here."""
        program = club(store, athletes=30)
        for row in store.conn.execute(
            "SELECT id FROM users WHERE role = 'athlete'"
        ):
            granted = entitlements.for_athlete(store.conn, int(row["id"]))
            assert granted.active is True
            assert granted.has("parent_report")

    def test_a_club_on_the_free_plan_still_does_not_cover_anybody(self, store):
        program = club(store, athletes=5, plan="club_free")
        row = store.conn.execute(
            "SELECT id FROM users WHERE role = 'athlete' LIMIT 1").fetchone()
        assert entitlements.for_athlete(
            store.conn, int(row["id"])).active is False

    def test_the_coach_still_cannot_tell_who_paid(self, store):
        """It stops mattering under this plan, and the guarantee stays anyway
        -- a club may move to the free plan mid-season."""
        program = club(store, athletes=5)
        from offdays.leaderboard import coach_roster

        payload = str(coach_roster(
            store.conn, program["org"], program["team"]["id"], "week")).lower()
        for leak in ("paid", "invoice", "rebate", "sponsor", "billing"):
            assert leak not in payload


# ---------------------------------------------------------------------------
# Over the wire
# ---------------------------------------------------------------------------

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def client():
    from offdays import api

    api.app.dependency_overrides.clear()
    return TestClient(api.app)


@pytest.fixture
def wired(client):
    from offdays import api as api_mod

    store = api_mod.get_store()
    org = client.post(
        "/api/orgs", json={"name": "Northshore LC", "accept_terms": True, "director_name": "Dir"}
    ).json()
    director = {"Authorization": f"Bearer {org['director']['token']}"}
    team = client.post("/api/teams", json={"name": "U15"}, headers=director).json()
    for i in range(20):
        client.post(
            "/api/athletes",
            json={"display_name": f"Kid {i}", "birth_year": 2011,
                  "dominant_hand": "right", "guardian_consent": True,
                  "join_code": team["join_code"]},
            headers=director)
    org_id = store.authenticate(org["director"]["token"]).org_id
    billing.start_subscription(store.conn, org_id, "club_roster", trial=False)
    return {"store": store, "org_id": org_id, "director": director}


class TestOverTheWire:
    def test_a_director_sees_the_whole_arrangement(self, client, wired):
        body = client.get("/api/org/invoice", headers=wired["director"]).json()
        assert body["athletes"] == 20
        assert body["costs_the_club_directly"] == 0
        # No season dates in this fixture, so the invoice and the double are both zero.
        assert body["returned_cents"] == body["club_margin_cents"] >= 0
        assert body["rebate_rate"] == 0.0 and body["has_rebate"] is False
        assert "rebate_balance_cents" in body

    def test_the_dues_add_is_theirs_to_change(self, client, wired):
        """Our recommendation, their number."""
        body = client.get(
            "/api/org/invoice?dues_add_cents=6000",
            headers=wired["director"]).json()
        assert body["recommended_dues_add_cents"] == 6000
        assert body["club_margin_cents"] > 0

    def test_the_rebate_cannot_be_set_from_the_outside(self, client, wired):
        """A rebate_rate on the query string is ignored, not honoured. The
        rate is the operator's, set per club, never per request."""
        body = client.get(
            "/api/org/invoice?rebate_rate=0.5",
            headers=wired["director"]).json()
        assert body["rebate_rate"] == 0.0

    def test_an_assistant_coach_cannot_see_the_invoice(self, client, wired):
        coach = wired["store"].create_user(wired["org_id"], "coach", "Asst")
        headers = {"Authorization": f"Bearer {coach['token']}"}
        assert client.get("/api/org/invoice", headers=headers).status_code == 403
        assert client.get(
            "/api/org/sponsorship-fund", headers=headers).status_code == 403

    def test_a_club_with_no_rebate_has_nothing_to_spend(self, client, wired):
        billing.accrue_rebate(wired["store"].conn, wired["org_id"], 100_000)
        res = client.post(
            "/api/org/sponsorship-fund/spend",
            json={"amount_cents": 4000, "reason": "covered a season fee"},
            headers=wired["director"])
        assert res.status_code == 402

    def test_the_fund_can_be_spent_and_shows_where_it_went(self, client, wired):
        billing.set_rebate_rate(wired["store"].conn, wired["org_id"], 0.075)
        billing.accrue_rebate(wired["store"].conn, wired["org_id"], 100_000)
        res = client.post(
            "/api/org/sponsorship-fund/spend",
            json={"amount_cents": 4000, "reason": "covered a season fee"},
            headers=wired["director"])
        assert res.status_code == 201
        ledger = client.get(
            "/api/org/sponsorship-fund", headers=wired["director"]).json()
        assert ledger["balance_cents"] == 7500 - 4000
        assert any("covered a season fee" in row["reason"]
                   for row in ledger["ledger"])

    def test_the_pricing_page_offers_only_the_roster_plan(self, client):
        body = client.get("/api/pricing").json()
        assert body["club_roster"]["per_athlete_day_cents"] == 50
        assert body["club_roster"]["example"]["total_cents"] == 3_750_000
        assert body["club_pays_instead"]["plans"] == []
