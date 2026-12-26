"""Plans, seats, and entitlements.

Billing for youth sports has one rule that overrides the rest: **an adult's
payment problem must never stop a child from training.** A lapsed card is a
conversation with the club treasurer, not a reason to lock a fourteen-year-old
out of their wall-ball streak or to hide a load warning from the coach
responsible for them.

So enforcement is deliberately asymmetric. Growth is gated -- adding athletes,
teams, and staff stops when a program is over its plan or past due. Everything
already in flight keeps working: athletes train, coaches see their rosters,
parents keep their portal, and safety advisories keep flowing. A program that
stops paying stops *growing*, and someone calls them.

There is no payment processor wired in here. `Gateway` is the seam one drops
into, and `ManualGateway` -- record what happened, charge nothing -- is what
runs until then, which is also what a club paying by invoice actually needs.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol
from . import clock

TRIAL_DAYS = 30

# What a new program is put on at sign-up: the club plan. Fifty cents per
# rostered athlete per day of the season the director sets, nothing else.
# There is no trial because there is nothing to trial into -- the price is
# the price from day one, and the invoice is zero until the season dates
# are set. The old seat-tier plans (Team / Program / Club) are kept for
# programs that were on them; no new program lands there.
TRIAL_PLAN = "club_roster"
SIGNUP_PLAN = TRIAL_PLAN

# How far a program may exceed its seat count before adding more is blocked.
# A few over at the start of a season is a roster still being built, not abuse.
SEAT_GRACE = 3


class BillingError(Exception):
    """An action that the program's current plan does not permit."""


#: Who the invoice goes to.
PAYER_PROGRAM = "program"     # the club is billed for seats
PAYER_HOUSEHOLD = "household"  # the club is billed nothing; families opt in


@dataclass(frozen=True)
class Plan:
    code: str
    name: str
    price_cents: int                 # per month
    included_seats: int              # billable athletes included
    extra_seat_cents: int            # per athlete per month beyond that
    max_teams: int                   # 0 means unlimited
    max_staff: int                   # 0 means unlimited
    blurb: str = ""
    payer: str = PAYER_PROGRAM
    #: Per rostered athlete, per day of the season. The model this product
    #: actually sells on; `price_cents` stays for the legacy seat plans. A
    #: season is the inclusive span between the dates the director set, so
    #: 500 athletes from 1 February to 30 June is 150 days, $75 a head,
    #: $37,500.
    per_athlete_day_cents: int = 0
    #: Retired plans stay resolvable so existing rows keep working, and stay
    #: out of anything a club is shown. See RETIRED_NOTE.
    offered: bool = True

    @property
    def is_free(self) -> bool:
        return self.price_cents == 0

    def seat_cost_cents(self, athletes: int) -> int:
        extra = max(0, athletes - self.included_seats)
        return self.price_cents + extra * self.extra_seat_cents

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "price_cents": self.price_cents,
            "price_display": (
                f"${self.per_athlete_day_cents / 100:.2f} per athlete per day"
                if self.per_athlete_day_cents
                else f"${self.price_cents / 100:,.0f}/mo" if self.price_cents else "Free"),
            "per_athlete_day_cents": self.per_athlete_day_cents,
            "included_seats": self.included_seats,
            "extra_seat_cents": self.extra_seat_cents,
            "max_teams": self.max_teams,
            "max_staff": self.max_staff,
            "blurb": self.blurb,
        }


# Priced per program per month. Seats are *athletes*, because that is the unit
# a club budgets in and the number a director already knows.
PLANS: tuple[Plan, ...] = (
    Plan(
        code="family",
        name="Family",
        # Priced at zero for now. The whole product works for a family the day
        # they sign up, and what they eventually pay is a business decision
        # that has not been made -- so it is set here rather than assumed
        # anywhere else in the code.
        price_cents=0,
        # A household, with room for siblings and a generous margin.
        included_seats=6,
        extra_seat_cents=0,
        max_teams=1,
        max_staff=1,
        blurb=(
            "One family, running it themselves. A parent takes the coach's "
            "place: they set the training, write the recognition, and see "
            "everything."
        ),
    ),
    Plan(
        code="free",
        name="Single Team",
        price_cents=0,
        included_seats=25,
        extra_seat_cents=0,
        max_teams=1,
        max_staff=2,
        blurb="One team, up to 25 athletes. Everything works; nothing expires.",
    ),
    Plan(
        code="team",
        offered=False,
        name="Team",
        price_cents=4900,
        included_seats=60,
        extra_seat_cents=100,
        max_teams=3,
        max_staff=6,
        blurb="A school programme or a single travel club.",
    ),
    Plan(
        code="program",
        offered=False,
        name="Program",
        price_cents=14900,
        included_seats=200,
        extra_seat_cents=80,
        max_teams=12,
        max_staff=25,
        blurb="Multiple age groups under one athletic department.",
    ),
    Plan(
        code="club_roster",
        name="Club",
        # Per rostered athlete, per day. A club funds it by adding a line to
        # its own season fee -- so the money still comes from parents, but
        # through the channel they already pay through, at the moment they
        # are already paying, with no second checkout and no chasing.
        #
        # Per day rather than per season because seasons are not one length:
        # a six-week summer programme and a five-month club year are the
        # same product and should not cost the same. Per athlete rather than
        # seat tiers because a club adding a line to dues needs to know
        # exactly what it owes per player.
        price_cents=0,
        per_athlete_day_cents=50,
        included_seats=0,
        extra_seat_cents=0,
        max_teams=0,
        max_staff=0,
        payer=PAYER_PROGRAM,
        blurb=(
            "Every rostered athlete, fifty cents a day for the season the "
            "director sets, billed to the club. Most clubs cover it by adding "
            "a line to their own season dues."
        ),
    ),
    Plan(
        code="club_free",
        name="Club",
        # Nothing, and unlimited, on purpose. A director should be able to say
        # yes without a budget line, a procurement cycle, or a board meeting --
        # those are what actually kill a youth-sports pilot, not price.
        #
        # The coaching product is complete at zero paying parents, so a club
        # here is never running a degraded version of anything while it waits
        # for families to opt in. See entitlements.py for why that is
        # structural rather than generous.
        price_cents=0,
        included_seats=0,       # unlimited; see `seat_limit`
        extra_seat_cents=0,
        max_teams=0,
        max_staff=0,
        payer=PAYER_HOUSEHOLD,
        blurb=(
            "Free for the club, for ever. Unlimited teams, staff and athletes. "
            "Parents who want the parent product buy it for their own child; "
            "everything a coach or an athlete needs is included."
        ),
    ),
    Plan(
        code="club",
        offered=False,
        name="Club",
        price_cents=39900,
        included_seats=600,
        extra_seat_cents=55,
        max_teams=0,
        max_staff=0,
        blurb="Large clubs and districts. Unlimited teams and staff.",
    ),
)

PLANS_BY_CODE = {p.code: p for p in PLANS}
FREE_PLAN = PLANS_BY_CODE["free"]


def get_plan(code: str) -> Plan:
    plan = PLANS_BY_CODE.get(code)
    if plan is None:
        raise BillingError(f"unknown plan: {code!r}")
    return plan


# ---------------------------------------------------------------------------
# Subscription state
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Usage:
    athletes: int = 0
    teams: int = 0
    staff: int = 0


@dataclass
class Subscription:
    org_id: int
    plan: Plan
    status: str = "trialing"
    seats_purchased: int = 0
    trial_ends_at: str | None = None
    period_start: str = ""
    period_end: str = ""
    usage: Usage = field(default_factory=Usage)

    @property
    def trial_days_left(self) -> int | None:
        if self.status != "trialing" or not self.trial_ends_at:
            return None
        try:
            ends = datetime.fromisoformat(self.trial_ends_at)
        except ValueError:
            return None
        return max(0, (ends.date() - clock.today()).days)

    @property
    def unlimited_seats(self) -> bool:
        """Plans with no seat count to be over.

        A household-paid plan does not meter the club at all -- metering a
        club that is not being charged would be pure friction, stopping a
        director importing their roster to protect revenue that does not
        exist.

        A per-athlete plan has no ceiling by construction: you cannot exceed a
        seat allowance when every athlete *is* a seat. Without this the roster
        plan blocked growth at four athletes, because `included_seats` is zero
        for a plan that does not use it -- which would have broken every club
        on the model this product sells.
        """
        return (self.plan.payer == PAYER_HOUSEHOLD
                or self.plan.per_athlete_day_cents > 0)

    @property
    def seat_limit(self) -> int:
        """Seats the program may fill: whatever the plan includes, or more if
        they have deliberately bought extra."""
        if self.unlimited_seats:
            return 10 ** 9
        return max(self.plan.included_seats, self.seats_purchased)

    @property
    def seats_remaining(self) -> int:
        return max(0, self.seat_limit - self.usage.athletes)

    @property
    def over_seats(self) -> bool:
        if self.unlimited_seats:
            return False
        return self.usage.athletes > self.seat_limit + SEAT_GRACE

    @property
    def can_grow(self) -> bool:
        """Whether the program may add anything new.

        Note what this does *not* gate: training, viewing, coaching, or safety
        advisories. Only growth.
        """
        if self.status == "canceled":
            return False
        if self.status == "past_due":
            return False
        return not self.over_seats

    @property
    def monthly_cents(self) -> int:
        if self.unlimited_seats:
            return 0
        return self.plan.seat_cost_cents(max(self.usage.athletes, self.plan.included_seats))

    def to_dict(self) -> dict[str, Any]:
        return {
            "org_id": self.org_id,
            "plan": self.plan.to_dict(),
            "status": self.status,
            "trial_days_left": self.trial_days_left,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "usage": {
                "athletes": self.usage.athletes,
                "teams": self.usage.teams,
                "staff": self.usage.staff,
            },
            "seat_limit": self.seat_limit,
            "seats_remaining": None if self.unlimited_seats else self.seats_remaining,
            "payer": self.plan.payer,
            "over_seats": self.over_seats,
            "can_grow": self.can_grow,
            "monthly_cents": self.monthly_cents,
            "monthly_display": f"${self.monthly_cents / 100:,.2f}",
        }


def measure_usage(conn: sqlite3.Connection, org_id: int) -> Usage:
    """What the program is actually using right now.

    Athletes are counted from memberships rather than sessions: a club is
    billed for the roster it maintains, not for how much any individual
    trained, and billing that punishes a quiet week would be a strange
    incentive to build into a training product.
    """
    def count(sql: str) -> int:
        return int(conn.execute(sql, (org_id,)).fetchone()[0])

    return Usage(
        athletes=count(
            "SELECT COUNT(*) FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.org_id = ? AND m.role = 'athlete' AND m.active = 1 AND u.active = 1"
        ),
        teams=count("SELECT COUNT(*) FROM teams WHERE org_id = ?"),
        staff=count(
            "SELECT COUNT(*) FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.org_id = ? AND m.role IN ('coach','director') "
            "AND m.active = 1 AND u.active = 1"
        ),
    )


def get_subscription(conn: sqlite3.Connection, org_id: int) -> Subscription:
    """The program's subscription, defaulting to the free plan.

    A program with no row is not broken and is not blocked; it is on the free
    plan. Requiring a billing record before anyone can train would make the
    first five minutes of the product about payment.
    """
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE org_id = ?", (org_id,)
    ).fetchone()
    usage = measure_usage(conn, org_id)

    if row is None:
        start = _now()
        return Subscription(
            org_id=org_id,
            plan=FREE_PLAN,
            status="active",
            period_start=_iso(start),
            period_end=_iso(start + timedelta(days=30)),
            usage=usage,
        )

    plan = PLANS_BY_CODE.get(row["plan_code"], FREE_PLAN)
    subscription = Subscription(
        org_id=org_id,
        plan=plan,
        status=row["status"],
        seats_purchased=int(row["seats_purchased"]),
        trial_ends_at=row["trial_ends_at"],
        period_start=row["period_start"],
        period_end=row["period_end"],
        usage=usage,
    )

    # A trial that has run out is past due, not indefinitely free.
    if subscription.status == "trialing" and subscription.trial_days_left == 0:
        subscription.status = "past_due"
    return subscription


def start_subscription(
    conn: sqlite3.Connection,
    org_id: int,
    plan_code: str,
    *,
    trial: bool = True,
    seats: int = 0,
    actor: str = "system",
) -> Subscription:
    plan = get_plan(plan_code)
    now = _now()
    trial_ends = _iso(now + timedelta(days=TRIAL_DAYS)) if trial and not plan.is_free else None

    conn.execute(
        "INSERT INTO subscriptions(org_id, plan_code, status, seats_purchased, "
        "trial_ends_at, period_start, period_end, updated_at) VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(org_id) DO UPDATE SET plan_code=excluded.plan_code, "
        "  status=excluded.status, seats_purchased=excluded.seats_purchased, "
        "  trial_ends_at=excluded.trial_ends_at, period_end=excluded.period_end, "
        "  updated_at=excluded.updated_at",
        (
            org_id, plan.code,
            "trialing" if trial_ends else "active",
            seats, trial_ends, _iso(now), _iso(now + timedelta(days=30)), _iso(now),
        ),
    )
    record_event(
        conn, org_id, "plan_change",
        f"Moved to {plan.name} by {actor}", seats=seats,
    )
    conn.commit()
    return get_subscription(conn, org_id)


def set_status(
    conn: sqlite3.Connection, org_id: int, status: str, actor: str = "system"
) -> Subscription:
    if status not in ("trialing", "active", "past_due", "canceled"):
        raise BillingError(f"unknown status: {status!r}")
    conn.execute(
        "UPDATE subscriptions SET status = ?, updated_at = ? WHERE org_id = ?",
        (status, _iso(_now()), org_id),
    )
    record_event(conn, org_id, "status_change", f"{status} ({actor})")
    conn.commit()
    return get_subscription(conn, org_id)


def record_event(
    conn: sqlite3.Connection,
    org_id: int,
    kind: str,
    detail: str = "",
    amount_cents: int = 0,
    seats: int = 0,
) -> None:
    conn.execute(
        "INSERT INTO billing_events(org_id, kind, detail, amount_cents, seats, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (org_id, kind, detail, amount_cents, seats, _iso(_now())),
    )


def history(conn: sqlite3.Connection, org_id: int, limit: int = 50) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT kind, detail, amount_cents, seats, created_at FROM billing_events "
            "WHERE org_id = ? ORDER BY created_at DESC LIMIT ?",
            (org_id, limit),
        )
    ]


# ---------------------------------------------------------------------------
# Entitlements
# ---------------------------------------------------------------------------

def check_can_add_athletes(
    conn: sqlite3.Connection, org_id: int, count: int = 1
) -> None:
    """Raise if adding `count` athletes would exceed what the plan allows."""
    subscription = get_subscription(conn, org_id)

    if subscription.status == "canceled":
        raise BillingError(
            "This program's subscription is canceled. Existing athletes keep "
            "training; reactivate the plan to add new ones."
        )
    if subscription.status == "past_due":
        raise BillingError(
            "This program's payment is overdue. Nobody has been locked out and "
            "training continues as normal, but new athletes cannot be added "
            "until it is settled."
        )

    projected = subscription.usage.athletes + count
    if projected > subscription.seat_limit + SEAT_GRACE:
        need = projected - subscription.seat_limit
        raise BillingError(
            f"{subscription.plan.name} includes {subscription.seat_limit} athletes "
            f"and this program has {subscription.usage.athletes}. Adding {count} "
            f"needs {need} more seat{'s' if need != 1 else ''}, so upgrade the plan "
            "or remove inactive athletes."
        )


def check_can_add_team(conn: sqlite3.Connection, org_id: int) -> None:
    subscription = get_subscription(conn, org_id)
    plan = subscription.plan
    if not subscription.can_grow:
        raise BillingError(
            "This program cannot add teams until its billing is up to date. "
            "Existing teams are unaffected."
        )
    if plan.max_teams and subscription.usage.teams >= plan.max_teams:
        raise BillingError(
            f"{plan.name} includes {plan.max_teams} "
            f"team{'s' if plan.max_teams != 1 else ''}. Upgrade to add more."
        )


def check_can_add_staff(conn: sqlite3.Connection, org_id: int) -> None:
    subscription = get_subscription(conn, org_id)
    plan = subscription.plan
    if not subscription.can_grow:
        raise BillingError(
            "This program cannot add staff until its billing is up to date."
        )
    if plan.max_staff and subscription.usage.staff >= plan.max_staff:
        raise BillingError(
            f"{plan.name} includes {plan.max_staff} staff accounts. Upgrade to add more."
        )


def quote(conn: sqlite3.Connection, org_id: int, plan_code: str) -> dict[str, Any]:
    """What a given plan would cost this program at its current size."""
    plan = get_plan(plan_code)
    usage = measure_usage(conn, org_id)
    billable = max(usage.athletes, 0)
    extra = max(0, billable - plan.included_seats)
    total = plan.seat_cost_cents(billable)

    fits = (
        (not plan.max_teams or usage.teams <= plan.max_teams)
        and (not plan.max_staff or usage.staff <= plan.max_staff)
    )
    return {
        "plan": plan.to_dict(),
        "athletes": billable,
        "included_seats": plan.included_seats,
        "extra_seats": extra,
        "base_cents": plan.price_cents,
        "extra_cents": extra * plan.extra_seat_cents,
        "total_cents": total,
        "total_display": f"${total / 100:,.2f}",
        "per_athlete_display": (
            f"${total / billable / 100:,.2f}" if billable else "–"
        ),
        "fits_current_usage": fits,
    }


def recommend(conn: sqlite3.Connection, org_id: int) -> str:
    """The cheapest plan that actually fits this program."""
    usage = measure_usage(conn, org_id)
    for plan in PLANS:
        seats_ok = usage.athletes <= plan.included_seats
        teams_ok = not plan.max_teams or usage.teams <= plan.max_teams
        staff_ok = not plan.max_staff or usage.staff <= plan.max_staff
        if seats_ok and teams_ok and staff_ok:
            return plan.code
    return PLANS[-1].code


# ---------------------------------------------------------------------------
# Payment gateway seam
# ---------------------------------------------------------------------------

class Gateway(Protocol):
    """Where a payment processor plugs in.

    Kept as a protocol so the billing model above stays testable without
    network access or a vendor account, and so the choice of processor is a
    late decision rather than one baked through the codebase.
    """

    def charge(self, org_id: int, amount_cents: int, description: str) -> dict[str, Any]:
        ...


class ManualGateway:
    """Records the charge without taking payment.

    The default, and not a placeholder: youth clubs overwhelmingly pay by
    invoice or purchase order, so "raise it, mark it paid when the cheque
    clears" is the real workflow for most of them.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def charge(self, org_id: int, amount_cents: int, description: str) -> dict[str, Any]:
        record_event(self.conn, org_id, "invoice", description, amount_cents=amount_cents)
        self.conn.commit()
        return {
            "captured": False,
            "amount_cents": amount_cents,
            "note": "Recorded as an invoice. No card was charged.",
        }


def backfill_subscriptions(conn: sqlite3.Connection) -> int:
    """Give programs that predate billing a plan that fits what they already run.

    Retroactively paywalling an existing customer -- telling a club with six
    teams that they are now on a one-team plan -- is the wrong way to introduce
    billing to people already using the thing.
    """
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subscriptions'"
    ).fetchone():
        return 0

    made = 0
    for row in conn.execute(
        "SELECT id FROM organizations WHERE id NOT IN (SELECT org_id FROM subscriptions)"
    ).fetchall():
        start_subscription(
            conn, row["id"], recommend(conn, row["id"]),
            trial=False, actor="migration",
        )
        made += 1
    return made


def run_billing_cycle(
    conn: sqlite3.Connection, gateway: Gateway | None = None, today: date | None = None
) -> list[dict[str, Any]]:
    """Raise this period's charge for every paid program whose period has ended."""
    today = today or clock.today()
    gateway = gateway or ManualGateway(conn)
    raised = []

    for row in conn.execute(
        "SELECT org_id FROM subscriptions WHERE status IN ('active','trialing')"
    ).fetchall():
        subscription = get_subscription(conn, row["org_id"])
        if subscription.plan.is_free:
            continue
        try:
            period_end = datetime.fromisoformat(subscription.period_end).date()
        except ValueError:
            continue
        if period_end > today:
            continue

        amount = subscription.monthly_cents
        result = gateway.charge(
            subscription.org_id, amount,
            f"{subscription.plan.name}: {subscription.usage.athletes} athletes",
        )
        conn.execute(
            "UPDATE subscriptions SET period_start = ?, period_end = ?, "
            "status = CASE WHEN status = 'trialing' THEN 'active' ELSE status END, "
            "updated_at = ? WHERE org_id = ?",
            (
                _iso(_now()), _iso(_now() + timedelta(days=30)),
                _iso(_now()), subscription.org_id,
            ),
        )
        raised.append({"org_id": subscription.org_id, "amount_cents": amount, **result})

    conn.commit()
    return raised

# ---------------------------------------------------------------------------
# What a parent pays, under a club-free plan
#
# Priced against what a youth-sports family is already spending rather than
# against what the software costs to run. A club season runs into four figures;
# an add-on that a parent has to think about is an add-on they decline, so this
# sits at the level of a couple of coffees and is charged once a season rather
# than monthly.
#
# Seasonal, not monthly, for three reasons. Youth sports is seasonal and
# parents already budget that way. Monthly billing invites a cancellation
# decision twelve times a year instead of two. And a monthly card failure in
# February would put a support burden on a club that is paying nothing.
# ---------------------------------------------------------------------------

#: One season, in months. Five covers a typical club season with the shoulder
#: weeks either side.
SEASON_MONTHS = 5

#: Per athlete, per season. The second child in a household is discounted and
#: the third onward is free: a family with three children in a club is already
#: the one paying the most, and charging them three times over is how a
#: product acquires a reputation among exactly the parents who talk to other
#: parents.
HOUSEHOLD_SEASON_CENTS = 2900
HOUSEHOLD_SIBLING_CENTS = 1900
HOUSEHOLD_FREE_FROM_CHILD = 3

#: For a family that would rather pay monthly. Deliberately worse value than a
#: season, and deliberately not much worse -- a punitive gap would just read as
#: a trap.
HOUSEHOLD_MONTHLY_CENTS = 800

# There is deliberately no separate sponsorship price. Pricing one was a
# mistake worth recording: at $19 an athlete it came out between 2.5x and 5.7x
# more expensive than simply buying the seat-metered plan that fits the same
# roster, so no club would ever rationally have chosen it. A club that wants to
# cover its families buys Team, Program or Club -- those plans include the
# parent product for every athlete in them, which is what paying for seats
# should mean. Sponsorship survives as a mechanism for a club-free program
# quietly covering particular families, and costs that program nothing.

#: How a family got their entitlement.
SOURCE_PAID = "paid"
SOURCE_SPONSORED = "sponsored"
SOURCE_HARDSHIP = "hardship"
SOURCE_TRIAL = "trial"

#: A new family gets the parent product for a season's first weeks without
#: paying, so the monthly report they are being asked to buy is one they have
#: actually read.
HOUSEHOLD_TRIAL_DAYS = 21


def household_price_cents(child_index: int) -> int:
    """Season price for the nth child in one household, 1-based."""
    if child_index >= HOUSEHOLD_FREE_FROM_CHILD:
        return 0
    return HOUSEHOLD_SEASON_CENTS if child_index <= 1 else HOUSEHOLD_SIBLING_CENTS


def household_quote(children: int) -> dict[str, Any]:
    """What a household with this many athletes would pay for a season."""
    lines = [
        {"child": i + 1, "cents": household_price_cents(i + 1)}
        for i in range(max(0, children))
    ]
    total = sum(line["cents"] for line in lines)
    return {
        "children": children,
        "lines": lines,
        "season_total_cents": total,
        "season_total_display": f"${total / 100:,.2f}",
        "monthly_alternative_cents": HOUSEHOLD_MONTHLY_CENTS * max(0, children),
        "per_month_equivalent_cents": round(total / SEASON_MONTHS) if children else 0,
    }


def household_subscription(
    conn: sqlite3.Connection, athlete_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM household_subscriptions WHERE athlete_id = ?",
        (athlete_id,),
    ).fetchone()
    return dict(row) if row else None


def start_household(
    conn: sqlite3.Connection,
    athlete_id: int,
    *,
    source: str = SOURCE_PAID,
    days: int | None = None,
    actor: str = "system",
    today: date | None = None,
) -> dict[str, Any]:
    """Give this child's family the parent product.

    Per athlete rather than per guardian: a household with two children in
    different clubs is one family and two entitlements, and a guardian-level
    subscription would have to invent an answer for which club it applied to.
    """
    if source not in (SOURCE_PAID, SOURCE_SPONSORED, SOURCE_HARDSHIP,
                      SOURCE_TRIAL):
        raise BillingError(f"unknown entitlement source: {source!r}")

    today = today or clock.today()
    span = days if days is not None else (
        HOUSEHOLD_TRIAL_DAYS if source == SOURCE_TRIAL else SEASON_MONTHS * 30
    )
    end = today + timedelta(days=span)
    conn.execute(
        "INSERT INTO household_subscriptions(athlete_id, source, status, "
        "  period_start, period_end, updated_at) VALUES (?,?,'active',?,?,?) "
        "ON CONFLICT(athlete_id) DO UPDATE SET source = excluded.source, "
        "  status = 'active', period_start = excluded.period_start, "
        "  period_end = excluded.period_end, updated_at = excluded.updated_at",
        (athlete_id, source, today.isoformat(), end.isoformat(), _iso(_now())),
    )
    conn.commit()
    return household_subscription(conn, athlete_id) or {}


def grant_hardship(
    conn: sqlite3.Connection, athlete_id: int, actor: str = "self"
) -> dict[str, Any]:
    """The parent product, free, no questions, no coach involved.

    Self-service and silent by design. A family that has to ask their child's
    coach for a discount is a family that will not ask, and this product
    already promises it does not score what a household can afford -- a
    hardship path that ran through the club would make that promise hollow.

    Indistinguishable from a paid entitlement everywhere a coach can see, which
    is the point rather than a side effect.
    """
    return start_household(
        conn, athlete_id, source=SOURCE_HARDSHIP,
        days=SEASON_MONTHS * 30, actor=actor,
    )


def sponsor_athletes(
    conn: sqlite3.Connection, org_id: int, athlete_ids: list[int] | None = None
) -> int:
    """Cover the parent product for particular athletes, free.

    For a club-free program that wants to quietly cover some families -- the
    scaled-up version of the hardship path, decided by a director who knows
    their community rather than by a family having to ask.

    A club that wants to cover *everybody* should buy a seat plan instead;
    those include the parent product by definition. This is not a cheaper
    route to the same thing, and pricing it as one was wrong.
    """
    if athlete_ids is None:
        athlete_ids = [
            int(r["user_id"])
            for r in conn.execute(
                "SELECT m.user_id FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.org_id = ? AND m.role = 'athlete' AND m.active = 1 "
                "AND u.active = 1",
                (org_id,),
            )
        ]
    for athlete_id in athlete_ids:
        start_household(conn, athlete_id, source=SOURCE_SPONSORED)
    return len(athlete_ids)


def expire_households(conn: sqlite3.Connection, today: date | None = None) -> int:
    """Lapse households whose season has ended.

    Lapsing is quiet and costs a child nothing: training, safety, consent and
    everything a coach sees carry on untouched. What stops is the parent
    product. Nobody is told, least of all a coach.
    """
    today = (today or clock.today()).isoformat()
    with conn:
        return conn.execute(
            "UPDATE household_subscriptions SET status = 'lapsed' "
            "WHERE status = 'active' AND period_end < ?",
            (today,),
        ).rowcount

# ---------------------------------------------------------------------------
# A club buying for its whole roster
#
# The club is invoiced per rostered athlete per day of its season and covers it by adding
# a line to its own season fee. The money still comes from parents, but through
# the channel they already pay through, at the moment they are already paying:
# no second checkout, no chasing, and no coach explaining a subscription.
#
# It also removes the failure mode the household model has to design around.
# Every athlete is covered, so coverage is never partial and the coach's view
# is never a function of who bought what.
# ---------------------------------------------------------------------------

#: The sponsorship rebate: a share of what a club pays that comes back to it
#: as a balance the director can spend, typically on covering a family who
#: cannot afford the season. There is no automatic rebate. The rate lives on
#: the organisation, defaults to zero, and is set one club at a time by the
#: operator -- a deliberate commercial decision with a name on it, never a
#: line every club gets and never something a director can switch on.
#: Kept as a ledger with a balance rather than netted off the invoice, so it
#: is something a director can point at in a board meeting.
MAX_REBATE_RATE = 0.25


def rebate_rate(conn: sqlite3.Connection, org_id: int) -> float:
    """This club's sponsorship rebate rate. Zero unless the operator set one."""
    row = conn.execute(
        "SELECT COALESCE(sponsorship_rebate_rate, 0) AS r FROM organizations WHERE id = ?",
        (org_id,),
    ).fetchone()
    return float(row["r"]) if row else 0.0


def set_rebate_rate(conn: sqlite3.Connection, org_id: int, rate: float) -> float:
    """Grant (or withdraw, with 0) a club's sponsorship rebate. Operator only."""
    if not 0 <= rate <= MAX_REBATE_RATE:
        raise BillingError(f"the rebate rate must be between 0 and {MAX_REBATE_RATE:.0%}")
    if conn.execute("SELECT 1 FROM organizations WHERE id = ?", (org_id,)).fetchone() is None:
        raise BillingError(f"no organisation with id {org_id}")
    conn.execute(
        "UPDATE organizations SET sponsorship_rebate_rate = ? WHERE id = ?",
        (float(rate), org_id),
    )
    conn.commit()
    return float(rate)


def season_window(conn: sqlite3.Connection, org_id: int) -> tuple[date | None, date | None]:
    """The program's season as two dates, either of which may be unset."""
    row = conn.execute(
        "SELECT COALESCE(season_starts_on, '') AS s, COALESCE(season_ends_on, '') AS e "
        "FROM organizations WHERE id = ?",
        (org_id,),
    ).fetchone()

    def parse(v: str) -> date | None:
        try:
            return date.fromisoformat(v) if v else None
        except ValueError:
            return None

    return (parse(row["s"]), parse(row["e"])) if row else (None, None)


def season_days(starts: date | None, ends: date | None) -> int:
    """Billable days in a season, both ends inclusive.

    Inclusive because that is how a club counts it: a season that starts on
    the first and ends on the thirtieth is thirty days, not twenty-nine. A
    missing or inverted window is zero days, so nothing is billed on a guess.
    """
    if starts is None or ends is None or ends < starts:
        return 0
    return (ends - starts).days + 1


def athlete_days(
    conn: sqlite3.Connection, org_id: int, starts: date | None, ends: date | None
) -> list[tuple[int, int]]:
    """(athlete_id, billable days) for every rostered athlete.

    A player who joins partway through is billed from the day they were
    added, not from the start of the season: a club billed a full season for
    a week-ten joiner will stop adding late joiners, which turns a billing
    rule into a reason to leave a child off a roster.
    """
    if starts is None or ends is None:
        return []
    out = []
    for row in conn.execute(
        "SELECT m.user_id, m.created_at FROM memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.org_id = ? AND m.role = 'athlete' AND m.active = 1 AND u.active = 1",
        (org_id,),
    ):
        try:
            joined = datetime.fromisoformat(row["created_at"]).date()
        except (TypeError, ValueError):
            joined = starts
        first = max(starts, joined)
        out.append((int(row["user_id"]), season_days(first, ends)))
    return out


def _rostered(conn: sqlite3.Connection, org_id: int) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM memberships m JOIN users u ON u.id = m.user_id "
        "WHERE m.org_id = ? AND m.role = 'athlete' AND m.active = 1 "
        "AND u.active = 1",
        (org_id,),
    ).fetchone()[0])


def prorated_cents(plan: Plan, days_left: int) -> int:
    """What one athlete costs for the days left in the season."""
    return max(0, days_left) * plan.per_athlete_day_cents


#: What the club is told to put on each player's season fee, as a multiple of
#: what it owes us per athlete. Their number to set, not ours -- but a
#: recommendation is worth making, because a director who has to invent it
#: will either under-recover or not bother. The owner's rule (2026-12): the
#: program charges at least double, because every athlete gets a training plan
#: for every day between practices. Half the line covers the invoice; the
#: other half stays with the program.
RECOMMENDED_DUES_MULTIPLE = 2


def recommended_dues_add_cents(per_athlete_cents: int) -> int:
    """Twice the per-athlete cost, rounded up to a whole five dollars so it
    reads like a line on a fee schedule rather than a calculation."""
    raw = per_athlete_cents * RECOMMENDED_DUES_MULTIPLE
    return -(-raw // 500) * 500


@dataclass
class RosterInvoice:
    org_id: int
    athletes: int
    season_starts_on: str
    season_ends_on: str
    days: int
    per_athlete_day_cents: int
    #: Sum over athletes of their own billable days (late joiners count less).
    billable_athlete_days: int
    dues_add_cents: int
    #: This club's rate, from the organisation. Zero means no rebate.
    rebate_rate: float = 0.0

    @property
    def per_athlete_cents(self) -> int:
        """A full-season athlete. What the club quotes a parent."""
        return self.days * self.per_athlete_day_cents

    @property
    def total_cents(self) -> int:
        return self.billable_athlete_days * self.per_athlete_day_cents

    @property
    def dues_collected_cents(self) -> int:
        """What the club takes in if it adds the recommended line to its fee."""
        return self.athletes * self.dues_add_cents

    @property
    def club_margin_cents(self) -> int:
        """What is left over after paying us. The club's, to do as it likes
        with -- most will put it alongside the rebate."""
        return self.dues_collected_cents - self.total_cents

    @property
    def rebate_cents(self) -> int:
        """The sponsorship rebate, if the operator granted this club one."""
        return round(self.total_cents * self.rebate_rate)

    @property
    def has_rebate(self) -> bool:
        return self.rebate_rate > 0

    @property
    def returned_cents(self) -> int:
        """Margin plus sponsorship rebate: what the arrangement returns to
        the club. The number that makes this an easy yes, because a director
        is not being asked to find budget."""
        return self.club_margin_cents + self.rebate_cents

    @property
    def season_set(self) -> bool:
        return self.days > 0

    def to_dict(self) -> dict[str, Any]:
        def money(cents: int) -> str:
            return f"${cents / 100:,.2f}"

        return {
            "org_id": self.org_id,
            "athletes": self.athletes,
            "season_starts_on": self.season_starts_on,
            "season_ends_on": self.season_ends_on,
            "season_days": self.days,
            "season_set": self.season_set,
            "per_athlete_day_cents": self.per_athlete_day_cents,
            "per_athlete_cents": self.per_athlete_cents,
            "per_athlete_display": money(self.per_athlete_cents),
            "billable_athlete_days": self.billable_athlete_days,
            "total_cents": self.total_cents,
            "total_display": money(self.total_cents),
            "recommended_dues_add_cents": self.dues_add_cents,
            "dues_collected_cents": self.dues_collected_cents,
            "club_margin_cents": self.club_margin_cents,
            "rebate_rate": self.rebate_rate,
            "has_rebate": self.has_rebate,
            "rebate_cents": self.rebate_cents,
            "rebate_display": money(self.rebate_cents),
            "returned_cents": self.returned_cents,
            "returned_display": money(self.returned_cents),
            "costs_the_club_directly": 0,
            "note": None if self.season_set else (
                "Set the season start and end dates on the Season card; the "
                "invoice is the number of days between them, per athlete."
            ),
        }


def roster_invoice(
    conn: sqlite3.Connection,
    org_id: int,
    *,
    dues_add_cents: int | None = None,
) -> RosterInvoice:
    """What this club owes for its season, and what the arrangement returns.

    The season is the inclusive day count between the dates on the
    organisation; a club with no dates set gets a zero invoice and a note,
    never a number computed from an assumed length.
    """
    plan = get_plan("club_roster")
    starts, ends = season_window(conn, org_id)
    days = season_days(starts, ends)
    per_day = plan.per_athlete_day_cents
    billable = sum(d for _, d in athlete_days(conn, org_id, starts, ends))
    return RosterInvoice(
        org_id=org_id,
        athletes=_rostered(conn, org_id),
        season_starts_on=starts.isoformat() if starts else "",
        season_ends_on=ends.isoformat() if ends else "",
        days=days,
        per_athlete_day_cents=per_day,
        billable_athlete_days=billable,
        dues_add_cents=(dues_add_cents if dues_add_cents is not None
                        else recommended_dues_add_cents(days * per_day)),
        rebate_rate=rebate_rate(conn, org_id),
    )


def accrue_rebate(
    conn: sqlite3.Connection,
    org_id: int,
    amount_cents: int,
    *,
    reason: str = "season invoice",
) -> int:
    """Record the sponsorship rebate earned on an amount the club has paid.

    Nothing accrues for a club with no rate set: there is no automatic
    rebate. For a club the operator granted one, it is accrued rather than
    netted off the invoice on purpose. A discount disappears into a smaller
    number nobody looks at; a rebate with a balance is something a director
    can point at in a board meeting and spend on a named family.
    """
    if amount_cents <= 0:
        return 0
    rate = rebate_rate(conn, org_id)
    if rate <= 0:
        return 0
    credit = round(amount_cents * rate)
    conn.execute(
        "INSERT INTO sponsorship_credits(org_id, amount_cents, reason, "
        "  created_at) VALUES (?,?,?,?)",
        (org_id, credit, reason, _iso(_now())),
    )
    conn.commit()
    return credit


def spend_rebate(
    conn: sqlite3.Connection, org_id: int, amount_cents: int, reason: str
) -> int:
    """Draw the rebate down. Refuses to overdraw rather than going negative."""
    balance = rebate_balance(conn, org_id)
    if amount_cents > balance:
        raise BillingError(
            f"the sponsorship rebate balance is ${balance / 100:,.2f}, "
            f"which is less than ${amount_cents / 100:,.2f}"
        )
    conn.execute(
        "INSERT INTO sponsorship_credits(org_id, amount_cents, reason, "
        "  created_at) VALUES (?,?,?,?)",
        (org_id, -abs(amount_cents), reason, _iso(_now())),
    )
    conn.commit()
    return rebate_balance(conn, org_id)


def rebate_balance(conn: sqlite3.Connection, org_id: int) -> int:
    return int(conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) FROM sponsorship_credits "
        "WHERE org_id = ?",
        (org_id,),
    ).fetchone()[0])


def rebate_ledger(
    conn: sqlite3.Connection, org_id: int, limit: int = 100
) -> list[dict[str, Any]]:
    return [
        dict(r) for r in conn.execute(
            "SELECT amount_cents, reason, created_at FROM sponsorship_credits "
            "WHERE org_id = ? ORDER BY id DESC LIMIT ?",
            (org_id, limit),
        )
    ]

