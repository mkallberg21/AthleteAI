"""HTTP API for 0FFDAYS.

Nothing here accepts video, image data, or pose landmarks. The capture app
sends counts and timings only; there is no endpoint that could receive footage
even if a future client tried to send it.
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
from datetime import timedelta
from contextlib import asynccontextmanager
from typing import Any, Literal

import anyio
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

from . import clock
from . import __version__
from .config import CONFIG
from . import assignments as assignments_mod
from . import sender_email as sender_email_mod
from . import access_requests as access_mod
from . import team_link as team_link_mod
from . import master as master_mod
from . import new_drills as new_drills_mod
from . import challenges as challenges_mod
from . import app_push
from . import clip_for
from . import clip_share
from . import signin_life
from . import second_step
from . import access_log
from . import beat_last
from . import game_watch
from . import team_board
from . import create_login as create_login_mod
from . import signup as signup_mod
from . import badge as badge_mod
from . import teamsnap as teamsnap_mod
from . import team_age as team_age_mod
from . import benchmarks as benchmarks_mod
from . import admin as admin_mod
from . import billing as billing_mod
from . import funnel as funnel_mod
from . import digest as digest_mod
from . import mailer
from . import admins as admins_mod
from . import staff_film as staff_film_mod
from . import invites as invites_mod
from . import contacts as contacts_mod
from . import staple as staple_mod
from . import webhooks as webhooks_mod
from . import onboarding as onboarding_mod
from . import positions as positions_mod
from . import sports as sports_mod
from . import recognition as recognition_mod
from . import rtp as rtp_mod
from . import wellness as wellness_mod
from . import transfer as transfer_mod
from . import film as film_mod
from . import iq_shelf as iq_shelf_mod
from . import video_scout as video_scout_mod
from . import guardians as guardians_mod
from . import linked as linked_mod
from . import parent_signin as parent_signin_mod
from . import library
from . import portability as portability_mod
from . import practice as practice_mod
from . import absence as absence_mod
from . import adaptive as adaptive_mod
from . import entitlements
from . import curriculum
from . import evaluation as evaluation_mod
from . import i18n
from . import parent_report as parent_report_mod
from . import parent_weekly as parent_weekly_mod
from . import roster as roster_mod
from . import season as season_mod
from . import team_goals as team_goals_mod
from . import demo as demo_mod
from . import internal_programs
from . import passwords as passwords_mod
from . import staff_mail as staff_mail_mod
from . import technique as technique_mod
from . import shotspeed as shotspeed_mod
from . import roster_sync
from . import notifications as notify
from . import health as health_mod
from . import throttle
from .assignments import AssignmentError
from .absence import AbsenceError
from .adaptive import AdaptiveError
from .team_goals import GoalError
from .billing import BillingError
from .guardians import GuardianError
from .roster import RosterError
from . import overview as overview_mod
from .drills import ALL_DRILLS, DRILLS_BY_KEY
from .drills.base import CUE_CELLS, CUE_UNREADABLE
from .leaderboard import (
    age_group_of,
    age_group_teams,
    attach_load,
    coach_roster,
    leaderboard,
    leaderboard_age_group,
    leaderboard_sport_wide,
    team_ranking as team_ranking_rows,
    team_standings,
)
from .db import fresh_token, hash_token
from .store import SEASON_FIRST, Principal, Store, StoreError, transaction

logger = logging.getLogger(__name__)


class _NoCacheMiddleware(BaseHTTPMiddleware):
    """Strip any cache headers off static files so phones always fetch fresh."""

    async def dispatch(self, request: Request, call_next: ASGIApp) -> Response:
        response = await call_next(request)
        path = request.url.path
        # Only strip caches for static app assets (including HTML).
        if path.startswith("/app/") and (
            path.endswith(".css") or path.endswith(".js") or path.endswith(".png")
            or path.endswith(".svg") or path.endswith(".woff2") or path.endswith(".html")
        ):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


#: Sent with every response. What each one stops:
#:   Strict-Transport-Security  a browser that has been here once never asks over plain http again
#:   X-Content-Type-Options     a file is never run as something other than what the server says it is
#:   X-Frame-Options / frame-ancestors   no other site can put these pages in a frame and trick a click out of someone
#:   Referrer-Policy            another company's player (YouTube, Instagram, Facebook) is told the site's name only,
#:                              never the address of the page, which for a sign-in link carries the code
#:   Permissions-Policy         only these pages can ask for the camera and microphone, never something framed in them
#:   base-uri / object-src / form-action   an injected tag cannot repoint links, load a plugin or post a form elsewhere
#: There is no script-src here on purpose: the pages carry their scripts inline, so a rule strict enough to matter
#: would stop them working. That is a separate piece of work.
SECURITY_HEADERS = {
    "Strict-Transport-Security": "max-age=31536000",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(self), microphone=(self), geolocation=()",
    "Content-Security-Policy": "frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'",
}


class _SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: ASGIApp) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


#: The interactive API pages (/docs, /redoc, /openapi.json) list every route. Useful on a laptop; on a server they
#: are a floor plan for anyone. The production compose file sets OFFDAYS_API_DOCS=0.
API_DOCS = os.environ.get("OFFDAYS_API_DOCS", "1") != "0"


#: Routes that finished with a write still open, and how often (route template, never a real path with ids in it).
LEFT_OPEN: dict[str, int] = {}


class _NothingLeftOpenMiddleware(BaseHTTPMiddleware):
    """Finish any write a request started and did not commit.

    The server holds one SQLite connection. A write on it opens a transaction, and a route that returns without
    committing leaves that transaction open until some later request happens to commit. Two things went wrong
    while it sat open: every other process was locked out of the database (the hourly notifications job, the
    Monday report and the fifteen minute clean-up all failed with "database is locked"), and a restart would
    have thrown the pending write away.

    This commits exactly what the next commit on the connection would have committed anyway, only now instead of
    whenever. It also remembers which route did it, so the route itself can be fixed.
    """

    async def dispatch(self, request: Request, call_next: ASGIApp) -> Response:
        try:
            return await call_next(request)
        finally:
            store = _store
            if store is not None and store.conn.in_transaction:
                route = request.scope.get("route")
                where = f"{request.method} {getattr(route, 'path', None) or 'unmatched'}"
                try:
                    store.conn.commit()
                except Exception:  # noqa: BLE001 - never turn a finished response into an error
                    logger.exception("could not close the write left open by %s", where)
                if where not in LEFT_OPEN:
                    logger.warning("%s returned with a write still open; committed it", where)
                LEFT_OPEN[where] = LEFT_OPEN.get(where, 0) + 1
            # A request that changed something may have made an alert for someone with the phone app: send it now
            # rather than at the next hourly run (offdays/app_push.py). One cheap read when there is nothing.
            if store is not None and request.method not in ("GET", "HEAD", "OPTIONS"):
                app_push.dispatch_soon(store.conn)


class TokenLoginRequest(BaseModel):
    """POST body for the non-JavaScript sign-in fallback.

    Mirrors what the JS flow does via GET /api/me with a Bearer header, so a
    phone whose module failed to load can still sign in through a plain form
    post. The JS path stays preferred where it works.
    """

    token: str = Field(min_length=1, max_length=64)
    org_id: int | None = Field(
        default=None, description="Home org when the person holds roles in several."
    )


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Startup/shutdown hooks for a deployed instance.

    Startup: run an integrity + migration pass so a restarted instance upgrades
    a stale DB on its own. Shutdown: checkpoint the WAL so a clean exit does not
    leave a growing -wal file behind. Both are best-effort: a failure here is
    logged, not turned into a startup crash.
    """
    # ---- startup ----
    # One database connection is shared by every request (see get_store), and
    # sync endpoints run on a thread pool of 40. SQLite connections are not
    # safe to use from several threads at once: two requests arriving
    # together -- a phone opening the coach page fires a dozen -- raced on the
    # connection and one got "InterfaceError: bad parameter or other API
    # misuse", a 500. Serialising request work onto one thread at a time is
    # the fix that matches a single SQLite file; each request is milliseconds,
    # and reading an upload body happens on the event loop, outside it.
    anyio.to_thread.current_default_thread_limiter().total_tokens = 1
    logger.info("offdays startup: running DB integrity + migration pass")
    mig = health_mod.migrate_if_needed()
    integ = health_mod.run_integrity_check()
    logger.info("offdays startup: migrate=%s integrity=%s", mig.get("migrate"), integ.get("integrity"))
    if integ.get("integrity_ok") is False:
        logger.warning(
            "offdays startup: integrity_check returned %s, so schedule a full "
            "PRAGMA integrity_check from scripts/health_reap.py soon",
            integ.get("integrity"),
        )
    yield
    # ---- shutdown ----
    logger.info("offdays shutdown: checkpointing WAL")
    ckpt = health_mod.checkpoint_wal()
    logger.info("offdays shutdown: checkpoint=%s", ckpt.get("checkpoint"))
    try:
        _close_store()
    except Exception:
        logger.exception("offdays shutdown: error closing store")


app = FastAPI(
    title="0FFDAYS",
    version=__version__,
    description=(
        "On-device training analysis for youth athletes. The camera never records; "
        "only counts leave the athlete's phone. This API handles derived counts, scoring, and coach "
        "reporting only."
    ),
    lifespan=_lifespan,
    docs_url="/docs" if API_DOCS else None,
    redoc_url="/redoc" if API_DOCS else None,
    openapi_url="/openapi.json" if API_DOCS else None,
)

app.add_middleware(_SecurityHeadersMiddleware)
app.add_middleware(_NoCacheMiddleware)
app.add_middleware(_NothingLeftOpenMiddleware)

_store: Store | None = None


def _close_store() -> None:
    """Best-effort store teardown on shutdown. No-op if already closed."""
    global _store
    if _store is not None:
        try:
            _store.close()
        except Exception:
            logger.exception("offdays: error closing store on shutdown")
        finally:
            _store = None


def _utcnow_stamp() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


# The operator's own dashboard and the Stripe webhook. Closed (404) until the
# operator key is set on the server; see offdays/admin.py.
admin_mod.make_router(get_store, app)


@app.get("/admin", include_in_schema=False)
def admin_link() -> Response:
    """A short link to the operator dashboard. The page asks for the key."""
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/app/admin.html", status_code=307)


def _client_host(request: Request) -> str | None:
    """Where the request came from, for guess throttling.

    uvicorn is started with proxy_headers on, so behind the reverse proxy this
    is the real client rather than the proxy. Missing (some test clients) is
    tolerated: the per-code counter still applies.
    """
    return request.client.host if request.client else None


def _throttled(exc: throttle.Throttled) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=str(exc),
        headers={"Retry-After": str(exc.retry_after)},
    )


def _principal(
    request: Request,
    authorization: str | None = Header(default=None),
    x_org_id: int | None = Header(default=None, alias="X-Org-Id"),
    store: Store = Depends(get_store),
) -> Principal:
    """Resolve the caller, in one program.

    The active program comes from an X-Org-Id header, defaulting to their home
    org. Someone with roles in two clubs is one account, not two logins.

    Wrong tokens are counted per source and per token (see throttle.py), so a
    script walking the code space through this header is shut out the same as
    one walking it through the sign-in form.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization.split(" ", 1)[1].strip()
    attempt = throttle.Attempt.for_code(_client_host(request), token)
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    looking = master_mod.passholder(store.conn, token)
    if looking is not None:
        # A 0FFDAYS master admin looking at a program. They see what its director sees and change nothing.
        if not master_mod.only_reads(request.method, request.url.path):
            master_mod.refused(store.conn, looking, request.method, request.url.path)
            raise HTTPException(status_code=403, detail=master_mod.LOOK_ONLY)
        seen = master_mod.principal(store, looking)
        if seen is None:
            raise HTTPException(status_code=403, detail="That program can no longer be opened.")
        return seen
    try:
        principal = store.authenticate(token, org_id=x_org_id)
    except StoreError as exc:
        # A token that is valid but not for that program is a 403, not a 401 --
        # re-authenticating would not help, and it was not a wrong guess.
        if "access to that program" in str(exc):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        # A real code after the season has ended is not a wrong guess either:
        # counting it would throttle a kid for trying the link their parent
        # sent, and the message has to reach them rather than a lockout.
        if "season has ended" in str(exc):
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        # Nor is a real code that was switched off: the person is told why and how to get back in.
        if str(exc) in (signin_life.EXPIRED, signin_life.USE_PASSWORD):
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    throttle.record_success(store.conn, attempt)
    return principal


def _staff(principal: Principal = Depends(_principal)) -> Principal:
    if not principal.is_staff:
        raise HTTPException(status_code=403, detail="coach or director role required")
    return principal


@app.exception_handler(StoreError)
async def _store_error_handler(_request, exc: StoreError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(AssignmentError)
async def _assignment_error_handler(_request, exc: AssignmentError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(AdaptiveError)
async def _adaptive_error_handler(_request, exc: AdaptiveError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(AbsenceError)
async def _absence_error_handler(_request, exc: AbsenceError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(GoalError)
async def _goal_error_handler(_request, exc: GoalError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(GuardianError)
async def _guardian_error_handler(_request, exc: GuardianError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(RosterError)
async def _roster_error_handler(_request, exc: RosterError) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(BillingError)
async def _billing_error_handler(_request, exc: BillingError) -> JSONResponse:
    # 402: this is a plan limit, not a malformed request or a missing right.
    return JSONResponse(status_code=402, content={"detail": str(exc)})


def _guardian(principal: Principal = Depends(_principal)) -> Principal:
    if principal.role != "guardian":
        raise HTTPException(status_code=403, detail="guardian account required")
    return principal


def _athlete(principal: Principal = Depends(_principal)) -> Principal:
    """Endpoints that record or report an athlete's own training.

    Guardians and coaches are authenticated users, but they are not athletes:
    without this a parent account could log sessions, earn XP, and appear on a
    leaderboard alongside the children.
    """
    if principal.role != "athlete":
        raise HTTPException(status_code=403, detail="athlete account required")
    return principal


def _competitor(principal: Principal = Depends(_principal)) -> Principal:
    """Who may see these rankings: coaches and directors, and nobody else.

    A ranked list of other people's children is the mechanism behind the worst
    behaviour in youth sports. The program, team, age-group and sport boards
    here are staff only. The one ranking a player or parent can see is a team's
    own XP board, and only where the director turned it on for that team
    (offdays/team_board.py, /api/team-board).
    """
    if not principal.is_staff:
        raise HTTPException(
            status_code=403,
            detail="Rankings are for coaches and directors. Athletes earn badges, "
                   "and your portal shows your own athlete's progress.",
        )
    return principal


# ----------------------------------------------------------------------
# Public / reference
# ----------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict[str, Any]:
    """Instance health: DB reachable + schema current, WAL size, stuck sessions,
    disk space.

    A load balancer or an operator can tell the difference between "process is
    up" and "process is up and the DB it needs is actually healthy" from one GET.
    """
    return health_mod.health_summary()


@app.get("/api/ready")
def ready() -> dict[str, Any]:
    """Readiness: can this instance serve traffic right now?

    Fails closed: if the DB is unreachable or the schema is stale the instance is
    not ready, even if the process itself is alive.
    """
    h = health_mod.health_summary()
    db = h.get("db", {})
    schema_ok = db.get("schema_current") if isinstance(db, dict) else False
    db_ok = db.get("db") == "ok" if isinstance(db, dict) else False
    ready_flag = db_ok and schema_ok and not h.get("issues")
    return {
        "ready": ready_flag,
        "version": __version__,
        "issues": h.get("issues", []),
        "utc_now": h.get("utc_now"),
    }


@app.get("/api/live")
def live() -> dict[str, Any]:
    """Liveness: is the process itself alive?

    Does not touch the DB. A process that has lost its DB can still be "live"
    while no longer being "ready" — that distinction is what /api/ready is for.
    """
    return {"live": True, "version": __version__, "git_sha": health_mod.GIT_SHA}


@app.get("/api/drills")
def list_drills(sport: str | None = None) -> dict[str, Any]:
    """The full drill catalog, including the counting spec the client runs.

    Each drill also carries what it is worth in *other* sports. Pass `sport` to
    leave the athlete's own out -- telling a lacrosse player that wall ball
    helps at lacrosse is noise, and noise teaches kids to skip the text.

    Stays unauthenticated: this is reference data, the counting spec ships to
    every browser anyway, and the transfer notes are the same for everyone.
    """
    return {
        "sport": sport,
        "drills": [
            {**d.to_dict(), **transfer_mod.describe(d.key, sport)} for d in ALL_DRILLS
        ],
    }


@app.get("/api/me/drills")
def my_drills(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """This program's drills, with anything loading a sore area marked.

    Scoped to the sport, which the unauthenticated /api/drills deliberately is
    not: that one is reference data, this one is a list a child chooses from.
    A lacrosse player was being offered soccer juggling, because the whole
    eighty-nine-drill catalog was going out to everybody -- fifty-three of them
    belonging to somebody else's sport.

    Held back rather than forbidden: a drill loading a sore area still appears
    and can still be started. This app is not anyone's physio and should not
    pretend it can stop a determined thirteen-year-old -- but it should not put
    a sore knee on the home screen with a button next to it either.
    """
    sport = _org_sport(store, principal.org_id)
    status = store.wellness_status(principal.id)
    return {
        "sport": sport,
        "drills": [
            {
                **d.to_dict(),
                **transfer_mod.describe(d.key, sport),
                **wellness_mod.drill_availability(status, d.key, d.load.tissue),
            }
            for d in library.athlete_offered(
                store.conn, principal.org_id, sport, principal.id)
        ],
        "wellness": status.to_dict(),
    }


class LibraryToggle(BaseModel):
    offered: bool


class CustomDrill(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    based_on: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=600)
    setup_hint: str = Field(default="", max_length=300)
    # Optional: put it straight on a team's list, or on one player's, so a coach does not add it and then hunt for it.
    team_id: int | None = None
    athlete_id: int | None = None


@app.get("/api/coach/library")
def coach_library(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Every drill in the catalog, and whether this program offers it.

    The whole library rather than this sport's slice: reaching across sports
    is half of what this screen is for, and a coach cannot ask for a drill
    they cannot see.
    """
    sport = _org_sport(store, principal.org_id)
    return {
        "sport": sport,
        "drills": library.shelf(store.conn, principal.org_id, sport),
        "custom": [
            {"key": d.key, "name": d.name, "description": d.description,
             "setup_hint": d.setup_hint, "metric": d.metric.value}
            for d in library.customs(store.conn, principal.org_id)
        ],
        # What a coach's own drill may be counted as. Holds and rep drills
        # are listed apart because borrowing across the two would give a
        # coach a timed drill that counts reps, or the reverse.
        "movements": [
            {"key": d.key, "name": d.name, "metric": d.metric.value,
             "sport": d.sport, "description": d.description}
            for d in ALL_DRILLS
        ],
        "max_custom": library.MAX_PER_ORG,
    }


@app.post("/api/coach/library/{drill_key}")
def set_library_drill(
    drill_key: str,
    body: LibraryToggle,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Put a drill on, or take it off, the program's list. Director only.

    The program list is the menu every team's coach picks from, so it belongs
    to the person responsible for the whole program.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can change the program's drill list",
        )
    sport = _org_sport(store, principal.org_id)
    try:
        library.set_offered(
            store.conn, principal.org_id, drill_key, body.offered, sport,
            set_by=principal.id)
    except library.LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"drill_key": drill_key, "offered": body.offered}


@app.post("/api/coach/drills", status_code=201)
def create_custom_drill(
    body: CustomDrill,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Add a drill of the coach's own, counted as a movement the app knows.

    The borrowing is the honest part and is not hidden from them: the response
    says what it will be counted as, in the same words the form asked in.
    A director, or a coach the director has left free to choose drills. A coach's drill joins the program's list (it is the
    program's list that every picker draws from), and can be put on one of the coach's own teams or on one of their players in
    the same step. Retiring one stays with the director.
    """
    if not principal.is_director and not library.coach_may_pick(store.conn, principal.org_id, principal.id):
        raise HTTPException(
            status_code=403,
            detail="your director chooses the drills for your teams. Ask them to add this one, or to let you choose.",
        )
    sport = _org_sport(store, principal.org_id)
    if body.team_id is not None and body.athlete_id is not None:
        raise HTTPException(status_code=400, detail="put it on a team or on a player, not both at once")
    if body.team_id is not None and not (principal.is_director or principal.can_see_team(body.team_id)):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    if body.athlete_id is not None and not _athlete_for_staff(store, principal, body.athlete_id):
        raise HTTPException(status_code=404, detail="no such player on your teams")
    # Whoever this is being put in front of, and what they could already open, so they can be told what is new.
    audience = (new_drills_mod.team_athletes(store.conn, principal.org_id, body.team_id) if body.team_id is not None
                else [body.athlete_id] if body.athlete_id is not None else [])
    had = new_drills_mod.snapshot(store.conn, principal.org_id, sport, audience)
    try:
        spec = library.create(
            store.conn, principal.org_id,
            name=body.name, based_on=body.based_on,
            description=body.description, setup_hint=body.setup_hint,
            created_by=principal.id)
        placed = None
        if body.team_id is not None:
            now_showing = library.effective_team_keys(store.conn, principal.org_id, sport, body.team_id)
            if now_showing is not None:
                library.set_team_drills(store.conn, principal.org_id, sport, body.team_id,
                                        [*now_showing, spec.key], set_by=principal.id)
            placed = {"team_id": body.team_id}
        elif body.athlete_id is not None:
            library.set_athlete_extras(store.conn, principal.org_id, sport, body.athlete_id,
                                       [*library.athlete_extra_keys(store.conn, body.athlete_id), spec.key],
                                       set_by=principal.id)
            placed = {"athlete_id": body.athlete_id}
    except library.LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    base = DRILLS_BY_KEY[body.based_on]
    return {
        "key": spec.key,
        "name": spec.name,
        "counted_as": {"key": base.key, "name": base.name,
                       "metric": base.metric.value},
        "placed": placed,
        "athletes_notified": new_drills_mod.announce(store.conn, principal.org_id, sport, had, principal.display_name),
    }


@app.delete("/api/coach/drills/{drill_key}")
def retire_custom_drill(
    drill_key: str,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can take drills off the program's list",
        )
    try:
        library.retire(store.conn, principal.org_id, drill_key)
    except library.LibraryError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"drill_key": drill_key, "retired": True}


# ---------------------------------------------------------------------------
# A team's own drills, picked by its coach from the program's list
# ---------------------------------------------------------------------------


def _may_pick_for(store: Store, principal: Principal, team_id: int) -> str | None:
    """Why this caller may not set this team's drills, or None if they may."""
    if principal.is_director:
        return None
    if not principal.can_see_team(team_id):
        return "you are not assigned to that team"
    if not library.coach_may_pick(store.conn, principal.org_id, principal.id):
        return ("your director chooses the drills for your teams. Ask them to "
                "change the list, or to let you choose.")
    return None


@app.get("/api/coach/teams/{team_id}/drills")
def team_drills(
    team_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this team's players see, and what the coach can pick from.

    `strict` is true once the team has a list of its own: its players then see
    those drills and nothing else. `can_edit` says whether this caller may
    change it, so the screen can explain rather than fail on save.
    """
    if not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    sport = _org_sport(store, principal.org_id)
    picked = library.team_drill_keys(store.conn, team_id)
    # What the players see right now: the coach's picks, else the starter list.
    showing = library.effective_team_keys(store.conn, principal.org_id, sport, team_id)
    program = library.offered(store.conn, principal.org_id, sport)
    reason = _may_pick_for(store, principal, team_id)
    shown = set(showing) if showing is not None else {d.key for d in program}
    return {
        "team_id": team_id,
        "strict": bool(picked),
        # True while the team is on the sport's starter drills: nobody has
        # picked yet, and the ticks below are the default, not a choice.
        "starter": not picked and showing is not None,
        "selected": list(showing) if showing is not None else [],
        "can_edit": reason is None,
        "why_not": reason,
        "choices": [
            {"key": d.key, "name": d.name, "sport": d.sport,
             "category": d.category.value, "metric": d.metric.value,
             "description": d.description, "selected": d.key in shown}
            for d in program
        ],
    }


class TeamDrillsBody(BaseModel):
    # Empty clears the team's list, so its players see the program list again.
    drill_keys: list[str] = Field(default_factory=list, max_length=200)


@app.put("/api/coach/teams/{team_id}/drills")
def set_team_drills(
    team_id: int,
    body: TeamDrillsBody,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Set exactly which drills this team's players see."""
    reason = _may_pick_for(store, principal, team_id)
    if reason:
        raise HTTPException(status_code=403, detail=reason)
    sport = _org_sport(store, principal.org_id)
    had = new_drills_mod.snapshot(
        store.conn, principal.org_id, sport, new_drills_mod.team_athletes(store.conn, principal.org_id, team_id))
    try:
        keys = library.set_team_drills(
            store.conn, principal.org_id, sport, team_id, body.drill_keys,
            set_by=principal.id)
    except library.LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"team_id": team_id, "strict": bool(keys), "selected": keys,
            "athletes_notified": new_drills_mod.announce(store.conn, principal.org_id, sport, had, principal.display_name)}


def _staff_sees(store: Store, principal: Principal, athlete_id: int) -> bool:
    """May this staff member reach this one player's record? A yes is written down (offdays/access_log.py)."""
    allowed = store.staff_can_see_athlete(principal, athlete_id)
    if allowed and principal.is_staff:
        if principal.master_admin:
            access_log.note(store.conn, principal.org_id, None, principal.master_admin, "0FFDAYS admin", athlete_id)
        else:
            access_log.note(store.conn, principal.org_id, principal.id, principal.display_name, principal.role, athlete_id)
    return allowed


def _athlete_for_staff(store: Store, principal: Principal, athlete_id: int) -> bool:
    """An active athlete in this program that this staff member may see (a coach: only their own teams' players)."""
    row = store.conn.execute(
        "SELECT id FROM users WHERE id = ? AND org_id = ? AND role = 'athlete' AND active = 1",
        (athlete_id, principal.org_id)).fetchone()
    return row is not None and _staff_sees(store, principal, athlete_id)


def _player_drill_view(store: Store, principal: Principal, athlete_id: int) -> dict[str, Any]:
    sport = _org_sport(store, principal.org_id)
    program = library.offered(store.conn, principal.org_id, sport)
    extras = set(library.athlete_extra_keys(store.conn, athlete_id))
    team_ids = [r["team_id"] for r in store.conn.execute(
        "SELECT tm.team_id FROM team_members tm JOIN teams t ON t.id = tm.team_id WHERE tm.user_id = ? AND t.org_id = ?",
        (athlete_id, principal.org_id))]
    per_team = [library.effective_team_keys(store.conn, principal.org_id, sport, t) for t in team_ids] \
        or [library.default_team_keys(store.conn, principal.org_id, sport)]
    everything = any(k is None for k in per_team)
    on_team = {d.key for d in program} if everything else {x for ks in per_team for x in ks}
    can = principal.is_director or library.coach_may_pick(store.conn, principal.org_id, principal.id)
    return {
        "athlete_id": athlete_id,
        "can_edit": can,
        "why_not": None if can else "your director chooses the drills for your teams. Ask them to let you choose.",
        "choices": [
            {"key": d.key, "name": d.name, "category": d.category.value, "metric": d.metric.value,
             "description": d.description, "on_team": d.key in on_team, "extra": d.key in extras and d.key not in on_team}
            for d in program
        ],
        "movements": [{"key": d.key, "name": d.name, "metric": d.metric.value} for d in ALL_DRILLS],
    }


@app.get("/api/coach/athletes/{athlete_id}/drills")
def player_drills(
    athlete_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What one player is offered: the team's drills, and the extra ones a coach gave this player (a specialist's work)."""
    if not _athlete_for_staff(store, principal, athlete_id):
        raise HTTPException(status_code=404, detail="no such player on your teams")
    return _player_drill_view(store, principal, athlete_id)


class PlayerDrillsBody(BaseModel):
    # The extras only: what the team already offers is not repeated here. Empty takes the extras away.
    drill_keys: list[str] = Field(default_factory=list, max_length=200)


@app.put("/api/coach/athletes/{athlete_id}/drills")
def set_player_drills(
    athlete_id: int,
    body: PlayerDrillsBody,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Give one player drills on top of their team's list."""
    if not _athlete_for_staff(store, principal, athlete_id):
        raise HTTPException(status_code=404, detail="no such player on your teams")
    if not principal.is_director and not library.coach_may_pick(store.conn, principal.org_id, principal.id):
        raise HTTPException(
            status_code=403,
            detail="your director chooses the drills for your teams. Ask them to let you choose.")
    sport = _org_sport(store, principal.org_id)
    had = new_drills_mod.snapshot(store.conn, principal.org_id, sport, [athlete_id])
    try:
        library.set_athlete_extras(store.conn, principal.org_id, sport, athlete_id,
                                   body.drill_keys, set_by=principal.id)
    except library.LibraryError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    out = _player_drill_view(store, principal, athlete_id)
    out["athletes_notified"] = new_drills_mod.announce(store.conn, principal.org_id, sport, had, principal.display_name)
    return out


class CoachPickSwitch(BaseModel):
    user_id: int
    allowed: bool


@app.post("/api/coach/staff/drill-choice")
def set_coach_drill_choice(
    body: CoachPickSwitch,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Director's switch: may this coach choose their own teams' drills?"""
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can change this for a coach")
    member = store.conn.execute(
        "SELECT role FROM memberships WHERE user_id = ? AND org_id = ? AND active = 1",
        (body.user_id, principal.org_id),
    ).fetchone()
    if member is None or member["role"] != "coach":
        raise HTTPException(status_code=404, detail="that person is not a coach in this program")
    library.set_coach_may_pick(
        store.conn, principal.org_id, body.user_id, body.allowed, set_by=principal.id)
    return {"user_id": body.user_id, "can_choose_drills": body.allowed}


@app.get("/api/drills/{drill_key}/last-time")
def drill_last_time(
    drill_key: str,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """How many more reps today would beat this athlete's own last day on this drill (offdays/beat_last.py)."""
    if drill_key not in DRILLS_BY_KEY:
        raise HTTPException(status_code=404, detail=f"unknown drill: {drill_key}")
    return beat_last.before(store, principal.id, DRILLS_BY_KEY[drill_key], clock.today().isoformat())


@app.get("/api/drills/{drill_key}")
def get_drill_spec(drill_key: str, sport: str | None = None) -> dict[str, Any]:
    if drill_key not in DRILLS_BY_KEY:
        raise HTTPException(status_code=404, detail=f"unknown drill: {drill_key}")
    return {**DRILLS_BY_KEY[drill_key].to_dict(), **transfer_mod.describe(drill_key, sport)}


# ----------------------------------------------------------------------
# Onboarding
# ----------------------------------------------------------------------

class CreateOrgRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sport: str = "lacrosse"
    director_name: str = Field(min_length=1, max_length=120)
    #: The director must agree to the terms (see terms.html), which include
    #: showing the program's name and badge on the 0FFDAYS website.
    accept_terms: bool = False


#: Whether POST /api/orgs refuses to create a program without a verified email (when the server can send mail).
REQUIRE_VERIFIED_SIGNUP = True


@app.post("/api/orgs", status_code=201)
def create_org(body: CreateOrgRequest, store: Store = Depends(get_store)) -> dict[str, Any]:
    """Bootstrap a program and its first director account.

    Open by design so a program can self-serve. In a real deployment this sits
    behind whatever signup/billing gate the business needs.

    The sport is normalised rather than stored verbatim: a director who types
    "Girls Lacrosse" or "B-Ball" into a field they think is free text would
    otherwise get a program whose sport matches no position list, no drill
    emphasis and no transfer filter -- broken in three places at once, silently.
    """
    if not body.accept_terms:
        raise HTTPException(
            status_code=400,
            detail="Please agree to the terms to start a program.",
        )
    # Wherever the server can send email, a program starts by verifying the director's address (POST /api/orgs/start). This
    # direct route stays only for a server with no mail (a developer's machine), where there is nothing to verify with, and for the
    # test suite's fixtures (tests/conftest.py switches REQUIRE_VERIFIED_SIGNUP off; the tests of the real flow switch it on).
    if REQUIRE_VERIFIED_SIGNUP and staff_mail_mod.mail_available():
        raise HTTPException(
            status_code=403,
            detail="Starting a program now begins with your email address: use Create program on the sign-in page.",
        )
    resolved = sports_mod.normalize(body.sport)
    if resolved is None:
        known = ", ".join(s.label for s in sports_mod.CATALOG)
        raise HTTPException(
            status_code=400,
            detail=f"{body.sport!r} is not a sport we know. Pick one of: {known}",
        )
    org_id = store.create_org(body.name, resolved.key, terms_accepted=True)
    director = store.create_user(org_id, "director", body.director_name)
    return {"org_id": org_id, "director": director}


class StartProgramRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sport: str = "lacrosse"
    director_name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=1, max_length=200)
    phone: str = Field(default="", max_length=40)
    accept_terms: bool = False


class VerifyProgramRequest(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(default="", max_length=400)


class ResendProgramRequest(BaseModel):
    email: str = Field(max_length=200)


_NO_MAIL = "Email is not switched on for this server yet, so the verification email cannot be sent."


@app.post("/api/orgs/start")
def start_program(
    request: Request, body: StartProgramRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Begin a program: hold the details and email the director a link to verify the address. Creates nothing yet.

    The reply is the same whether or not the address already has a login, so this cannot be used to find out who is a director.
    Every ask counts toward a per-source limit.
    """
    attempt = throttle.Attempt.for_link(_client_host(request), "programstart")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    if not body.accept_terms:
        raise HTTPException(status_code=400, detail="Please agree to the terms to start a program.")
    resolved = sports_mod.normalize(body.sport)
    if resolved is None:
        known = ", ".join(s.label for s in sports_mod.CATALOG)
        raise HTTPException(status_code=400, detail=f"{body.sport!r} is not a sport we know. Pick one of: {known}")
    throttle.record_failure(store.conn, attempt)      # every ask counts, answered or not
    try:
        out = signup_mod.start(store.conn, org_name=body.name, sport=resolved.key,
                               director_name=body.director_name, email=body.email, phone=body.phone)
    except signup_mod.SignupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not out["mail"]:
        raise HTTPException(status_code=503, detail=_NO_MAIL)
    return {"ok": True, "message": signup_mod.REPLY, "email": passwords_mod.normalise_email(body.email)}


@app.post("/api/orgs/resend-verification")
def resend_program_verification(
    request: Request, body: ResendProgramRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Send the verify link again. The same reply for every address."""
    attempt = throttle.Attempt.for_link(_client_host(request), "programstart")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    throttle.record_failure(store.conn, attempt)
    out = signup_mod.resend(store.conn, body.email)
    if not out["mail"]:
        raise HTTPException(status_code=503, detail=_NO_MAIL)
    return {"ok": True, "message": signup_mod.REPLY}


@app.post("/api/orgs/verify-peek")
def peek_program_verification(
    request: Request, body: VerifyProgramRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """What a verify link is for (the program and the address), without using it."""
    attempt = throttle.Attempt.for_link(_client_host(request), "programverify")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    found = signup_mod.peek(store.conn, body.token)
    if found is None:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used. Start again to get a new one.")
    return found


@app.post("/api/orgs/verify", status_code=201)
def verify_program(
    request: Request, body: VerifyProgramRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Spend the verify link with a chosen password: the program, its director and their login are made, and they are signed in."""
    attempt = throttle.Attempt.for_link(_client_host(request), "programverify")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        made = signup_mod.finish(store, body.token, body.password)
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc   # link not spent
    if made is None:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used. Start again to get a new one.")
    throttle.record_success(store.conn, attempt)
    return {**made, "side": _side_words(store, made["org_id"])}


class CreateTeamRequest(BaseModel):
    """One form: the team, its coach, and the day's numbers.

    The director types "2031 Red" and the coach's name and email; the
    numbers arrive prefilled from the team's age (team_age.suggest) and he
    can change them. Both are bounded by the drill's hard cap; 0 leaves the
    drill to each age's own ceiling.
    """
    name: str = Field(min_length=1, max_length=120)
    season: str = ""
    daily_wall_ball: int = Field(default=0, ge=0, le=1_000)
    daily_shots: int = Field(default=0, ge=0, le=1_000)
    coach_name: str = Field(default="", max_length=120)
    coach_email: str = Field(default="", max_length=200)
    #: Put a coach who is already in the program on this team, instead of
    #: typing them in again. Director only; must be a coach in this program.
    coach_user_id: int | None = None


@app.delete("/api/teams/{team_id}")
def delete_team(
    team_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Remove an empty team. Director only; a team with athletes is a 409."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can remove a team")
    try:
        return store.delete_team(principal.org_id, team_id)
    except StoreError as exc:
        msg = str(exc)
        raise HTTPException(status_code=404 if "no such" in msg else 409, detail=msg) from exc


@app.get("/api/teams/suggest")
def suggest_team_targets(
    name: str = Query(default="", max_length=120),
    principal: Principal = Depends(_staff),
) -> dict[str, Any]:
    """What a team named like this should prefill: age band, wall-ball reps
    and shots a day, from the same tables every athlete is held to."""
    return team_age_mod.suggest(name)


@app.post("/api/teams", status_code=201)
def create_team(
    body: CreateTeamRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    from .drills import DRILLS_BY_KEY
    wall_max = DRILLS_BY_KEY["lax_wall_ball_strong"].scoring.daily_rep_cap
    shot_max = DRILLS_BY_KEY["lax_shooting"].scoring.daily_rep_cap
    coach_name = body.coach_name.strip()
    # Decide who may attach a coach, and that the coach is real, BEFORE the team
    # exists: refusing afterwards used to leave a half-made team behind.
    if (coach_name or body.coach_user_id is not None) and not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can add coaches")
    picked = None
    if body.coach_user_id is not None:
        picked = store.conn.execute(
            "SELECT u.id, u.display_name, u.email FROM users u "
            "JOIN memberships m ON m.user_id = u.id AND m.org_id = ? "
            "WHERE u.id = ? AND u.active = 1 AND m.role = 'coach' AND m.active = 1",
            (principal.org_id, body.coach_user_id),
        ).fetchone()
        if picked is None:
            raise HTTPException(status_code=404, detail="no such coach in this program")
    team = store.create_team(
        principal.org_id, body.name, body.season,
        daily_wall_ball=min(body.daily_wall_ball, wall_max),
        daily_shots=min(body.daily_shots, shot_max),
    )
    if picked is not None:
        store.assign_staff_to_team(int(picked["id"]), team["id"])
        told = _tell_coach_about_teams(store, principal, int(picked["id"]), [team["id"]], background)
        team["coach"] = {
            "user_id": int(picked["id"]), "display_name": picked["display_name"],
            "email": picked["email"], "reused": True, "emailed": told,
            "team_ids": [team["id"]],
        }
    elif coach_name:
        team["coach"] = create_staff(
            CreateStaffRequest(display_name=coach_name, email=body.coach_email.strip() or None,
                               team_ids=[team["id"]]),
            background, principal, store)
    return team


class CreateAthleteRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    dominant_hand: Literal["left", "right"] | None = None
    guardian_consent: bool = False
    join_code: str | None = None
    jersey: str = ""
    position: str = ""


def _season_first(store: Store, org_id: int) -> None:
    """Refuse a roster, or one more player, until the director has set the season's dates (store.SEASON_FIRST)."""
    if store.season_missing(org_id):
        raise HTTPException(status_code=409, detail=SEASON_FIRST)


@app.post("/api/athletes", status_code=201)
def create_athlete(
    body: CreateAthleteRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Create an athlete and return their one-time login token.

    Coach-mediated on purpose: for minors, an adult in the program is the one
    who creates the account, and the token is handed over in person.
    """
    _season_first(store, principal.org_id)
    athlete = store.create_user(
        principal.org_id,
        "athlete",
        body.display_name,
        birth_year=body.birth_year,
        dominant_hand=body.dominant_hand,
        guardian_consent=body.guardian_consent,
    )
    if body.join_code:
        store.join_team(body.join_code, athlete["id"], body.jersey, body.position)
    return athlete


class JoinTeamRequest(BaseModel):
    join_code: str = Field(min_length=4, max_length=12)
    jersey: str = ""
    position: str = ""


@app.post("/api/teams/join")
def join_team(
    body: JoinTeamRequest,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    team_id = store.join_team(body.join_code, principal.id, body.jersey, body.position)
    return {"team_id": team_id, "joined": True}


# ----------------------------------------------------------------------
# Sessions -- the athlete capture flow
# ----------------------------------------------------------------------

class StartSessionRequest(BaseModel):
    drill_key: str


@app.post("/api/sessions/start", status_code=201)
def start_session(
    body: StartSessionRequest,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return store.start_session(principal.id, body.drill_key)


# The zone vocabulary as a type, derived from the drill layer rather than
# retyped here -- a second hand-written copy would drift, and the whole point
# of constraining the field is that the client cannot name a cell the scorer
# does not know. `unknown` is included on purpose: "the camera lost your hands"
# is a real answer and has to survive validation to be counted separately.
ZoneName = Literal[tuple(CUE_CELLS) + (CUE_UNREADABLE,)]  # type: ignore[valid-type]


class RepPayload(BaseModel):
    t_ms: int = Field(ge=0)
    hand: Literal["left", "right", "none"] = "none"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    # Shape of the rep, used for form scoring. Optional so older clients keep
    # working -- they simply get no form score rather than an error.
    # Bounded because these are client-supplied and feed a public leaderboard.
    peak: float | None = Field(default=None, ge=-1000.0, le=1000.0)
    rom: float | None = Field(default=None, ge=0.0, le=1000.0)
    cycle_ms: int | None = Field(default=None, ge=0, le=600_000)
    # Ball drills only: how fast the ball left the contact, and what took it.
    # Both bounded like everything else here, since they are client-supplied.
    speed: float | None = Field(default=None, ge=0.0, le=100.0)
    part: str = Field(default="", max_length=32)
    # Cued drills only: which cell the hands reached. Constrained to the known
    # vocabulary rather than a free string, so a client cannot invent a zone
    # the scorer has never heard of and quietly land outside every bucket.
    zone: ZoneName | None = None
    # Stance-width drills only: whether the feet crossed during this rep. The
    # one technique fault in this product the camera establishes rather than
    # infers, because the signal is signed.
    crossed: bool | None = None
    # Shooting drills only: how far the elbow sat out from the wrist at
    # release, in torso lengths. Bounded like every other client-supplied
    # number here. Explicit null when the athlete was side-on, which is a
    # different fact from a good elbow and must not collapse into one.
    flare: float | None = Field(default=None, ge=0.0, le=10.0)
    # What timed this rep. 'sound' when the phone heard the ball on the wall;
    # absent for everything timed off video frames, which is every rep an
    # older client sends.
    source: Literal["sound"] | None = None
    # Sound reps only: ms from the catch heard after the previous throw to this
    # throw's impact on the wall. Includes the ball's flight, so it compares
    # reps within one session and setup, not athletes. Absent when the phone
    # did not hear a catch. Bounded like every other client-supplied number;
    # 5s matches the client's own cap (a longer gap is a pause, not a release).
    release_ms: int | None = Field(default=None, ge=0, le=5000)
    # Clocked shooting drills only: when the stick hand released the ball
    # (from pose) and when the ball was heard hitting the net (from sound), on
    # the session clock. The server works out the speed from these itself and
    # never takes the phone's figure for it.
    release_t_ms: int | None = Field(default=None, ge=0, le=24 * 3_600_000)
    impact_t_ms: int | None = Field(default=None, ge=0, le=24 * 3_600_000)


class GoalSeen(BaseModel):
    w: float | None = Field(default=None, ge=0.0, le=4.0)
    h: float | None = Field(default=None, ge=0.0, le=4.0)
    cx: float | None = Field(default=None, ge=-4.0, le=4.0)
    base_y: float | None = Field(default=None, ge=-4.0, le=4.0)
    seen: int = Field(default=0, ge=0, le=100_000)
    of: int = Field(default=0, ge=0, le=100_000)


class AthleteSeen(BaseModel):
    torso: float | None = Field(default=None, ge=0.0, le=4.0)
    cx: float | None = Field(default=None, ge=-4.0, le=4.0)
    feet_y: float | None = Field(default=None, ge=-4.0, le=4.0)
    seen: int = Field(default=0, ge=0, le=100_000)


class ShotScenePayload(BaseModel):
    """Clocked shooting: the scene, as medians over the session. Numbers only.

    `view_w` / `view_h` are the camera's pixel dimensions -- two integers,
    so the goal's size in short-side units can be turned back into a pixel
    error. No pixels travel; the privacy test on this schema enforces it.
    """

    view_w: int = Field(default=0, ge=0, le=8192)
    view_h: int = Field(default=0, ge=0, le=8192)
    goal: GoalSeen | None = None
    athlete: AthleteSeen | None = None
    pitch_deg: float | None = Field(default=None, ge=-90.0, le=90.0)


class FootworkPayload(BaseModel):
    """Footwork drills: what the phone saw of the movement. Numbers only."""

    direction_changes: int = Field(default=0, ge=0, le=5_000)
    ground_torsos: float = Field(default=0.0, ge=0.0, le=50_000.0)


class SubmitSessionRequest(BaseModel):
    session_id: int
    nonce: str
    duration_ms: int = Field(ge=0)
    # Capped so a malformed or hostile client cannot exhaust memory. The cap is
    # far above any real session: 20k reps is hours of continuous work.
    reps: list[RepPayload] = Field(default_factory=list, max_length=20_000)
    hold_ms: int = Field(default=0, ge=0)
    mean_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    client_version: str = ""
    device_label: str = ""
    # The device's own completion time, so a session recorded offline is
    # credited to the day it was actually trained rather than the day it synced.
    completed_at: str | None = None
    # Share of frames on which the ball was actually detected. Absent on pose
    # drills; on a ball drill its absence is itself a reason to hold the
    # session, since a real client always knows this number.
    track_quality: float | None = Field(default=None, ge=0.0, le=1.0)
    # Confirm-mode drills only: how many contacts the ball tracker saw while
    # the body counted the reps. Used to tell a real session from a mime.
    ball_contacts: int | None = Field(default=None, ge=0, le=20_000)
    # Share of tracked frames the ball spent away from the athlete's hands.
    # Separates a throw from a throwing motion with the ball still in it.
    ball_travel: float | None = Field(default=None, ge=0.0, le=1.0)
    # Clocked shooting drills only: the distance the athlete set before
    # shooting, in yards. Checked against the drill's own range on the server.
    shot_distance_yd: float | None = Field(default=None, ge=0.0, le=100.0)
    # Clocked shooting: what the camera saw of the goal and the shooter, so
    # the server can work the distance out itself (offdays/distance.py).
    # Numbers only, in frame units; bounded like everything else.
    shot_scene: ShotScenePayload | None = None
    # Footwork drills only: direction changes and ground covered (in torso
    # lengths, so it means the same whatever the distance to the phone).
    # Bounded like every other client-supplied number.
    footwork: FootworkPayload | None = None


@app.post("/api/sessions/submit")
def submit_session(
    body: SubmitSessionRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Submit a finished session. Counts only -- no imagery is accepted."""
    try:
        return _submit_and_mail(store, background, principal, body)
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _submit_and_mail(store: Store, background: BackgroundTasks, principal: Principal, body: "SubmitSessionRequest") -> dict[str, Any]:
    """Save the session; whatever recognition it earned reaches the parents by email right after the response."""
    try:
        return _submit_session_now(store, principal, body)
    finally:
        _send_now(store, notify.take_mail_ids(), background)


def _submit_session_now(store: Store, principal: Principal, body: "SubmitSessionRequest") -> dict[str, Any]:
    try:
        return store.submit_session(
            principal.id,
            body.session_id,
            body.nonce,
            duration_ms=body.duration_ms,
            reps=[r.model_dump() for r in body.reps],
            hold_ms=body.hold_ms,
            mean_confidence=body.mean_confidence,
            client_version=body.client_version,
            device_label=body.device_label,
            completed_at=body.completed_at,
            track_quality=body.track_quality,
            ball_contacts=body.ball_contacts,
            ball_travel=body.ball_travel,
            shot_distance_yd=body.shot_distance_yd,
            shot_scene=body.shot_scene.model_dump() if body.shot_scene else None,
            movement_summary=body.footwork.model_dump() if body.footwork else None,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/org/logo", status_code=201)
async def upload_org_logo(
    file: UploadFile = File(...),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The program's badge, uploaded by its director. See offdays/badge.py."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can set the program's badge")
    data = await file.read(badge_mod.MAX_BYTES + 1)
    try:
        name = badge_mod.save(CONFIG.uploads_dir, principal.org_id, data)
    except badge_mod.BadgeError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=413 if "over" in str(exc) else 400, detail=str(exc)) from exc
    return store.set_org_logo(principal.org_id, name)


@app.delete("/api/org/logo")
def remove_org_logo(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Back to the program's name in the header."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can set the program's badge")
    badge_mod.remove(CONFIG.uploads_dir, principal.org_id)
    return store.set_org_logo(principal.org_id, "")


class ShowcaseRequest(BaseModel):
    allowed: bool


@app.get("/api/org/showcase")
def org_showcase(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where the program stands on the 0FFDAYS website wall. Director only."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can see this")
    return store.showcase_status(principal.org_id)


@app.post("/api/org/showcase")
def set_org_showcase(
    body: ShowcaseRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Take back, or give again, the permission to show the badge on the website."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can change this")
    return store.set_showcase_allowed(principal.org_id, body.allowed)


@app.get("/api/programs/showcase")
def programs_showcase(response: Response, store: Store = Depends(get_store)) -> dict[str, Any]:
    """The programs on the 0FFDAYS website. Public, read-only, and only a name,
    a sport and an image: no ids, no counts, no people. Open to any origin so
    the marketing site can read it."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Cache-Control"] = "public, max-age=300"
    return {"programs": store.public_showcase()}


@app.get("/api/branding")
def branding(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The club's name and badge for the header.

    Public to anybody signed in to the program, because it is on every screen
    they already see. It carries no athlete data.
    """
    return store.org_branding(principal.org_id)


@app.get("/api/me")
def me(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if principal.role == "athlete":
        return {
            "role": principal.role,
            **store.athlete_profile(principal.id),
            # What a parent has decided for this athlete, for the screens that depend on it.
            "consents": guardians_mod.current_consents(store.conn, principal.id),
            # The cohort their team sits in, so the leaderboard knows whether
            # there is a wider board to offer than their own squad.
            "age_group": age_group_of(store.conn, principal.id),
            "side": _side_words(store, principal.org_id),
            # Empty unless a parent has linked this athlete in more than one program.
            "counts_for": [p["org_name"] for p in linked_mod.programs(store.conn, principal.id)],
        }
    out = {
        "role": principal.role,
        "athlete_id": principal.id,
        "display_name": principal.display_name,
        "org_id": principal.org_id,
        "side": _side_words(store, principal.org_id),
    }
    if principal.role == "director":
        # Two names for the one role: the program's owner is its director, anyone else with the same access is
        # an admin. The difference is only who manages the admins, hands the program on and changes the plan.
        out["title"] = "director" if admins_mod.is_owner(store.conn, principal.org_id, principal.id) else "admin"
    elif principal.role == "coach":
        out["title"] = "coach"
    if principal.master_admin:
        org = store.conn.execute("SELECT name FROM organizations WHERE id = ?", (principal.org_id,)).fetchone()
        out["master_admin"] = {"name": principal.master_admin, "program": org["name"] if org else "",
                               "note": master_mod.LOOK_ONLY}
    return out



    
class ContactUpdate(BaseModel):
    """A staff member's own email and mobile. Same shape and rule as a
    parent's: both required, and the program is the only reader."""
    email: str = Field(max_length=200)
    phone: str = Field(max_length=40)

    @field_validator("email")
    @classmethod
    def _email_shape(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or "." not in v.split("@")[-1] or " " in v:
            raise ValueError("that does not look like an email address")
        return v

    @field_validator("phone")
    @classmethod
    def _phone_shape(cls, v: str) -> str:
        if len("".join(ch for ch in v if ch.isdigit())) < 7:
            raise ValueError("a mobile number, please; at least seven digits")
        return v.strip()


@app.get("/api/me/contact")
def my_contact(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    row = store.conn.execute(
        "SELECT COALESCE(email, '') AS email, COALESCE(phone, '') AS phone FROM users WHERE id = ?",
        (principal.id,)).fetchone()
    return {"display_name": principal.display_name, "email": row["email"], "phone": row["phone"],
            "complete": bool(row["email"] and row["phone"])}


@app.put("/api/me/contact")
def set_my_contact(
    body: ContactUpdate,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The director's (or a coach's) own email and mobile.

    Step zero of setting up a program: before teams or a roster, the
    program needs a way to reach the person running it -- the monthly
    report, a failed invite, a parent who withdrew consent all go to him.
    """
    with transaction(store.conn) as c:
        c.execute("UPDATE users SET email = ?, phone = ? WHERE id = ?",
                  (body.email, body.phone, principal.id))
    return {"display_name": principal.display_name, "email": body.email, "phone": body.phone, "complete": True}


# ----------------------------------------------------------------------
# Coaches and directors: sign in with an email and a password
# ----------------------------------------------------------------------
# The six-character code keeps working. There is no mail service, so a forgotten
# password is recovered with a recovery code, a code a director reads out, or a
# reset the operator runs on the server (scripts/reset_password.py). See
# offdays/passwords.py.

class SetPasswordRequest(BaseModel):
    password: str = Field(min_length=1, max_length=400)
    email: str = Field(default="", max_length=200)
    current_password: str = Field(default="", max_length=400)


class PasswordLoginRequest(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=400)
    #: This browser's own random name, so a device that has finished the second step is not asked again.
    device: str | None = Field(default=None, max_length=100)


class SecondStepRequest(BaseModel):
    challenge: str = Field(min_length=10, max_length=200)
    code: str = Field(min_length=1, max_length=20)
    device: str = Field(min_length=16, max_length=100)


def _signed_in(store: Store, row: Any) -> dict[str, Any]:
    return {
        "role": row["role"],
        "athlete_id": row["id"],
        "display_name": row["display_name"],
        "org_id": row["org_id"],
        "token": passwords_mod.start_session(store.conn, int(row["id"])),
        "side": _side_words(store, row["org_id"]),
        "review": _is_review_program(store, row["org_id"]),
    }


def _is_review_program(store: Store, org_id: Any) -> bool:
    row = store.conn.execute("SELECT name FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return bool(row) and row["name"] == internal_programs.REVIEW_PROGRAM


class ReviewViewRequest(BaseModel):
    role: Literal["director", "coach", "parent", "athlete"]


_REVIEW_HOMES = {"director": "coach.html", "coach": "coach.html", "guardian": "parent.html", "athlete": "capture.html"}


@app.post("/api/review/view-as")
def review_view_as(
    body: ReviewViewRequest, principal: Principal = Depends(_principal), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """The app store review program only (scripts/review_account.py): its one sign-in looks at the app as the
    program's director, coach, parent or athlete. Anyone in any other program is refused, so this opens nothing real.
    """
    if principal.master_admin or not _is_review_program(store, principal.org_id):
        raise HTTPException(status_code=403, detail="Only the app review account can do this.")
    role = "guardian" if body.role == "parent" else body.role
    if role == "athlete":
        # The athlete whose parent is in the program, so the parent's and the athlete's views are the same child.
        row = store.conn.execute(
            "SELECT u.id, u.org_id, u.role, u.display_name, u.active FROM users u "
            "JOIN guardians g ON g.athlete_id = u.id JOIN users p ON p.id = g.guardian_id "
            "WHERE u.org_id = ? AND u.role = 'athlete' AND u.active = 1 AND p.org_id = ? ORDER BY u.id LIMIT 1",
            (principal.org_id, principal.org_id)).fetchone()
    else:
        row = store.conn.execute(
            "SELECT id, org_id, role, display_name, active FROM users WHERE org_id = ? AND role = ? AND active = 1 "
            "ORDER BY id LIMIT 1", (principal.org_id, role)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="The review program has nobody in that role.")
    return {**_signed_in(store, row), "home": _REVIEW_HOMES[row["role"]]}


@app.post("/api/login/second-step")
def password_login_second_step(
    request: Request, body: SecondStepRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """The emailed code, typed on a device this coach or director has not signed in on before."""
    attempt = throttle.Attempt.for_link(_client_host(request), "secondstep")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    uid = second_step.finish(store.conn, body.challenge, body.code, body.device)
    row = store.conn.execute(
        "SELECT id, org_id, role, display_name, active FROM users WHERE id = ?", (uid,)).fetchone() if uid else None
    if row is None or not row["active"]:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail=second_step.WRONG)
    throttle.record_success(store.conn, attempt)
    return _signed_in(store, row)


class PasswordResetRequest(BaseModel):
    email: str = Field(max_length=200)
    code: str = Field(max_length=60)
    new_password: str = Field(max_length=400)


def _staff_only(principal: Principal = Depends(_principal)) -> Principal:
    if principal.role not in ("coach", "director"):
        raise HTTPException(status_code=403, detail="coach or director role required")
    return principal


@app.post("/api/me/sign-out-everywhere")
def sign_out_everywhere(
    principal: Principal = Depends(_principal), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """End every sign-in this person has, on every phone and browser (offdays/signin_life.py)."""
    if principal.role == "athlete":
        raise HTTPException(
            status_code=403,
            detail="A parent does this for an athlete: sending a new sign-in link signs every other phone out.")
    if not signin_life.has_way_back(store.conn, principal.id):
        raise HTTPException(status_code=400, detail=signin_life.NO_WAY_BACK)
    return signin_life.sign_out_everywhere(store.conn, principal.id)


@app.get("/api/me/password")
def my_password(
    principal: Principal = Depends(_staff_only), store: Store = Depends(get_store)
) -> dict[str, Any]:
    return {**passwords_mod.summary(store.conn, principal.id),
            **staff_mail_mod.status(store.conn, principal.id)}


@app.put("/api/me/password")
def set_my_password(
    body: SetPasswordRequest,
    principal: Principal = Depends(_staff_only),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Choose a password the first time, or change it (the current one is needed).

    Returns the recovery code on the first set only: it is shown once, and it is
    the way back in without email.
    """
    try:
        if passwords_mod.get(store.conn, principal.id) is None:
            recovery = passwords_mod.set_first(store.conn, principal.id, body.email, body.password)
            # With working email the way back in is a link sent to the address, so no code
            # to write down. Without it (or if the mail did not go) the code is the way.
            sent = staff_mail_mod.send_confirmation(store.conn, principal.id)
            return {"ok": True, "confirm_sent": sent, "recovery_code": None if sent else recovery}
        passwords_mod.change(store.conn, principal.id, body.current_password, body.password)
        return {"ok": True}
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


_BAD_LOGIN = "That email and password do not match."


@app.post("/api/login/password")
def password_login(
    request: Request, body: PasswordLoginRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    attempt = throttle.Attempt.for_login(_client_host(request), body.email, "login")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    uid = passwords_mod.verify_login(store.conn, body.email, body.password)
    row = store.conn.execute(
        "SELECT id, org_id, role, display_name, active FROM users WHERE id = ?", (uid,)
    ).fetchone() if uid else None
    if row is None or not row["active"]:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail=_BAD_LOGIN)
    throttle.record_success(store.conn, attempt)
    # A coach or director on a device they have not signed in on before also types a code sent to their email
    # (offdays/second_step.py). If the email cannot be sent right now, the password alone lets them in.
    if second_step.applies(store.conn, int(row["id"]), row["role"]):
        if not second_step.valid_device(body.device):
            raise HTTPException(status_code=401, detail=second_step.OUT_OF_DATE)
        if not second_step.trusted(store.conn, int(row["id"]), body.device):
            asked = second_step.start(store.conn, int(row["id"]), body.device)
            if asked is not None:
                return {"second_step": True, **asked}
    return _signed_in(store, row)


@app.get("/api/org/access-log")
def org_access_log(
    days: int = Query(default=30, ge=1, le=365),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The director's view of who has opened players' records (offdays/access_log.py)."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director role required")
    return {"days": days, "looks": access_log.for_org(store.conn, principal.org_id, days)}


@app.get("/api/guardians/athletes/{athlete_id}/access-log")
def athlete_access_log(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A parent's view of who has opened their own child's record."""
    if principal.role != "guardian":
        raise HTTPException(status_code=403, detail="parent role required")
    try:
        guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    except guardians_mod.GuardianError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"days": 90, "looks": access_log.for_athlete(store.conn, athlete_id, 90)}


class CreateLoginStart(BaseModel):
    email: str = Field(max_length=200)


class CreateLoginFinish(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=400)


@app.post("/api/login/create-start")
def create_login_start(
    request: Request, body: CreateLoginStart, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Email a link to finish creating an email and password login, to an address a program added.

    The reply is the same for every address, known or not. Every ask counts toward a per-source limit.
    """
    attempt = throttle.Attempt.for_link(_client_host(request), "createlogin")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    throttle.record_failure(store.conn, attempt)
    create_login_mod.start(store.conn, body.email)
    return {"ok": True, "message": create_login_mod.REPLY, "mail": staff_mail_mod.mail_available()}


@app.post("/api/login/create-finish")
def create_login_finish(
    request: Request, body: CreateLoginFinish, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Spend the emailed link and choose a password. Signs the person in."""
    attempt = throttle.Attempt.for_link(_client_host(request), "createfinish")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        out = create_login_mod.finish(store.conn, body.token, body.password)
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if out is None:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used. Ask for a new one.")
    throttle.record_success(store.conn, attempt)
    return {"role": out["role"], "athlete_id": out["user_id"], "display_name": out["display_name"],
            "org_id": out["org_id"], "token": out["token"], "email": out["email"],
            "side": _side_words(store, out["org_id"])}


@app.get("/api/me/login")
def my_login(principal: Principal = Depends(_principal), store: Store = Depends(get_store)) -> dict[str, Any]:
    return {**create_login_mod.status(store.conn, principal.id), "mail": staff_mail_mod.mail_available()}


@app.post("/api/me/make-login")
def make_my_login(
    request: Request, body: CreateLoginStart, principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Someone already signed in by their link chooses the email for their own login. A link goes to that address."""
    attempt = throttle.Attempt.for_link(_client_host(request), "makelogin")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    throttle.record_failure(store.conn, attempt)
    try:
        return create_login_mod.start_for(store.conn, principal.id, body.email)
    except (create_login_mod.LoginError, passwords_mod.PasswordError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/guardians/athlete-login/{athlete_id}")
def guardian_remove_athlete_login(
    athlete_id: int, principal: Principal = Depends(_guardian), store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A parent switches off their child's email login. The sign-in link they sent keeps working."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return {"removed": create_login_mod.remove_login(store.conn, athlete_id)}


@app.get("/api/guardians/athlete-login/{athlete_id}")
def guardian_athlete_login(
    athlete_id: int, principal: Principal = Depends(_guardian), store: Store = Depends(get_store),
) -> dict[str, Any]:
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return create_login_mod.status(store.conn, athlete_id)


@app.post("/api/login/reset")
def password_reset(
    request: Request, body: PasswordResetRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Spend a recovery code or a reset code to choose a new password."""
    attempt = throttle.Attempt.for_login(_client_host(request), body.email, "reset")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        fresh = passwords_mod.reset(store.conn, body.email, body.code, body.new_password)
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if fresh is None:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That code is not right, or it has already been used.")
    throttle.record_success(store.conn, attempt)
    return {"ok": True, "recovery_code": fresh}


class ForgotRequest(BaseModel):
    email: str = Field(max_length=200)


class AccessAsk(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class AccessCheck(BaseModel):
    secret: str = Field(max_length=200)


@app.post("/api/access/ask")
def access_ask(request: Request, body: AccessAsk, store: Store = Depends(get_store)) -> dict[str, Any]:
    """An athlete with no working link asks their coach to let them in.

    The reply is the same whether or not the name matched anyone. Nothing is sent to the athlete: the phone keeps the
    secret returned here and asks /api/access/check until a coach has answered.
    """
    try:
        return access_mod.ask(store.conn, body.name, _client_host(request))
    except access_mod.AccessError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/access/check")
def access_check(body: AccessCheck, store: Store = Depends(get_store)) -> dict[str, Any]:
    """The waiting phone asks whether a coach has said yes. A yes is swapped for a sign-in exactly once."""
    return access_mod.check(store.conn, body.secret)


@app.get("/api/coach/access-requests")
def access_requests_list(principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """Athletes asking to be let in, for the coaches and directors who can already see them."""
    return {"requests": access_mod.pending(
        store.conn, principal.org_id, lambda aid: store.staff_can_see_athlete(principal, aid))}


@app.post("/api/coach/access-requests/{request_id}/{answer}")
def access_request_answer(
    request_id: int, answer: str, principal: Principal = Depends(_staff), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """One tap: `approve` signs in the phone that asked, `deny` closes the request."""
    if answer not in ("approve", "deny"):
        raise HTTPException(status_code=404, detail="not found")
    can_see = lambda aid: store.staff_can_see_athlete(principal, aid)  # noqa: E731
    try:
        if answer == "approve":
            return access_mod.approve(store.conn, request_id, principal.org_id, principal.id,
                                      principal.display_name, can_see)
        return access_mod.deny(store.conn, request_id, principal.org_id, principal.id, can_see)
    except access_mod.AccessError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class TokenRequest(BaseModel):
    token: str = Field(max_length=200)


class ResetLinkRequest(BaseModel):
    token: str = Field(max_length=200)
    new_password: str = Field(max_length=400)


class ChangeEmailRequest(BaseModel):
    email: str = Field(max_length=200)
    current_password: str = Field(max_length=400)


@app.post("/api/login/forgot")
def forgot_password(
    request: Request, body: ForgotRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Email a reset link to a coach or director who forgot their password.

    The reply is the same for every address, known or not, so this cannot be used to
    find out who has an account. Every ask counts toward a per-source limit.
    """
    attempt = throttle.Attempt.for_link(_client_host(request), "forgot")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    throttle.record_failure(store.conn, attempt)      # every ask counts, answered or not
    staff_mail_mod.send_reset(store.conn, body.email)
    # Someone the program added who never chose a password has nothing to reset, and used to get silence. They get
    # the "choose a password" link instead, sent to the address on file. It does nothing when a login already exists.
    create_login_mod.start(store.conn, body.email)
    return {"ok": True, "message": staff_mail_mod.FORGOT_REPLY, "mail": staff_mail_mod.mail_available()}


@app.post("/api/login/parent-forgot")
def parent_forgot(
    request: Request, body: ForgotRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Email a sign-in link to a parent who has lost their way back in (new phone, cleared browser).

    The reply is the same for every address, known or not, so this cannot be used to find out
    who is a parent. Nothing is sent while the program's email hold is on.
    """
    attempt = throttle.Attempt.for_link(_client_host(request), "parentforgot")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    throttle.record_failure(store.conn, attempt)      # every ask counts, answered or not
    parent_signin_mod.send_link(store.conn, body.email)
    return {"ok": True, "message": parent_signin_mod.REPLY}


@app.post("/api/login/parent-link")
def parent_link_signin(
    request: Request, body: TokenRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Spend the emailed link: signs the parent in on this phone and signs out the old one."""
    attempt = throttle.Attempt.for_link(_client_host(request), "parentlink")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    out = parent_signin_mod.spend(store.conn, body.token)
    if out is None:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used. Ask for a new one.")
    throttle.record_success(store.conn, attempt)
    return out


class SenderEmailRequest(BaseModel):
    email: str = Field(max_length=200)


@app.get("/api/me/sender-email")
def my_sender_email(principal: Principal = Depends(_staff_only), store: Store = Depends(get_store)) -> dict[str, Any]:
    """The address the sender's messages to parents are sent on behalf of, and whether they have confirmed it."""
    return {**sender_email_mod.status(store.conn, principal.id), "mail": mailer.provider_ready()}


@app.post("/api/me/sender-email")
def start_sender_email(
    body: SenderEmailRequest, principal: Principal = Depends(_staff_only), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Email a confirm link to this address. Nothing is used as a reply address until it is clicked."""
    try:
        return {**sender_email_mod.request(store.conn, principal.id, body.email), "mail": True}
    except sender_email_mod.SenderEmailError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/login/sender-confirm")
def confirm_sender_email(
    request: Request, body: TokenRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Open the link emailed to confirm a sending address. Signs nobody in."""
    attempt = throttle.Attempt.for_link(_client_host(request), "sender")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    address = sender_email_mod.confirm(store.conn, body.token)
    if not address:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used.")
    throttle.record_success(store.conn, attempt)
    return {"ok": True, "email": address}


@app.post("/api/login/confirm")
def confirm_email(
    request: Request, body: TokenRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Open the link emailed to confirm an address. Signs nobody in."""
    attempt = throttle.Attempt.for_link(_client_host(request), "confirm")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    if not staff_mail_mod.confirm(store.conn, body.token):
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used.")
    throttle.record_success(store.conn, attempt)
    return {"ok": True}


@app.post("/api/login/reset-link")
def reset_with_link(
    request: Request, body: ResetLinkRequest, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Spend the emailed link to choose a new password, and sign in with it."""
    attempt = throttle.Attempt.for_link(_client_host(request), "resetlink")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        uid = staff_mail_mod.reset_with_link(store.conn, body.token, body.new_password)
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc   # link not spent
    row = store.conn.execute(
        "SELECT id, org_id, role, display_name, active FROM users WHERE id = ?", (uid,)
    ).fetchone() if uid else None
    if row is None or not row["active"]:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=401, detail="That link has expired or was already used. Ask for a new one.")
    throttle.record_success(store.conn, attempt)
    return {
        "role": row["role"],
        "athlete_id": row["id"],
        "display_name": row["display_name"],
        "org_id": row["org_id"],
        "token": passwords_mod.start_session(store.conn, int(row["id"])),
        "side": _side_words(store, row["org_id"]),
    }


@app.post("/api/me/password/confirm-link")
def resend_confirm_link(
    principal: Principal = Depends(_staff_only), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Send the confirm link again (a few an hour)."""
    return {"sent": staff_mail_mod.send_confirmation(store.conn, principal.id)}


@app.post("/api/me/email")
def change_my_email(
    request: Request,
    body: ChangeEmailRequest,
    principal: Principal = Depends(_staff_only),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Move the sign-in address. Needs the current password; the new address starts
    unconfirmed and every link sent to the old one stops working."""
    attempt = throttle.Attempt.for_login(_client_host(request), str(principal.id), "chgemail")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        staff_mail_mod.change_email(store.conn, principal.id, body.email, body.current_password)
    except passwords_mod.PasswordError as exc:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    throttle.record_success(store.conn, attempt)
    return {"ok": True, **staff_mail_mod.status(store.conn, principal.id)}


@app.post("/api/coach/staff/{user_id}/resend-link")
def resend_staff_link(
    user_id: int,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A director sends a coach a fresh sign-in link, with their teams named in the email.

    Director only, a coach in the same program only (never another director). The new link replaces the old one
    everywhere. While email is on hold nothing is sent: the director gets the message and link to pass on herself.
    """
    if principal.role != "director":
        raise HTTPException(status_code=403, detail="only a director can do this")
    coach = store.conn.execute(
        "SELECT u.id, u.display_name, u.email FROM users u JOIN memberships m ON m.user_id = u.id "
        "WHERE u.id = ? AND m.org_id = ? AND m.role = 'coach' AND m.active = 1",
        (user_id, principal.org_id),
    ).fetchone()
    if coach is None:
        raise HTTPException(status_code=404, detail="no such coach in this program")
    team_names = [r["name"] for r in store.conn.execute(
        "SELECT t.name FROM team_staff ts JOIN teams t ON t.id = ts.team_id "
        "WHERE ts.user_id = ? AND t.org_id = ? ORDER BY t.name", (user_id, principal.org_id))]
    may_pick = library.coach_may_pick(store.conn, principal.org_id, user_id)
    token = fresh_token(store.conn)
    with transaction(store.conn) as c:
        c.execute("UPDATE users SET token_hash = ?, token_at = ? WHERE id = ?",
                  (hash_token(token), signin_life.stamp(), user_id))
    sender = store._invite_sender(principal.org_id, principal.id)
    queued: list[int] = []
    email = (coach["email"] or "").strip()
    emailed = invites_mod.deliver_staff(
        store.conn, user_id=user_id, email=email, coach_name=coach["display_name"], org_name=sender["org_name"],
        director_name=sender["coach_name"], code=token, team_names=team_names, can_choose_drills=may_pick,
        resend=True, queued_ids=queued,
    )
    _send_now(store, queued, background)
    subject, _html, text = invites_mod.compose_staff(
        coach_name=coach["display_name"], org_name=sender["org_name"], director_name=sender["coach_name"],
        code=token, team_names=team_names, can_choose_drills=may_pick, resend=True,
    )
    return {
        "user_id": user_id, "display_name": coach["display_name"], "email": email, "emailed": emailed,
        "has_email": bool(email), "team_names": team_names,
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
        "subject": subject, "text": text, "link": None if emailed else guardians_mod.signin_link(token),
    }


@app.post("/api/coach/staff/{user_id}/reset-code")
def issue_staff_reset(
    user_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A director gives a coach a one-time code to choose a new password.

    Director only, same program only. Shown once; it is stored as a digest.
    """
    if principal.role != "director":
        raise HTTPException(status_code=403, detail="only a director can do this")
    target = store.conn.execute(
        "SELECT u.id FROM users u JOIN memberships m ON m.user_id = u.id "
        "WHERE u.id = ? AND m.org_id = ? AND m.role = 'coach' AND m.active = 1",
        (user_id, principal.org_id),
    ).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="no such coach in this program")
    try:
        code = passwords_mod.issue_reset(store.conn, user_id)
    except passwords_mod.PasswordError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"reset_code": code, "expires_in_hours": passwords_mod.RESET_HOURS}


@app.post("/api/me/login", status_code=200)
def login_post(
    request: Request,
    token: str = Form(...),
    org_id: int | None = Form(None),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Plain POST sign-in for phones whose JavaScript module failed to load.

    Accepts form-encoded body (what HTML forms send) so a phone that can't
    load api.js can still sign in through a plain form post.
    """
    attempt = throttle.Attempt.for_code(_client_host(request), token)
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        principal = store.authenticate(token, org_id=org_id)
    except StoreError as exc:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(
            status_code=401, detail="invalid or inactive code") from exc
    throttle.record_success(store.conn, attempt)

    if principal.role == "athlete":
        return {
            "role": principal.role,
            **store.athlete_profile(principal.id),
            "consents": guardians_mod.current_consents(store.conn, principal.id),
            "side": _side_words(store, principal.org_id),
        }
    return {
        "role": principal.role,
        "athlete_id": principal.id,
        "display_name": principal.display_name,
        "org_id": principal.org_id,
        "side": _side_words(store, principal.org_id),
    }


@app.get("/api/athletes/{athlete_id}")
def athlete_profile(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if principal.id != athlete_id:
        if not principal.is_staff or not _staff_sees(store, principal, athlete_id):
            raise HTTPException(status_code=403, detail="not permitted")
    return store.athlete_profile(athlete_id)


class ReserveRequest(BaseModel):
    drill_key: str
    count: int = Field(default=3, ge=1, le=10)


@app.post("/api/sessions/reserve", status_code=201)
def reserve_sessions(
    body: ReserveRequest,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Hand out session slots the athlete can spend with no connection."""
    return {"slots": store.reserve_sessions(principal.id, body.drill_key, body.count)}


# ----------------------------------------------------------------------
# Assignments
# ----------------------------------------------------------------------

class CreateAssignmentRequest(BaseModel):
    team_id: int
    drill_key: str
    title: str = Field(min_length=1, max_length=120)
    starts_on: str
    due_on: str
    target_reps: int = Field(default=0, ge=0, le=100_000)
    target_sessions: int = Field(default=0, ge=0, le=200)
    min_offhand: float = Field(default=0.0, ge=0.0, le=1.0)
    notes: str = Field(default="", max_length=500)
    # Empty means the whole team, which is the common case.
    athlete_ids: list[int] = Field(default_factory=list, max_length=200)


class CreateTeamGoal(BaseModel):
    team_id: int
    title: str = Field(min_length=1, max_length=120)
    #: A count of people, not a quantity of work. See team_goals.py.
    target_athletes: int = Field(ge=1, le=500)
    per_athlete_days: int = Field(default=0, ge=0, le=team_goals_mod.MAX_PER_ATHLETE_DAYS)
    per_athlete_sessions: int = Field(
        default=0, ge=0, le=team_goals_mod.MAX_PER_ATHLETE_SESSIONS)
    starts_on: str = Field(min_length=10, max_length=10)
    ends_on: str = Field(min_length=10, max_length=10)


@app.post("/api/coach/goals", status_code=201)
def create_team_goal(
    body: CreateTeamGoal,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Set a number the squad chases together.

    The bar is capped in the model and again in the module, because a goal
    denominated in volume is a different and worse object than this one -- it
    lets one athlete carry the squad and makes a quiet one the shortfall.
    """
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    goal_id = team_goals_mod.create(
        store.conn,
        org_id=principal.org_id,
        team_id=body.team_id,
        created_by=principal.id,
        title=body.title,
        target_athletes=body.target_athletes,
        per_athlete_days=body.per_athlete_days,
        per_athlete_sessions=body.per_athlete_sessions,
        starts_on=body.starts_on,
        ends_on=body.ends_on,
    )
    goal = team_goals_mod.get(store.conn, goal_id)
    return goal.to_dict() if goal else {"id": goal_id}


@app.get("/api/coach/goals")
def list_team_goals(
    team_id: int | None = None,
    include_finished: bool = False,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Squad totals. Never who is in and never who is not.

    A coach who wants names has a roster behind a login, where it is a working
    tool rather than a thing that gets read out.
    """
    if team_id is not None:
        if not principal.can_see_team(team_id):
            raise HTTPException(
                status_code=403, detail="you are not assigned to that team")
        _own_team(store, principal, team_id)
        challenges_mod.ensure_team_goal(store.conn, team_id)
        goals = team_goals_mod.for_team(
            store.conn, team_id, include_finished=include_finished)
    else:
        for row in store.conn.execute("SELECT id FROM teams WHERE org_id = ?", (principal.org_id,)).fetchall():
            if principal.can_see_team(int(row["id"])):
                challenges_mod.ensure_team_goal(store.conn, int(row["id"]))
        goals = [
            g for g in team_goals_mod.for_org(store.conn, principal.org_id)
            if principal.can_see_team(g.team_id)
        ]
    return {"goals": [g.to_dict() for g in goals]}


@app.delete("/api/coach/goals/{goal_id}")
def close_team_goal(
    goal_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    goal = team_goals_mod.get(store.conn, goal_id)
    if goal is None or goal.org_id != principal.org_id:
        raise HTTPException(status_code=404, detail="no such goal")
    if not principal.can_see_team(goal.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    team_goals_mod.close(store.conn, goal_id)
    return {"closed": True}


@app.get("/api/me/goals")
def my_team_goals(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """An athlete's own standing against their squad's goals.

    Their own only. The squad total is here because it is the point of the
    feature; no teammate's individual standing is, because that would make
    this a leaderboard with extra steps.
    """
    for row in store.conn.execute("SELECT team_id FROM team_members WHERE user_id = ?", (principal.id,)).fetchall():
        challenges_mod.ensure_team_goal(store.conn, int(row["team_id"]))
    return {
        "goals": [
            standing.to_dict()
            for standing in team_goals_mod.for_athlete(store.conn, principal.id)
        ]
    }


@app.get("/api/me/challenges")
def my_challenges(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Rookie Week and this week's challenge, for this athlete only (offdays/challenges.py).

    Nothing here is about anybody else: no teammate's progress, no count of who has earned it.
    """
    return {
        "rookie": challenges_mod.rookie(store.conn, principal.id),
        "weekly": challenges_mod.weekly(store.conn, principal.id),
    }


class TeamReward(BaseModel):
    reward: str = Field(default="", max_length=challenges_mod.REWARD_MAX)


def _own_team(store: Store, principal: Principal, team_id: int) -> None:
    if store.conn.execute(
            "SELECT 1 FROM teams WHERE id = ? AND org_id = ?", (team_id, principal.org_id)).fetchone() is None:
        raise HTTPException(status_code=404, detail="no such team")
    if not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")


@app.get("/api/coach/challenges")
def coach_challenges(
    team_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """This week's automatic challenge for a team, how many have earned it, and the reward on file."""
    _own_team(store, principal, team_id)
    challenges_mod.ensure_team_goal(store.conn, team_id)
    return challenges_mod.coach_view(store.conn, team_id)


@app.put("/api/coach/teams/{team_id}/goal-reward")
def set_team_goal_reward(
    team_id: int,
    body: TeamReward,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What the coach promises the team for reaching the weekly goal. Kept for every week until changed."""
    _own_team(store, principal, team_id)
    return {"reward": challenges_mod.set_reward(store.conn, team_id, body.reward)}


class GameWatchSetting(BaseModel):
    #: None sets the program (directors only); a team id sets that team.
    team_id: int | None = None
    #: Program: off, m, w. Team: "" follows the program, or off, m, w.
    value: str = Field(max_length=3)


class GameWatchSkip(BaseModel):
    team_id: int
    pick_id: int


def _game_watch_view(store: Store, principal: Principal) -> dict[str, Any]:
    team_ids = [int(r["id"]) for r in store.conn.execute(
        "SELECT id FROM teams WHERE org_id = ? ORDER BY name", (principal.org_id,)).fetchall()
        if principal.can_see_team(int(r["id"]))]
    out = game_watch.view(store.conn, principal.org_id, team_ids)
    out["can_set_program"] = bool(principal.is_director)
    return out


@app.get("/api/coach/game-watch")
def get_game_watch(principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """Game of the week: whether it is on for the program and each team, and the game coming up (offdays/game_watch.py)."""
    return _game_watch_view(store, principal)


@app.put("/api/coach/game-watch")
def set_game_watch(body: GameWatchSetting, principal: Principal = Depends(_staff),
                   store: Store = Depends(get_store)) -> dict[str, Any]:
    """A director turns it on for the program or any team; a coach for a team of their own."""
    try:
        if body.team_id is None:
            if not principal.is_director:
                raise HTTPException(status_code=403, detail="only a director sets this for the whole program")
        else:
            _own_team(store, principal, body.team_id)
        # Turning it on is refused while the schedule cannot be read; turning it off never is.
        if body.value in ("m", "w") and not game_watch.readable():
            raise HTTPException(status_code=503, detail=game_watch.UNREADABLE)
        if body.team_id is None:
            game_watch.set_program(store.conn, principal.org_id, body.value)
        else:
            game_watch.set_team(store.conn, body.team_id, body.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _game_watch_view(store, principal)


@app.post("/api/coach/game-watch/skip")
def skip_game_watch(body: GameWatchSkip, principal: Principal = Depends(_staff),
                    store: Store = Depends(get_store)) -> dict[str, Any]:
    """This team is not sent this week's game."""
    _own_team(store, principal, body.team_id)
    if not game_watch.skip(store.conn, body.pick_id, body.team_id, principal.id):
        raise HTTPException(status_code=409, detail="That one has already gone out, or is no longer the pick.")
    return _game_watch_view(store, principal)


@app.post("/api/coach/assignments", status_code=201)
def create_assignment(
    body: CreateAssignmentRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    # An assignment is what the team must do this week; the team's list is
    # what it may do at all. A drill off the list would be assigned work the
    # players cannot open.
    team_list = library.team_offered(
        store.conn, principal.org_id, _org_sport(store, principal.org_id), body.team_id)
    on_list = body.drill_key in {d.key for d in team_list}
    # A drill given to a specialist can be assigned to them, and only them: every named player must have it.
    if not on_list and body.athlete_ids:
        on_list = all(
            body.drill_key in library.athlete_extra_keys(store.conn, a)
            and body.drill_key in {d.key for d in library.offered(
                store.conn, principal.org_id, _org_sport(store, principal.org_id))}
            for a in body.athlete_ids)
    if not on_list:
        raise HTTPException(
            status_code=400,
            detail="that drill is not on this team's list. Add it to the team's "
                   "drills first, then assign it.",
        )
    assignment_id = assignments_mod.create(
        store.conn,
        org_id=principal.org_id,
        team_id=body.team_id,
        created_by=principal.id,
        drill_key=body.drill_key,
        title=body.title,
        starts_on=body.starts_on,
        due_on=body.due_on,
        target_reps=body.target_reps,
        target_sessions=body.target_sessions,
        min_offhand=body.min_offhand,
        notes=body.notes,
        athlete_ids=body.athlete_ids,
    )
    # Announce it immediately -- an assignment nobody is told about is just a
    # row in a table.
    notified = notify.notify_new_assignment(store.conn, assignment_id)
    return {"assignment_id": assignment_id, "athletes_notified": notified}


@app.get("/api/coach/assignments")
def list_assignments(
    team_id: int | None = None,
    include_inactive: bool = False,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Assignments with per-athlete compliance, worst first."""
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    items = [
        a for a in assignments_mod.list_for_org(
            store.conn, principal.org_id, team_id=team_id, include_inactive=include_inactive
        )
        if principal.can_see_team(a.team_id)
    ]
    out = []
    for assignment in items:
        rows = [p.to_dict() for p in assignments_mod.compliance(store.conn, assignment)]
        done = sum(1 for r in rows if r["complete"])
        out.append(
            {
                **assignment.to_dict(),
                "days_remaining": assignment.days_remaining(),
                "athletes": rows,
                "completed_count": done,
                "athlete_count": len(rows),
            }
        )
    return {"assignments": out}


@app.delete("/api/coach/assignments/{assignment_id}")
def deactivate_assignment(
    assignment_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    assignment = assignments_mod.get(store.conn, assignment_id)
    if assignment is None:
        raise HTTPException(status_code=404, detail="unknown assignment")
    owner = store.conn.execute(
        "SELECT org_id FROM assignments WHERE id = ?", (assignment_id,)
    ).fetchone()
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="assignment belongs to another program")
    assignments_mod.deactivate(store.conn, assignment_id)
    return {"assignment_id": assignment_id, "active": False}


@app.get("/api/assignments")
def my_assignments(
    include_closed: bool = False,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The athlete's own assignments with live progress."""
    return {
        "assignments": assignments_mod.for_athlete(
            store.conn, principal.id, only_open=not include_closed
        )
    }


# ----------------------------------------------------------------------
# Notifications
# ----------------------------------------------------------------------

@app.get("/api/notifications")
def get_notifications(
    limit: int = Query(default=30, ge=1, le=100),
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {
        "unread": notify.unread_count(store.conn, principal.id),
        "notifications": notify.feed(store.conn, principal.id, limit),
    }


class MarkReadRequest(BaseModel):
    notification_id: int | None = None


@app.post("/api/notifications/read")
def read_notifications(
    body: MarkReadRequest,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Mark one notification read, or all when no id is given."""
    return {"marked": notify.mark_read(store.conn, principal.id, body.notification_id)}


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(min_length=1, max_length=1000)
    p256dh: str = Field(min_length=1, max_length=400)
    auth: str = Field(min_length=1, max_length=400)


@app.post("/api/notifications/subscribe", status_code=201)
def subscribe_push(
    body: PushSubscribeRequest,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    notify.save_subscription(
        store.conn, principal.id, body.endpoint, body.p256dh, body.auth
    )
    return {"subscribed": True}


@app.get("/.well-known/apple-app-site-association", include_in_schema=False)
def apple_app_site_association() -> JSONResponse:
    """Tells an iPhone which app may open this site's links (offdays/app_links.py). 404 until a Team ID is set."""
    from . import app_links

    body = app_links.association()
    if body is None:
        raise HTTPException(status_code=404, detail="no app is associated with this site")
    return JSONResponse(body, media_type="application/json")


class DeviceRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)
    platform: str = Field(default="", max_length=10)


@app.post("/api/notifications/device", status_code=201)
def register_device(
    body: DeviceRequest,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The phone app says: this person is signed in on this phone. Their alerts then also go to it."""
    if not app_push.valid_token(body.token):
        raise HTTPException(status_code=400, detail="That is not a device token.")
    app_push.save_device(store.conn, principal.id, body.token, body.platform)
    return {"registered": True}


@app.post("/api/notifications/device/forget")
def forget_device(
    body: DeviceRequest,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Signing out on a phone: stop sending this person's alerts to it."""
    return {"forgotten": app_push.forget_device(store.conn, principal.id, body.token)}


@app.get("/api/notifications/vapid-key")
def vapid_key() -> dict[str, Any]:
    """The public key a browser needs to subscribe.

    Empty when push is not configured -- the client then falls back to the
    in-app feed, which needs no third-party service.
    """
    return {"public_key": CONFIG.vapid_public_key}


class BroadcastRequest(BaseModel):
    #: One team, several, or every team the sender runs.
    team_id: int | None = None
    team_ids: list[int] = Field(default_factory=list, max_length=200)
    all_teams: bool = False
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=500)


@app.post("/api/coach/broadcast")
def coach_broadcast(
    body: BroadcastRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A message from a coach or director to the athletes on one team, several, or all of their teams.

    Every parent is given the same words: a copy in the parent's own feed always, and by email unless the
    program's email is on hold (offdays/message_copy.py). A coach reaches only the teams they are assigned to;
    a director or admin reaches any team in the program. An athlete on two of the teams gets it once.
    """
    mine = [int(r["id"]) for r in store.conn.execute(
        "SELECT id FROM teams WHERE org_id = ? ORDER BY id", (principal.org_id,)).fetchall()]
    if body.all_teams:
        wanted = [t for t in mine if principal.can_see_team(t)]
    else:
        wanted = list(dict.fromkeys(([body.team_id] if body.team_id is not None else []) + body.team_ids))
    if not wanted:
        raise HTTPException(status_code=400, detail="Choose a team to send to.")
    for team_id in wanted:
        team = store.conn.execute("SELECT org_id FROM teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            raise HTTPException(status_code=404, detail="unknown team")
        if team["org_id"] != principal.org_id:
            raise HTTPException(status_code=403, detail="team belongs to another program")
        if not principal.can_see_team(team_id):
            raise HTTPException(status_code=403, detail="you are not assigned to that team")
    notify.take_mail_ids()  # only this message's copies are counted below
    out = notify.broadcast_teams(store.conn, wanted, body.title, body.body, principal.id,
                                 from_name=principal.display_name)
    queued = notify.take_mail_ids()
    _send_now(store, queued, background)
    return {
        "sent": out["sent"],
        "teams": len(wanted),
        "parents_copied": out["parents_copied"],
        "parent_emails": len(queued),
        # While this is true parents read their copy in the app only; nothing was emailed and nothing is queued.
        "email_held": not mailer.can_send(store.conn, principal.org_id),
    }


class NudgeMessageRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=500)
    team_id: int | None = None


#: A kid flagged for these is being asked to do less, so a "get back to
#: training" message would be exactly wrong. They are left out, and counted.
_REST_FLAGS = {"load_spike", "needs_rest"}


@app.post("/api/coach/nudge-everyone")
def coach_nudge_message(
    body: NudgeMessageRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One message to everyone on the "Needs a nudge" list.

    The caller supplies words and, optionally, a team to narrow to. They never
    supply recipients: the list is rebuilt here from the same roster the card is
    drawn from, inside the caller's own team scope, so a coach cannot reach a kid
    on a team they do not run. Delivered in the app only; nothing is emailed.
    """
    if body.team_id is not None and not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, body.team_id, "week", scope=principal.scope_filter()
    )
    states = {a["athlete_id"]: store.load_state(a["athlete_id"]).to_dict() for a in athletes}
    athletes = attach_load(athletes, states)
    flagged = [a for a in athletes if a["flags"]]
    resting = [a for a in flagged if _REST_FLAGS & set(a["flags"])]
    targets = [a for a in flagged if not (_REST_FLAGS & set(a["flags"]))]
    from datetime import datetime as _dt, timezone as _tz
    stamp = _dt.now(_tz.utc).isoformat()
    sent = 0
    for a in targets:
        if notify.enqueue(
            store.conn, a["athlete_id"], notify.Kind.COACH_MESSAGE, body.title, body.body,
            dedupe_key=f"{notify.Kind.COACH_MESSAGE}:nudge:{principal.id}:{stamp}",
            from_name=principal.display_name,
        ):
            sent += 1
    store.conn.commit()
    _send_now(store, notify.take_mail_ids(), background)
    return {"sent": sent, "skipped_rest": len(resting), "on_list": len(flagged)}


# ----------------------------------------------------------------------
# Leaderboards
# ----------------------------------------------------------------------

@app.get("/api/leaderboard")
def get_leaderboard(
    board: Literal["xp", "offhand", "streak", "reps", "improvement", "quality"] = "xp",
    window: Literal["week", "month", "season", "all"] = "week",
    team_id: int | None = None,
    age_group: str | None = Query(default=None, description="Cohort board: every team sharing this age group."),
    sport: str | None = Query(default=None, description="Sport-wide board: aggregate across all programs for this sport."),
    limit: int | None = Query(
        default=None,
        ge=1,
        le=200,
        description="Rows to return. The cohort board (age_group=) returns the "
                    "whole cohort when this is omitted; every other board "
                    "defaults to 50.",
    ),
    principal: Principal = Depends(_competitor),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Rank a program, one team, one cohort, or a whole sport. Coaches and directors only.

    Athletes and parents are refused every board (see `_competitor`). Staff see full
    names, except on the sport-wide board, which spans other programs and keeps its
    first-name-and-initial form.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    # Full names where this person can see the whole of what is listed: a director anywhere, a coach on a team
    # that is theirs. A coach asking for the program-wide or age-group list would otherwise be shown other
    # teams' children by name, so for them those stay masked; their own teams' ranking is /api/coach/team-ranking.
    full = principal.team_ids is None or team_id is not None
    if sport:
        rows = leaderboard_sport_wide(
            store.conn,
            sport,
            board=board,
            window=window,
            limit=50 if limit is None else limit,
        )
        return {"board": board, "window": window, "sport": sport, "team_id": team_id, "rows": rows}
    if age_group:
        rows = leaderboard_age_group(
            store.conn,
            principal.org_id,
            age_group,
            board=board,
            window=window,
            limit=limit,
            full_names=full,
        )
        return {
            "board": board,
            "window": window,
            "age_group": age_group,
            "teams": age_group_teams(store.conn, principal.org_id, age_group),
            "rows": rows,
        }
    rows = leaderboard(
        store.conn,
        principal.org_id,
        board=board,
        window=window,
        team_id=team_id,
        limit=50 if limit is None else limit,
        full_names=full,
    )
    return {"board": board, "window": window, "team_id": team_id, "rows": rows}


class TeamBoardSetting(BaseModel):
    players: bool
    parents: bool = False


@app.get("/api/coach/team-boards")
def get_team_boards(principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """Which teams' players, and parents, see their team's leaderboard. Director only."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can choose who sees a team leaderboard")
    return {"teams": team_board.settings(store.conn, principal.org_id)}


@app.put("/api/coach/team-boards/{team_id}")
def put_team_board(team_id: int, body: TeamBoardSetting, principal: Principal = Depends(_staff),
                   store: Store = Depends(get_store)) -> dict[str, Any]:
    """Turn a team's leaderboard on or off for its players, and for their parents. Director only."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can choose who sees a team leaderboard")
    if not team_board.set_team(store.conn, principal.org_id, team_id, body.players, body.parents):
        raise HTTPException(status_code=404, detail="no team with that id in this program")
    return {"teams": team_board.settings(store.conn, principal.org_id)}


@app.get("/api/team-board")
def my_team_board(principal: Principal = Depends(_athlete), store: Store = Depends(get_store)) -> dict[str, Any]:
    """This player's team leaderboards: their own teams the director turned it on for. Empty when none."""
    return {"boards": team_board.for_player(store.conn, principal.id)}


@app.get("/api/parent/athletes/{athlete_id}/team-board")
def parent_team_board(athlete_id: int, principal: Principal = Depends(_principal),
                      store: Store = Depends(get_store)) -> dict[str, Any]:
    """Their child's team leaderboards, only where the director let parents see it. Empty when none."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return {"boards": team_board.for_parent(store.conn, athlete_id)}


@app.get("/api/sessions/{session_id}/quality")
def session_quality(
    session_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The full form breakdown for one session."""
    import json as _json

    row = store.conn.execute(
        "SELECT athlete_id, drill_key, quality_score, quality_json FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="unknown session")
    if row["athlete_id"] != principal.id and not principal.is_staff:
        raise HTTPException(status_code=403, detail="not permitted")

    try:
        report = _json.loads(row["quality_json"]) if row["quality_json"] else None
    except (ValueError, TypeError):
        report = None
    return {"session_id": session_id, "drill_key": row["drill_key"], "quality": report}


@app.post("/api/recovery", status_code=201)
def log_recovery(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Log today as a deliberate rest day.

    Counts toward the streak, so an athlete carrying high load is not forced to
    choose between resting and losing six weeks of consistency.
    """
    try:
        return store.log_recovery_day(principal.id)
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/load")
def my_load(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return store.load_state(principal.id).to_dict()


@app.get("/api/coach/load")
def team_load(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Workload across the roster, athletes needing attention first."""
    rows = store.conn.execute(
        "SELECT u.id, u.display_name FROM users u "
        + ("JOIN team_members tm ON tm.user_id = u.id AND tm.team_id = ? " if team_id else "")
        + "WHERE u.org_id = ? AND u.role = 'athlete' AND u.active = 1",
        ([team_id, principal.org_id] if team_id else [principal.org_id]),
    ).fetchall()

    out = []
    for row in rows:
        state = store.load_state(row["id"])
        out.append({
            "athlete_id": row["id"],
            "display_name": row["display_name"],
            **state.to_dict(),
        })

    severity = {"warning": 0, "caution": 1, "info": 2, None: 3}
    out.sort(key=lambda a: (
        severity.get(
            next((x["level"] for x in a["advisories"] if x["level"] == "warning"), None)
            or next((x["level"] for x in a["advisories"] if x["level"] == "caution"), None),
            3,
        ),
        -(a["acwr"] or 0),
    ))
    return {"athletes": out}


# ----------------------------------------------------------------------
# Programs, roles, and billing
# ----------------------------------------------------------------------

@app.get("/api/orgs/mine")
def my_orgs(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Every program this person holds a role in, and which one is active.

    Pass the chosen org back as an X-Org-Id header on later requests.
    """
    return {
        "active_org_id": principal.org_id,
        "role": principal.role,
        "team_scoped": principal.team_scoped,
        "memberships": [
            {"org_id": m.org_id, "org_name": m.org_name, "role": m.role}
            for m in principal.memberships
        ],
    }


class StaffAssignment(BaseModel):
    user_id: int
    team_id: int


def _tell_coach_about_teams(store: Store, principal: Principal, user_id: int, team_ids: list[int],
                            background: BackgroundTasks) -> bool:
    """Email a coach that they were put on these teams (no code in it). False if it could not be sent."""
    coach = store.conn.execute("SELECT display_name, email FROM users WHERE id = ?", (user_id,)).fetchone()
    names = [r["name"] for r in store.conn.execute(
        f"SELECT name FROM teams WHERE org_id = ? AND id IN ({','.join('?' * len(team_ids))}) ORDER BY name",
        (principal.org_id, *team_ids))] if team_ids else []
    if coach is None or not names:
        return False
    sender = store._invite_sender(principal.org_id, principal.id)
    queued: list[int] = []
    sent = invites_mod.deliver_team_notice(
        store.conn, user_id=user_id, email=coach["email"] or "", coach_name=coach["display_name"],
        org_name=sender["org_name"], director_name=sender["coach_name"], team_names=names,
        can_choose_drills=library.coach_may_pick(store.conn, principal.org_id, user_id), queued_ids=queued)
    _send_now(store, queued, background)
    return sent


@app.post("/api/coach/staff/assign")
def assign_staff(
    body: StaffAssignment,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Put a coach on a team. Directors only -- this grants access to children."""
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can change team assignments"
        )
    team = store.conn.execute(
        "SELECT org_id FROM teams WHERE id = ?", (body.team_id,)
    ).fetchone()
    if team is None or team["org_id"] != principal.org_id:
        raise HTTPException(status_code=404, detail="unknown team")
    member = store.conn.execute(
        "SELECT 1 FROM memberships WHERE user_id = ? AND org_id = ? AND active = 1 "
        "AND role IN ('coach','director')",
        (body.user_id, principal.org_id),
    ).fetchone()
    if member is None:
        raise HTTPException(status_code=404, detail="that person is not in this program")

    already = store.conn.execute(
        "SELECT 1 FROM team_staff WHERE team_id = ? AND user_id = ?", (body.team_id, body.user_id)).fetchone()
    store.assign_staff_to_team(body.user_id, body.team_id)
    emailed = False
    if already is None and body.user_id != principal.id:
        emailed = _tell_coach_about_teams(store, principal, body.user_id, [body.team_id], background)
    return {"assigned": True, "user_id": body.user_id, "team_id": body.team_id, "emailed": emailed}


class RemoveCoach(BaseModel):
    replace_with: int | None = None


@app.post("/api/coach/staff/{user_id}/remove")
def remove_coach(
    user_id: int,
    body: RemoveCoach,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Take a coach out of the program, optionally handing their teams to another coach. Directors only.

    Their access ends at once: their sign-in link and any open session stop working, and they leave every team. What
    they did stays on record. Never a director, never yourself. If they also belong to another program, only this
    membership ends.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can remove a coach")
    if user_id == principal.id:
        raise HTTPException(status_code=400, detail="you cannot remove yourself")
    coach = store.conn.execute(
        "SELECT u.id, u.display_name FROM users u JOIN memberships m ON m.user_id = u.id "
        "WHERE u.id = ? AND m.org_id = ? AND m.role = 'coach' AND m.active = 1", (user_id, principal.org_id),
    ).fetchone()
    if coach is None:
        raise HTTPException(status_code=404, detail="no such coach in this program")
    heir = None
    if body.replace_with is not None:
        if body.replace_with == user_id:
            raise HTTPException(status_code=400, detail="pick a different coach to take over")
        heir = store.conn.execute(
            "SELECT u.id, u.display_name FROM users u JOIN memberships m ON m.user_id = u.id "
            "WHERE u.id = ? AND m.org_id = ? AND m.role IN ('coach','director') AND m.active = 1 AND u.active = 1",
            (body.replace_with, principal.org_id)).fetchone()
        if heir is None:
            raise HTTPException(status_code=404, detail="that coach is not in this program")
    team_rows = store.conn.execute(
        "SELECT t.id, t.name FROM team_staff ts JOIN teams t ON t.id = ts.team_id "
        "WHERE ts.user_id = ? AND t.org_id = ? ORDER BY t.name", (user_id, principal.org_id)).fetchall()
    team_ids = [int(r["id"]) for r in team_rows]
    with transaction(store.conn) as c:
        if heir is not None:
            for tid in team_ids:
                c.execute("INSERT OR IGNORE INTO team_staff(team_id, user_id, created_at) VALUES (?,?,?)",
                          (tid, int(heir["id"]), guardians_mod._iso(guardians_mod._now())))
        c.execute("DELETE FROM team_staff WHERE user_id = ? AND team_id IN (SELECT id FROM teams WHERE org_id = ?)",
                  (user_id, principal.org_id))
        c.execute("UPDATE memberships SET active = 0 WHERE user_id = ? AND org_id = ?", (user_id, principal.org_id))
        others = c.execute("SELECT COUNT(*) FROM memberships WHERE user_id = ? AND active = 1",
                           (user_id,)).fetchone()[0]
        if not others:
            c.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
        c.execute("DELETE FROM login_links WHERE user_id = ?", (user_id,))
    passwords_mod.end_sessions(store.conn, user_id)
    store.conn.commit()
    notified = False
    if heir is not None and team_ids:
        notified = _tell_coach_about_teams(store, principal, int(heir["id"]), team_ids, background)
    left = []
    if heir is None:
        for r in team_rows:
            has = store.conn.execute(
                "SELECT 1 FROM team_staff ts JOIN memberships m ON m.user_id = ts.user_id AND m.org_id = ? "
                "WHERE ts.team_id = ? AND m.active = 1 AND m.role = 'coach'", (principal.org_id, r["id"])).fetchone()
            if has is None:
                left.append(r["name"])
    return {"removed": True, "user_id": user_id, "display_name": coach["display_name"],
            "teams": [r["name"] for r in team_rows], "replaced_by": heir["display_name"] if heir else None,
            "notified": notified, "teams_without_coach": left}


@app.post("/api/coach/staff/unassign")
def unassign_staff(
    body: StaffAssignment,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can change team assignments"
        )
    store.unassign_staff_from_team(body.user_id, body.team_id)
    return {"assigned": False, "user_id": body.user_id, "team_id": body.team_id}


class CreateStaffRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    email: str | None = Field(default=None, max_length=200)
    team_ids: list[int] = Field(default_factory=list, max_length=50)


@app.post("/api/coach/staff", status_code=201)
def create_staff(
    body: CreateStaffRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Add a coach to the program. Directors only.

    This is the director's second move after signing up, before the roster:
    name the coaches, put each on their teams, and the system emails every
    one of them a standing sign-in link. The code is also returned once so a
    director with a coach standing next to them can read it out; it is
    stored only as a hash.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can add coaches")
    email = (body.email or "").strip() or None
    for team_id in body.team_ids:
        team = store.conn.execute(
            "SELECT org_id FROM teams WHERE id = ?", (team_id,)
        ).fetchone()
        if team is None or team["org_id"] != principal.org_id:
            raise HTTPException(status_code=404, detail=f"unknown team {team_id}")
    # One person runs several teams from one login. The same email in the same
    # program is the same person: give them the extra teams, and do not make a
    # second account, a second code or a second welcome. Matched on email only;
    # two different people can share a name, and one wrong merge would hand a
    # stranger another coach's teams.
    existing = None
    if email:
        existing = store.conn.execute(
            "SELECT u.id, u.display_name FROM users u "
            "JOIN memberships m ON m.user_id = u.id AND m.org_id = ? "
            "WHERE u.active = 1 AND m.role = 'coach' AND m.active = 1 "
            "AND lower(trim(u.email)) = ? ORDER BY u.id LIMIT 1",
            (principal.org_id, email.lower()),
        ).fetchone()
    if existing is not None:
        added = []
        for team_id in body.team_ids:
            had = store.conn.execute("SELECT 1 FROM team_staff WHERE team_id = ? AND user_id = ?",
                                     (team_id, int(existing["id"]))).fetchone()
            store.assign_staff_to_team(int(existing["id"]), team_id)
            if had is None:
                added.append(team_id)
        told = _tell_coach_about_teams(store, principal, int(existing["id"]), added, background) if added else False
        return {
            "user_id": int(existing["id"]), "display_name": existing["display_name"],
            "email": email, "code": None, "link": None, "subject": "", "text": "",
            "team_ids": body.team_ids, "emailed": told, "reused": True,
            "smtp_configured": mailer.can_send(store.conn, principal.org_id),
        }
    coach = store.create_user(principal.org_id, "coach", body.display_name, email=email)
    for team_id in body.team_ids:
        store.assign_staff_to_team(coach["id"], team_id)
    sender = store._invite_sender(principal.org_id, principal.id)
    team_names = [r["name"] for r in store.conn.execute(
        f"SELECT name FROM teams WHERE org_id = ? AND id IN ({','.join('?' * len(body.team_ids))}) ORDER BY name",
        (principal.org_id, *body.team_ids))] if body.team_ids else []
    queued: list[int] = []
    emailed = invites_mod.deliver_staff(
        store.conn,
        user_id=coach["id"],
        email=email or "",
        coach_name=body.display_name,
        org_name=sender["org_name"],
        director_name=sender["coach_name"],
        code=coach["token"],
        team_names=team_names,
        queued_ids=queued,
    )
    _send_now(store, queued, background)
    subject, _html, text = invites_mod.compose_staff(
        coach_name=body.display_name, org_name=sender["org_name"],
        director_name=sender["coach_name"], code=coach["token"], team_names=team_names,
    )
    return {
        "user_id": coach["id"],
        "display_name": body.display_name,
        "email": email,
        "code": coach["token"],
        "link": guardians_mod.signin_link(coach["token"]),
        "subject": subject,
        "text": text,
        "team_ids": body.team_ids,
        "emailed": emailed,
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
    }


@app.get("/api/coach/staff")
def list_staff(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    rows = store.conn.execute(
        "SELECT u.id, u.display_name, m.role, u.email FROM memberships m "
        "JOIN users u ON u.id = m.user_id "
        "WHERE m.org_id = ? AND m.role IN ('coach','director') AND m.active = 1 "
        "ORDER BY m.role, u.display_name",
        (principal.org_id,),
    ).fetchall()

    out = []
    for row in rows:
        teams = [
            dict(t) for t in store.conn.execute(
                "SELECT t.id, t.name FROM team_staff ts JOIN teams t ON t.id = ts.team_id "
                "WHERE ts.user_id = ? AND t.org_id = ?",
                (row["id"], principal.org_id),
            )
        ]
        out.append({**dict(row), "teams": teams, "sees_whole_program": not teams,
                    "can_choose_drills": (row["role"] == "director"
                                          or library.coach_may_pick(
                                              store.conn, principal.org_id, row["id"]))})
    return {"staff": out}


class AddAdminRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=200)


class HandOverRequest(BaseModel):
    confirm_name: str = Field(max_length=200)
    step_down: bool = False


def _need_director(principal: Principal) -> None:
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can see the admins")


def _need_owner(principal: Principal, store: Store) -> None:
    _need_director(principal)
    if not admins_mod.is_owner(store.conn, principal.org_id, principal.id):
        owner = admins_mod.list_admins(store.conn, principal.org_id, principal.id)["owner_name"] or "the owner"
        raise HTTPException(status_code=403, detail=f"only {owner}, who owns the program, can do this")


def _admin_call(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs)
    except admins_mod.AdminError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@app.get("/api/coach/admins")
def get_admins(principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """The program's admins and who owns it. Any director may look."""
    _need_director(principal)
    return admins_mod.list_admins(store.conn, principal.org_id, principal.id)


@app.post("/api/coach/admins", status_code=201)
def add_admin(
    body: AddAdminRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Make someone an admin: a director's access (rosters, teams, coaches, invites). Owner only.

    They are emailed their sign-in; the link is also returned so the owner can pass it on while email is on hold.
    A coach with the same email is promoted rather than duplicated.
    """
    _need_owner(principal, store)
    queued: list[int] = []
    out = _admin_call(admins_mod.add_admin, store, principal.org_id, principal.id,
                      display_name=body.display_name, email=body.email, queued=queued)
    _send_now(store, queued, background)
    return out


@app.post("/api/coach/admins/{user_id}/remove")
def remove_admin(user_id: int, principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """End an admin's access at once, on every device. Owner only; never the owner."""
    _need_owner(principal, store)
    return _admin_call(admins_mod.remove_admin, store.conn, principal.org_id, principal.id, user_id)


@app.post("/api/coach/admins/{user_id}/make-owner")
def hand_over_program(
    user_id: int,
    body: HandOverRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Hand the program to another admin. Owner only, with the program's name typed to confirm.

    Both people are emailed. With `step_down` the caller's own access ends as well; otherwise they stay an admin.
    """
    _need_owner(principal, store)
    queued: list[int] = []
    out = _admin_call(admins_mod.hand_over, store.conn, principal.org_id, principal.id, user_id,
                      confirm_name=body.confirm_name, step_down=body.step_down, queued=queued)
    _send_now(store, queued, background)
    return out


@app.get("/api/billing")
def get_billing(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    subscription = billing_mod.get_subscription(store.conn, principal.org_id)
    return {
        **subscription.to_dict(),
        "plans": [p.to_dict() for p in billing_mod.PLANS],
        "recommended": billing_mod.recommend(store.conn, principal.org_id),
        "history": billing_mod.history(store.conn, principal.org_id, 20),
    }


@app.get("/api/billing/quote")
def billing_quote(
    plan: str,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What a plan would cost this program at its current size."""
    return billing_mod.quote(store.conn, principal.org_id, plan)


class ChangePlanRequest(BaseModel):
    plan_code: str = Field(max_length=40)
    seats: int = Field(default=0, ge=0, le=100_000)


@app.post("/api/billing/plan")
def change_plan(
    body: ChangePlanRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can change the plan"
        )
    if not admins_mod.is_owner(store.conn, principal.org_id, principal.id):
        raise HTTPException(status_code=403, detail="only the program's owner can change the plan")
    subscription = billing_mod.start_subscription(
        store.conn, principal.org_id, body.plan_code,
        trial=False, seats=body.seats, actor=principal.display_name,
    )
    return subscription.to_dict()


# ----------------------------------------------------------------------
# Weekly digest
# ----------------------------------------------------------------------

def _digest_team(principal: Principal, store: Store, team_id: int | None) -> int | None:
    """Which team's report this caller may read: one of their own, in their own program.

    With no team asked for, a coach assigned to teams gets their first team's report (the one their Monday
    email carries), and a director or an unassigned coach gets the whole program's.
    """
    if team_id is None:
        return min(principal.team_ids) if principal.team_ids else None
    team = store.conn.execute("SELECT org_id FROM teams WHERE id = ?", (team_id,)).fetchone()
    if team is None or team["org_id"] != principal.org_id:
        raise HTTPException(status_code=404, detail="unknown team")
    if not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return team_id


@app.get("/api/coach/digest")
def get_digest(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Last week's team numbers, as data."""
    report = digest_mod.compute(store.conn, principal.org_id, team_id=_digest_team(principal, store, team_id))
    return {"subject": digest_mod.subject_line(report), **report.to_dict()}


@app.get("/api/coach/digest/preview", response_class=HTMLResponse)
def preview_digest(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> str:
    """The digest exactly as it will arrive by email.

    A coach who wants to forward it, print it, or paste it into a team channel
    can do so from here without waiting for Monday.
    """
    report = digest_mod.compute(store.conn, principal.org_id, team_id=_digest_team(principal, store, team_id))
    dashboard = (
        f"{CONFIG.app_base_url.rstrip('/')}/app/coach.html"
        if CONFIG.app_base_url else ""
    )
    return digest_mod.render_html(report, dashboard)


class SendDigestRequest(BaseModel):
    team_id: int | None = None
    # Defaults to the requesting coach, so the common case is "send me a copy".
    to: str | None = Field(default=None, max_length=200)


@app.post("/api/coach/digest/send")
def send_digest(
    body: SendDigestRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Queue this week's digest and try to deliver it immediately.

    Queued first even for a manual send, so a failure is retried by the same
    worker that handles the Monday run rather than silently lost.
    """
    report = digest_mod.compute(store.conn, principal.org_id, team_id=_digest_team(principal, store, body.team_id))
    recipient = body.to or store.conn.execute(
        "SELECT email FROM users WHERE id = ?", (principal.id,)
    ).fetchone()["email"]

    if not mailer.looks_like_email(recipient):
        raise HTTPException(
            status_code=400,
            detail="No email address on file. Add one, or pass an address to send to.",
        )
    if mailer.is_suppressed(store.conn, recipient):
        raise HTTPException(
            status_code=400,
            detail=f"{recipient} has unsubscribed or previously bounced.",
        )

    dashboard = (
        f"{CONFIG.app_base_url.rstrip('/')}/app/coach.html"
        if CONFIG.app_base_url else ""
    )
    unsubscribe = mailer.unsubscribe_url(principal.id, mailer.Kind.COACH_DIGEST)
    subject = digest_mod.subject_line(report)

    # A manual send is on demand, so it carries a timestamp in its dedupe key
    # rather than collapsing into the week's scheduled copy.
    queued = mailer.enqueue(
        store.conn,
        to_email=recipient,
        subject=subject,
        html=digest_mod.render_html(report, dashboard, unsubscribe_url=unsubscribe),
        text=digest_mod.render_text(report, dashboard, unsubscribe_url=unsubscribe),
        kind=mailer.Kind.COACH_DIGEST,
        dedupe_key=f"manual:{principal.id}:{body.team_id or 'org'}:{_utcnow_stamp()}",
        user_id=principal.id,
    )
    if queued is None:
        raise HTTPException(
            status_code=400,
            detail="Not queued, because you have unsubscribed from the weekly digest.",
        )

    stats = mailer.flush(store.conn, limit=5)
    row = store.conn.execute(
        "SELECT status, last_error FROM email_outbox WHERE id = ?", (queued,)
    ).fetchone()
    delivered = row["status"] == "sent"

    return {
        "to": recipient,
        "queued": True,
        "delivered": delivered,
        "status": row["status"],
        "subject": subject,
        "stats": stats,
        "note": None if (delivered and CONFIG.smtp_configured) else (
            "Email is not configured on this server, so nothing left the machine. "
            "The digest is still viewable and printable from the preview."
            if not CONFIG.smtp_configured else
            f"Queued but not yet delivered ({row['last_error'][:120]}). "
            "It will be retried automatically."
        ),
    }


# ----------------------------------------------------------------------
# Delivery webhooks
# ----------------------------------------------------------------------

@app.post("/api/webhooks/email/{provider}")
async def email_webhook(
    provider: str,
    request: Request,
    store: Store = Depends(get_store),
) -> JSONResponse:
    """Receive delivery events from a mail provider.

    Deliberately outside the bearer-token auth: the caller is a provider, not a
    user. Authenticity comes from the provider's own signature over the raw
    body, which is why this reads the body itself rather than declaring a
    model -- a parsed and re-serialized payload no longer matches what was
    signed.
    """
    secret = CONFIG.webhook_secrets.get(provider, "")
    body = await request.body()

    if len(body) > webhooks_mod.MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="payload too large")

    try:
        # Through the same one-at-a-time worker as every sync endpoint: this
        # handler is async, so without this it would touch the shared
        # connection from the event loop while a worker thread is using it.
        result = await run_in_threadpool(
            webhooks_mod.handle,
            provider, dict(request.headers), body, secret, store.conn,
        )
    except webhooks_mod.WebhookError as exc:
        message = str(exc)
        if "verification" in message:
            # Deliberately terse. Telling an unauthenticated caller *why* the
            # signature failed helps them make the next one succeed.
            raise HTTPException(status_code=401, detail="unauthorized") from None
        # Verified but unreadable: accept it so the provider does not disable
        # the endpoint over a shape we have not seen, and log it for us.
        logger.warning("unreadable %s webhook: %s", provider, message)
        return JSONResponse(status_code=202, content={"accepted": True, "note": message})

    return JSONResponse(status_code=200, content=result)


@app.get("/api/coach/staples")
def get_staples(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Freshness of the pre-fetched revocation answers.

    Surfaced because a stale staple is the condition that makes strict mode
    start refusing webhooks, and it should be visible before that happens
    rather than discovered by it.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director access required")
    return {
        **staple_mod.summary(store.conn),
        "strict_mode": CONFIG.sns_revocation_strict,
        "revocation_enabled": CONFIG.sns_check_revocation,
    }


@app.get("/api/coach/bounces")
def get_bounces(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Addresses that are failing, so someone can go and fix them."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director access required")
    return {
        **webhooks_mod.bounce_summary(store.conn),
        "recent_events": webhooks_mod.recent_events(store.conn, 25),
        "configured_providers": [
            name for name, secret in CONFIG.webhook_secrets.items() if secret
        ],
    }


class UnsuppressRequest(BaseModel):
    email: str = Field(min_length=3, max_length=200)


@app.post("/api/coach/bounces/unsuppress")
def unsuppress_address(
    body: UnsuppressRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Put a corrected address back into circulation.

    Refuses a spam complaint: someone who reported the mail did not ask to be
    put back on the list, and an admin should not be able to override
    that on their behalf.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director access required")

    complained = store.conn.execute(
        "SELECT 1 FROM webhook_events WHERE email = ? AND event_type = ? LIMIT 1",
        (body.email.strip().lower(), webhooks_mod.EventType.COMPLAINT),
    ).fetchone()
    if complained:
        raise HTTPException(
            status_code=400,
            detail="That recipient reported the mail as spam. They have to opt "
                   "back in themselves.",
        )

    mailer.unsuppress(store.conn, body.email)
    return {"email": body.email, "suppressed": False}


# ----------------------------------------------------------------------
# Email delivery
# ----------------------------------------------------------------------

@app.get("/api/email/unsubscribe", response_class=HTMLResponse)
def unsubscribe(token: str) -> str:
    """One-click unsubscribe. Unauthenticated by design.

    Someone who wants out is holding an email, not a login. Requiring them to
    sign in to stop receiving mail is how a message gets marked as spam
    instead, which costs far more than the one recipient.
    """
    store = get_store()
    verified = mailer.verify_unsubscribe(token)
    if verified is None:
        return (
            "<!doctype html><meta charset='utf-8'>"
            "<body style='font-family:system-ui;padding:40px;max-width:32rem'>"
            "<h2>That link is not valid</h2>"
            "<p>It may have been altered in transit. Reply to the email and we "
            "will take you off the list.</p></body>"
        )

    user_id, kind = verified
    mailer.set_preference(store.conn, user_id, kind, False)
    row = store.conn.execute(
        "SELECT display_name FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    who = row["display_name"] if row else "You"

    return (
        "<!doctype html><meta charset='utf-8'>"
        "<body style='font-family:system-ui;padding:40px;max-width:32rem;line-height:1.6'>"
        f"<h2>Unsubscribed</h2><p>{who} will no longer receive "
        + ("an email copy of the messages your athlete is sent" if kind == mailer.Kind.MESSAGE_COPY
           else "an email when another coach sends a film clip to a team" if kind == clip_share.MAIL_KIND
           else "the weekly email")
        + ".</p>"
        "<p style='color:#5b6b7c'>Alerts inside the app are unaffected, and this "
        "changes nothing for your athletes. You can turn the email back on from "
        "your dashboard at any time.</p></body>"
    )


@app.get("/api/email/stop", response_class=HTMLResponse)
def stop_reminders(token: str) -> str:
    """Take an address off the list. For a parent who has no account yet and wants the weekly invite to stop.

    Unauthenticated for the same reason as unsubscribe: they are holding an email, not a login. The address is
    suppressed, so nothing more is sent to it, and the Families tab shows it as unsubscribed.
    """
    address = mailer.verify_stop(token)
    page = "<!doctype html><meta charset='utf-8'><body style='font-family:system-ui;padding:40px;max-width:32rem'>"
    if address is None:
        return page + "<h2>That link is not valid</h2><p>It may have been altered in transit. Reply to the email and we will take you off the list.</p></body>"
    mailer.suppress(get_store().conn, address, "unsubscribed")
    return page + "<h2>Done</h2><p>0FFDAYS will not email this address again. If that was a mistake, ask your coach to invite you again.</p></body>"


@app.post("/api/email/unsubscribe")
def unsubscribe_one_click(token: str) -> dict[str, Any]:
    """The POST an email client sends for List-Unsubscribe-Post."""
    store = get_store()
    verified = mailer.verify_unsubscribe(token)
    if verified is None:
        raise HTTPException(status_code=400, detail="invalid token")
    user_id, kind = verified
    mailer.set_preference(store.conn, user_id, kind, False)
    return {"unsubscribed": True, "kind": kind}


@app.get("/api/email/preferences")
def get_email_preferences(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"preferences": mailer.preferences(store.conn, principal.id)}


class EmailPreference(BaseModel):
    kind: str = Field(max_length=60)
    enabled: bool


@app.post("/api/email/preferences")
def set_email_preference(
    body: EmailPreference,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    mailer.set_preference(store.conn, principal.id, body.kind, body.enabled)
    return {"preferences": mailer.preferences(store.conn, principal.id)}


@app.get("/api/coach/outbox")
def get_outbox(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Delivery status, so "did the coach get it?" has an answer."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director access required")
    return {
        **mailer.outbox_summary(store.conn, 40),
        "smtp_configured": CONFIG.smtp_configured,
    }


# ----------------------------------------------------------------------
# Roster import
# ----------------------------------------------------------------------

# The file arrives as text inside a JSON body rather than as a multipart
# upload. That keeps the invariant that every request body on this API is
# application/json, which is what makes "no endpoint accepts a file" checkable
# rather than merely stated.
class RosterFile(BaseModel):
    content: str = Field(min_length=1, max_length=2_000_000)


@app.post("/api/coach/roster/preview")
def preview_roster(
    body: RosterFile,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Parse a roster file and say exactly what importing it would do.

    Nothing is written. Applying is a separate, explicit call. Refused before the season's dates are set, so the
    director hears it before matching columns rather than after.
    """
    _season_first(store, principal.org_id)
    plan = store.resolve_import(
        principal.org_id,
        roster_mod.parse(body.content, sport=_org_sport(store, principal.org_id)),
    )
    return plan.to_dict()


class RosterImport(BaseModel):
    content: str = Field(min_length=1, max_length=2_000_000)
    team_id: int
    invite_guardians: bool = True
    filename: str = Field(default="", max_length=200)
    # Printed one-time athlete codes, for a family with no email on file.
    # Off by default: a kid is invited by their parent, not by the program.
    print_slips: bool = False


@app.post("/api/coach/roster/import", status_code=201)
def import_roster(
    body: RosterImport,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Create and update athletes from a roster file.

    Re-parsed here rather than trusting a plan echoed back by the client: a
    plan is a preview, not an instruction, and accepting one would let a
    modified payload create athletes the file never contained.
    """
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    _season_first(store, principal.org_id)
    plan = store.resolve_import(
        principal.org_id,
        roster_mod.parse(body.content, sport=_org_sport(store, principal.org_id)),
    )
    queued: list[int] = []
    result = store.apply_import(
        principal.org_id, body.team_id, plan, principal.id,
        issue_guardian_invites=body.invite_guardians,
        filename=body.filename,
        kid_claim_codes=body.print_slips,
        queued_sink=queued,
    )
    _send_now(store, queued, background)
    return {"summary": plan.to_dict()["summary"], **result, "smtp_configured": mailer.can_send(store.conn, principal.org_id)}


@app.get("/api/coach/roster/imports")
def list_roster_imports(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Roster files applied to this program, so a wrong one can be taken back."""
    return {"imports": store.roster_imports(principal.org_id)}


@app.delete("/api/coach/roster/imports/{import_id}")
def delete_roster_import(
    import_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Take back an upload. Director only: it removes athletes."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can delete an uploaded roster")
    try:
        return store.delete_roster_import(principal.org_id, import_id)
    except StoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Roster links -- keeping a roster in step with wherever it already lives
# ---------------------------------------------------------------------------


@app.get("/api/coach/roster/providers")
def roster_providers() -> dict[str, Any]:
    """What a team can connect to, and how honest we are about each."""
    return {
        "providers": [
            {
                "key": p.key,
                "label": p.label,
                "credential_label": p.credential_label,
                "team_field": p.team_field,
                "help_url": p.help_url,
                "verified": p.verified,
                "note": p.note,
            }
            for p in roster_sync.PROVIDERS
        ]
    }


class RosterLink(BaseModel):
    team_id: int
    provider: str = Field(min_length=1, max_length=40)
    # Reaches back into a system holding children's contact details. It is
    # stored, used by the sync, and never read back out.
    token: str = Field(min_length=1, max_length=4_000)
    remote_ref: str = Field(min_length=1, max_length=200)


# ------------------------------------------------------------ TeamSnap
#
# The director connects his TeamSnap account once (OAuth, read scope);
# the token lives on the organisation. Then any team in the program can be
# linked to a TeamSnap team by picking it from a list, and the existing
# roster-link machinery (preview, apply, auto-sync, departures reported not
# applied) does the rest with that token.


@app.get("/api/teamsnap/status")
def teamsnap_status(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"offered": CONFIG.teamsnap_configured, **store.teamsnap_status(principal.org_id)}


@app.get("/api/teamsnap/connect")
def teamsnap_connect(
    principal: Principal = Depends(_staff),
) -> dict[str, Any]:
    """Where to send the director. The page opens it; TeamSnap sends him back
    to /api/teamsnap/callback with a code tied to this program by the signed
    state."""
    if not CONFIG.teamsnap_configured:
        raise HTTPException(status_code=404, detail="TeamSnap is not set up on this server")
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can connect TeamSnap")
    state = teamsnap_mod.make_state(CONFIG.secret_key or "dev", principal.org_id, principal.id)
    return {"url": teamsnap_mod.authorize_url(
        CONFIG.teamsnap_client_id, _teamsnap_redirect(), state)}


def _teamsnap_redirect() -> str:
    return CONFIG.app_base_url.rstrip("/") + "/api/teamsnap/callback"


@app.get("/api/teamsnap/callback")
async def teamsnap_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    store: Store = Depends(get_store),
) -> Response:
    """TeamSnap sends the director here after consent. No bearer token on
    this request (it is a browser redirect), so the signed state is what
    says which program and which director."""
    from fastapi.responses import RedirectResponse
    from urllib.parse import quote
    back = "/app/coach.html?teamsnap=1"
    if error:
        return RedirectResponse(back + "&teamsnap=denied", status_code=303)
    try:
        org_id, user_id = teamsnap_mod.read_state(CONFIG.secret_key or "dev", state)
        tok = await run_in_threadpool(
            teamsnap_mod.exchange_code, CONFIG.teamsnap_client_id,
            CONFIG.teamsnap_client_secret, _teamsnap_redirect(), code)
        who = await run_in_threadpool(teamsnap_mod.me, tok["access_token"])
        label = " ".join(x for x in (who.get("first_name"), who.get("last_name")) if x) or "TeamSnap account"
        store.set_teamsnap(org_id, tok["access_token"], label)
    except teamsnap_mod.TeamSnapError as exc:
        return RedirectResponse(back + "&teamsnap=error&why=" + quote(str(exc)), status_code=303)
    return RedirectResponse(back + "&teamsnap=connected", status_code=303)


@app.get("/api/teamsnap/teams")
async def teamsnap_teams(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The TeamSnap teams the connected account can see, to pick from."""
    token = store.teamsnap_token(principal.org_id)
    if not token:
        raise HTTPException(status_code=409, detail="connect TeamSnap first")
    try:
        teams = await run_in_threadpool(teamsnap_mod.teams, token)
    except teamsnap_mod.TeamSnapError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"teams": teams}


class TeamSnapLink(BaseModel):
    team_id: int
    teamsnap_team_id: str = Field(min_length=1, max_length=40)


@app.post("/api/teamsnap/link", status_code=201)
def teamsnap_link(
    body: TeamSnapLink,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Link one of our teams to one of theirs, using the program's token,
    then dry-run it exactly like any other roster link."""
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    token = store.teamsnap_token(principal.org_id)
    if not token:
        raise HTTPException(status_code=409, detail="connect TeamSnap first")
    link = store.link_roster(
        principal.org_id, body.team_id, "teamsnap", token, body.teamsnap_team_id, principal.id)
    return {"link": link, "preview": store.sync_roster(
        principal.org_id, body.team_id, "teamsnap", dry_run=True)}


@app.delete("/api/teamsnap")
def teamsnap_disconnect(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can disconnect TeamSnap")
    store.set_teamsnap(principal.org_id, "", "")
    return {"connected": False}


@app.post("/api/coach/roster/link", status_code=201)
def link_roster(
    body: RosterLink,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Connect a team to its roster source, then immediately dry-run it.

    The dry run is not optional. A wrong team id is the overwhelmingly common
    first mistake here, and it looks exactly like a real roster until somebody
    reads the names.
    """
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    link = store.link_roster(
        principal.org_id, body.team_id, body.provider,
        body.token, body.remote_ref, principal.id,
    )
    return {"link": link, "preview": store.sync_roster(
        principal.org_id, body.team_id, body.provider, dry_run=True)}


@app.get("/api/coach/roster/links")
def roster_links(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"links": [
        link for link in store.roster_links(principal.org_id)
        if principal.can_see_team(link["team_id"])
    ]}


class RosterSyncRequest(BaseModel):
    team_id: int
    provider: str = Field(min_length=1, max_length=40)
    apply: bool = False


@app.post("/api/coach/roster/sync")
def sync_roster(
    body: RosterSyncRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    if body.apply:
        _season_first(store, principal.org_id)
    return store.sync_roster(
        principal.org_id, body.team_id, body.provider,
        dry_run=not body.apply, actor_id=principal.id,
    )


class RosterAutoSync(BaseModel):
    team_id: int
    provider: str = Field(min_length=1, max_length=40)
    on: bool


@app.post("/api/coach/roster/auto-sync")
def set_roster_auto_sync(
    body: RosterAutoSync,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Hand the sync permission to write, once a coach has seen a run."""
    if not principal.can_see_team(body.team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    if body.on:
        # Not merely "a run happened" -- connecting dry-runs, so that would
        # always be true and would guard nothing. A run that *worked* is the
        # evidence that the team id is right, and a wrong team id is the
        # mistake this is here to keep off a schedule.
        link = store.roster_link(body.team_id, body.provider)
        last = link["last_result"] or {}
        if not last.get("ok"):
            raise HTTPException(
                status_code=400,
                detail=(
                    "the last sync did not succeed, so this cannot run "
                    "unattended yet: " + (last.get("error") or "it has not run")
                ),
            )
    return store.set_roster_auto_sync(
        principal.org_id, body.team_id, body.provider, body.on)


@app.delete("/api/coach/roster/link")
def unlink_roster(
    team_id: int,
    provider: str,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Disconnect. Athletes already imported stay -- they are ours now."""
    if not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return {"removed": store.unlink_roster(principal.org_id, team_id, provider)}


@app.get("/api/coach/roster/template")
def roster_template() -> dict[str, Any]:
    """A sample file, for a coach who has no export to start from."""
    return {
        "filename": "offdays-roster-template.csv",
        "content": (
            "First Name,Last Name,#,Position,Birth Year,Shoots,"
            "Parent Name,Parent Email,Parent Phone,Parent 2 Name,Parent 2 Email,Parent 2 Phone\n"
            "Jordan,Pierce,14,Midfield,2011,Right,"
            "Dana Pierce,parent1@example.com,615 555 0100,Lee Pierce,parent1b@example.com,\n"
            "Sam,Rivera,7,Attack,2010,Left,"
            "Maria Rivera,parent2@example.com,,,,\n"
        ),
        "notes": [
            "Column names are matched loosely -- Jersey #, No., and Number all work.",
            "Parent name, email and phone are kept for the program's parent list, "
            "and a second parent's columns are kept too. Only an email can be "
            "sent an invite.",
            "Only a name column is required. Everything else is optional.",
            "Grade or Class Of works instead of Birth Year, but ages from those "
            "are estimates and the athlete is treated as a minor.",
            "A parent email issues a guardian invite automatically.",
        ],
    }


class ClaimRequest(BaseModel):
    code: str = Field(min_length=4, max_length=40)


@app.post("/api/claim")
def claim_account(
    body: ClaimRequest, request: Request, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Exchange a printed claim code for a login token. Unauthenticated by design."""
    attempt = throttle.Attempt.for_code(_client_host(request), body.code)
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        result = store.claim_account(body.code)
    except StoreError as exc:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    throttle.record_success(store.conn, attempt)
    return result


# ----------------------------------------------------------------------
# Guardians
# ----------------------------------------------------------------------

class InviteRequest(BaseModel):
    athlete_id: int
    email: str | None = Field(default=None, max_length=200)


@app.post("/api/coach/guardian-invites", status_code=201)
def create_guardian_invite(
    body: InviteRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Issue an invite code for a guardian. Shown once, stored hashed."""
    owner = store.conn.execute(
        "SELECT org_id FROM users WHERE id = ?", (body.athlete_id,)
    ).fetchone()
    if owner is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="athlete belongs to another program")
    if not _staff_sees(store, principal, body.athlete_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that athlete's team")
    invite = guardians_mod.create_invite(
        store.conn, body.athlete_id, principal.id, body.email
    )
    # With an address the invite goes out by email as well as being shown.
    # Without one the coach reads the code out, which is the pilot path.
    queued: list[int] = []
    sent = invites_mod.deliver(
        store.conn, invite, queued_ids=queued, **store._invite_sender(principal.org_id, principal.id)
    )
    _send_now(store, queued, background)
    subject, html, text = invites_mod.compose(
        athlete_name=invite["athlete_name"], code=invite["code"], also=invite.get("also_names") or (),
        reply_to=invites_mod.staff_reply_to(store.conn, principal.id),
        **store._invite_sender(principal.org_id, principal.id),
    )
    return {
        **invite, "link": invites_mod.invite_link(invite["code"]),
        "subject": subject, "text": text, "html": html, "emailed": sent,
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
    }


def _one_team_scope(principal: Principal, store: Store, team_id: int | None) -> list[int] | None:
    """The team ids a read should cover: the caller's own, or one team they may see.

    A director (team_ids None) sees every team in the program, and may narrow to
    one. A coach sees their teams, and may narrow to one of them. A team from
    another program is refused for everyone, so a guessed id leaks nothing.
    """
    if team_id is None:
        return principal.team_ids
    row = store.conn.execute("SELECT org_id FROM teams WHERE id = ?", (team_id,)).fetchone()
    if row is None or row["org_id"] != principal.org_id:
        raise HTTPException(status_code=404, detail="unknown team")
    if not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return [team_id]


@app.get("/api/coach/families")
def coach_families(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where every family is between the roster upload and a kid who trains.

    One row per athlete with the stage they are at, whose move it is, and
    the parent the program holds for them. A coach sees their teams; a
    director sees the program. Read fresh every call.
    """
    return funnel_mod.funnel(store.conn, principal.org_id,
                             team_ids=_one_team_scope(principal, store, team_id))


class NudgeRequest(BaseModel):
    athlete_id: int
    intro: str = Field(default="", max_length=invites_mod.MAX_INTRO)
    #: Which of the athlete's parents on file. Empty is the first one.
    email: str = Field(default="", max_length=200)


def _send_now(store: Store, queued: list[int], background: BackgroundTasks) -> None:
    """Hand what was just queued to the mail provider right after the response, not at the next hourly run.

    The hourly job stays as the safety net: anything this misses (a provider hiccup) is retried there.
    """
    if queued:
        background.add_task(mailer.flush, store.conn, only_ids=list(queued))


def _invite_parent(principal: Principal, store: Store, athlete_id: int, email: str, intro: str,
                   queued: list[int] | None, family: list[int]) -> dict[str, Any]:
    """Make an invite for this athlete addressed to `email`, send it if the program is sending, and hand back the
    message either way so a director whose email is on hold can send it themselves."""
    invite = guardians_mod.create_invite(store.conn, athlete_id, principal.id, email)
    sent = invites_mod.deliver(
        store.conn, invite, intro=intro, queued_ids=queued,
        **store._invite_sender(principal.org_id, principal.id)
    )
    subject, html, text = invites_mod.compose(
        athlete_name=invite["athlete_name"], code=invite["code"], also=invite.get("also_names") or (),
        intro=intro, reply_to=invites_mod.staff_reply_to(store.conn, principal.id),
        **store._invite_sender(principal.org_id, principal.id),
    )
    return {
        "athlete_id": athlete_id,
        "covers": [invite["athlete_name"], *(invite.get("also_names") or [])],
        "family_ids": family,
        "invite_id": invite["invite_id"],
        "display_name": invite["athlete_name"],
        "email": email,
        "code": invite["code"],
        "link": invites_mod.invite_link(invite["code"]),
        "subject": subject,
        "text": text,
        "html": html,
        "emailed": sent,
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
    }


def _nudge_one(principal: Principal, store: Store, athlete_id: int, intro: str = "",
               queued: list[int] | None = None, email: str = "") -> dict[str, Any]:
    """Make a fresh parent invite for one athlete and send it if the program is sending.

    The one place this happens, for the single button and for "many at once", so the two cannot drift apart.
    Raises HTTPException with the reason when this family cannot be invited.
    """
    owner = store.conn.execute(
        "SELECT org_id FROM users WHERE id = ? AND role = 'athlete' AND active = 1",
        (athlete_id,),
    ).fetchone()
    if owner is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="athlete belongs to another program")
    if not _staff_sees(store, principal, athlete_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that athlete's team")
    if store.conn.execute(
        "SELECT 1 FROM guardians WHERE athlete_id = ?", (athlete_id,)
    ).fetchone():
        raise HTTPException(
            status_code=409,
            detail="a parent is already signed up for this athlete; the next step is theirs",
        )
    wanted = (email or "").strip().lower()
    if wanted:
        contact = store.conn.execute(
            "SELECT email FROM guardian_contacts WHERE athlete_id = ? AND lower(email) = ?", (athlete_id, wanted)).fetchone()
        if contact is None:
            raise HTTPException(status_code=404, detail="that address is not on file for this athlete")
    else:
        contact = store.conn.execute(
            "SELECT email FROM guardian_contacts WHERE athlete_id = ? AND email <> '' "
            "ORDER BY id LIMIT 1",
            (athlete_id,),
        ).fetchone()
    if contact is None:
        raise HTTPException(status_code=409, detail="no parent email on file for this athlete")
    # One live invite per family: retire this athlete's and any brother's or sister's under the same address.
    family = [int(r["id"]) for r in guardians_mod.family_athletes(store.conn, principal.org_id, contact["email"])]
    with transaction(store.conn) as c:
        for aid in {athlete_id, *family}:
            c.execute(
                "UPDATE guardian_invites SET revoked_at = ? WHERE athlete_id = ? "
                "AND redeemed_at IS NULL AND revoked_at IS NULL "
                "AND ((athlete_id = ? AND COALESCE(email,'') = '') OR lower(COALESCE(email,'')) = lower(?))",
                (guardians_mod._iso(guardians_mod._now()), aid, athlete_id, contact["email"]),
            )
    return _invite_parent(principal, store, athlete_id, contact["email"], intro, queued, family)


@app.post("/api/coach/families/nudge", status_code=201)
def nudge_family(
    body: NudgeRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Send (or re-send) the parent invite to the address the roster gave.

    The one thing a director can do from the dashboard for a family that
    has not moved: a fresh invite, emailed to the parent on file. Any open
    invite for the athlete is revoked first so exactly one code is live.
    Refused once a parent is linked -- from there the next move is the
    parent's, and the dashboard says so instead of sending mail.
    """
    queued: list[int] = []
    made = _nudge_one(principal, store, body.athlete_id, invites_mod.clean_intro(body.intro), queued, email=body.email)
    _send_now(store, queued, background)
    return made


class AddParentRequest(BaseModel):
    athlete_id: int
    email: str = Field(min_length=3, max_length=200)
    name: str = Field(default="", max_length=120)
    intro: str = Field(default="", max_length=invites_mod.MAX_INTRO)


@app.post("/api/coach/families/parent", status_code=201)
def add_family_parent(
    body: AddParentRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Put another parent's address on file for an athlete and invite them.

    For the family where the parent the roster named has not signed up: the director or coach adds the other
    parent, who gets an invite of their own. The first parent's invite stays good, so whichever of them gets to it
    first signs the athlete up. The address is kept as a roster address (the program supplied it), so it also works
    with the team link, and it is added for a brother or sister the roster lists under the same parent, so one
    invite covers the family. While email is on hold nothing is sent and the message is handed back to send by hand.
    """
    conn = store.conn
    owner = conn.execute(
        "SELECT org_id FROM users WHERE id = ? AND role = 'athlete' AND active = 1", (body.athlete_id,)).fetchone()
    if owner is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="athlete belongs to another program")
    if not _staff_sees(store, principal, body.athlete_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that athlete's team")
    email = body.email.strip().lower()
    if not mailer.looks_like_email(email):
        raise HTTPException(status_code=400, detail="That does not look like an email address.")

    def on_file(athlete_id: int) -> list[str]:
        return [r["email"].lower() for r in conn.execute(
            "SELECT email FROM guardian_contacts WHERE athlete_id = ? AND email <> '' ORDER BY id", (athlete_id,))]

    have = on_file(body.athlete_id)
    if email in have:
        raise HTTPException(status_code=409, detail="That address is already on file for this athlete. Use Resend to invite it again.")
    if len(have) >= contacts_mod.MAX_EMAILS_PER_ATHLETE:
        raise HTTPException(
            status_code=409,
            detail=f"This athlete already has {contacts_mod.MAX_EMAILS_PER_ATHLETE} parent addresses on file, which is the most we keep.")
    if mailer.is_suppressed(conn, email):
        raise HTTPException(status_code=400, detail=f"{email} has unsubscribed or bounced, so 0FFDAYS cannot email it.")

    # A brother or sister the roster lists under one of this athlete's parents gets the new parent too.
    family = {body.athlete_id}
    for known in have:
        family |= {int(r["id"]) for r in guardians_mod.family_athletes(conn, principal.org_id, known)}
    for athlete_id in sorted(family):
        theirs = on_file(athlete_id)
        if athlete_id != body.athlete_id and (
                email in theirs or len(theirs) >= contacts_mod.MAX_EMAILS_PER_ATHLETE
                or not _staff_sees(store, principal, athlete_id)):
            continue
        contacts_mod.upsert(conn, org_id=principal.org_id, athlete_id=athlete_id, name=body.name.strip(),
                            email=email, source="roster")
    covered = [int(r["id"]) for r in guardians_mod.family_athletes(conn, principal.org_id, email)]
    queued: list[int] = []
    made = _invite_parent(principal, store, body.athlete_id, email, invites_mod.clean_intro(body.intro), queued, covered)
    _send_now(store, queued, background)
    return made


#: Most families one tap will take. A program of a few hundred is several taps, and a runaway list is refused.
NUDGE_MANY_MAX = 200


class NudgeManyRequest(BaseModel):
    athlete_ids: list[int] = Field(min_length=1, max_length=NUDGE_MANY_MAX)
    intro: str = Field(default="", max_length=invites_mod.MAX_INTRO)


@app.post("/api/coach/families/nudge-many", status_code=201)
def nudge_many_families(
    body: NudgeManyRequest,
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Send (or re-send) the parent invite to many families in one go.

    Exactly the single "Resend invite to parent" for each athlete, judged on its own: a family that cannot be
    invited (a parent already signed up, no address, another program's athlete, a team this coach does not have) is
    skipped with the reason and never stops or touches the others. Each athlete is handled once however many times
    their id appears. The program's email hold applies per family exactly as it does for one: while held, each result
    is `ready` (an invite made for the director to send himself) and nobody is emailed.
    """
    results: list[dict[str, Any]] = []
    seen: set[int] = set()
    asked = set(body.athlete_ids)
    queued: list[int] = []
    intro = invites_mod.clean_intro(body.intro)
    for athlete_id in body.athlete_ids:
        if athlete_id in seen:
            continue
        seen.add(athlete_id)
        try:
            made = _nudge_one(principal, store, athlete_id, intro, queued)
        except HTTPException as err:
            results.append({"athlete_id": athlete_id, "status": "skipped", "reason": str(err.detail)})
            continue
        results.append({**made, "status": "sent" if made["emailed"] else "ready"})
        # one email covers this parent's other children: do not send the same family a second one, and say so
        for fid in made.get("family_ids") or []:
            if fid != athlete_id and fid in asked and fid not in seen:
                seen.add(fid)
                results.append({"athlete_id": fid, "status": "skipped",
                                "reason": f"the same parent as {made['display_name']}: one invite covers both"})
    _send_now(store, queued, background)
    sent = sum(1 for r in results if r["status"] == "sent")
    ready = sum(1 for r in results if r["status"] == "ready")
    return {
        "results": results,
        "from_name": invites_mod.sender_display(
            store._invite_sender(principal.org_id, principal.id)["coach_name"],
            store._invite_sender(principal.org_id, principal.id)["org_name"]),
        "reply_to": invites_mod.staff_reply_to(store.conn, principal.id),
        "emailed": sent,
        "counts": {"invited": sent + ready, "emailed": sent, "ready": ready,
                   "skipped": len(results) - sent - ready},
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
    }


class MessagePreviewRequest(BaseModel):
    intro: str = Field(default="", max_length=invites_mod.MAX_INTRO)
    athlete_id: int | None = None


def _message_sample(principal: Principal, store: Store, body: MessagePreviewRequest, code: str) -> dict[str, Any]:
    """The invite exactly as a parent would get it (with a placeholder link), and who it is from."""
    sender = store._invite_sender(principal.org_id, principal.id)
    name = ""                  # compose words an unnamed child as "your athlete"
    also: list[str] = []
    if body.athlete_id is not None:
        row = store.conn.execute(
            "SELECT display_name FROM users WHERE id = ? AND org_id = ? AND role = 'athlete'",
            (body.athlete_id, principal.org_id)).fetchone()
        if row is not None and _staff_sees(store, principal, body.athlete_id):
            name = row["display_name"]
    reply_to = invites_mod.staff_reply_to(store.conn, principal.id)
    sending = mailer.can_send(store.conn, principal.org_id)
    from . import parent_guide
    subject, html, text = invites_mod.compose(
        athlete_name=name, code=code, also=also, intro=invites_mod.clean_intro(body.intro),
        reply_to=reply_to, guide=sending and parent_guide.available(), **sender)
    return {
        "subject": subject, "text": text, "html": html,
        "from_name": invites_mod.sender_display(sender["coach_name"], sender["org_name"]),
        "reply_to": reply_to,
        "sending": sending,
        "provider_configured": mailer.provider_ready(),
    }


@app.post("/api/coach/families/invite-preview")
def message_preview(
    body: MessagePreviewRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What a parent will receive, and from whom. Sends nothing."""
    return _message_sample(principal, store, body, "ABCD-EFGH-JKLM")


@app.post("/api/coach/families/invite-test")
def message_test(
    body: MessagePreviewRequest,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Send the message to the sender's OWN address, so they see exactly what parents will see.

    Allowed while the program's email hold is on, because it reaches nobody but the sender. The link in it is a
    placeholder that opens nothing.
    """
    if not mailer.provider_ready():
        raise HTTPException(status_code=409, detail="This server has no mail provider yet, so nothing can be sent.")
    mine = invites_mod.staff_reply_to(store.conn, principal.id)
    if not mine:
        raise HTTPException(
            status_code=409,
            detail="Confirm your email first (the box above): the test goes to your confirmed address.")
    made = _message_sample(principal, store, body, "TEST-ONLY-0000")
    subject = "TEST: " + made["subject"]
    text = "This is a test, sent only to you. The link below is a placeholder.\n\n" + made["text"]
    html = '<p style="color:#b45309"><b>This is a test, sent only to you.</b> The link below is a placeholder.</p>' + made["html"]
    queued = mailer.enqueue(
        store.conn, to_email=mine, subject=subject, html=html, text=text, kind=mailer.Kind.TRANSACTIONAL,
        dedupe_key=f"message_test:{principal.id}:{secrets.token_hex(6)}", user_id=principal.id,
        from_name=made["from_name"], reply_to=mine)
    if queued is None:
        raise HTTPException(status_code=409, detail="That address cannot receive mail (it is on the stop list).")
    mailer.flush(store.conn, only_ids=[queued], limit=1)
    status = store.conn.execute("SELECT status FROM email_outbox WHERE id = ?", (queued,)).fetchone()["status"]
    return {"sent_to": mine, "status": status, "from_name": made["from_name"]}


@app.get("/api/org/parents")
def org_parents(
    format: str = Query(default="json", pattern="^(json|csv)$"),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
):
    """Every parent the program knows about, with their contact-use decision.

    Directors only: a coach runs a team, a director runs a program, and the
    parent list is the program's. The `marketing` column is each parent's
    own answer to whether sponsors may contact them; anything that goes to
    a sponsor is filtered on it first, and the payload says so.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="director access required")
    rows = contacts_mod.for_org(store.conn, principal.org_id)
    if format == "csv":
        from fastapi.responses import Response
        return Response(
            contacts_mod.to_csv(rows), media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="parents.csv"'},
        )
    return {
        "parents": rows,
        "summary": contacts_mod.summary(rows),
        "note": (
            "Use these to run the program and reach families about their "
            "athlete. For sponsor or partner messages, only rows where "
            "marketing is yes: the parent switched that on themselves, and "
            "a text to a parent who did not is a statutory-damages problem, "
            "not a tone problem."
        ),
    }


@app.get("/api/coach/guardian-invites")
def list_guardian_invites(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    rows = store.conn.execute(
        "SELECT i.id, i.athlete_id, u.display_name, i.email, i.created_at, "
        "       i.expires_at, i.redeemed_at, i.revoked_at "
        "FROM guardian_invites i JOIN users u ON u.id = i.athlete_id "
        "WHERE u.org_id = ? ORDER BY i.created_at DESC LIMIT 100",
        (principal.org_id,),
    ).fetchall()
    delivery = invites_mod.delivery_status(store.conn, [int(r["id"]) for r in rows])
    return {
        "invites": [{**dict(r), "email_status": delivery.get(int(r["id"]), "none")} for r in rows],
        "smtp_configured": mailer.can_send(store.conn, principal.org_id),
    }


@app.delete("/api/coach/guardian-invites/{invite_id}")
def revoke_guardian_invite(
    invite_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    owner = store.conn.execute(
        "SELECT u.org_id FROM guardian_invites i JOIN users u ON u.id = i.athlete_id "
        "WHERE i.id = ?",
        (invite_id,),
    ).fetchone()
    if owner is None:
        raise HTTPException(status_code=404, detail="unknown invite")
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="invite belongs to another program")
    guardians_mod.revoke_invite(store.conn, invite_id)
    return {"invite_id": invite_id, "revoked": True}


class RedeemRequest(BaseModel):
    """A parent setting up their account from the program's invite.

    Email and mobile are both required: the program needs to reach this
    parent (a nudge, the monthly report, a message copied from their kid),
    and a parent who is the only adult on a child's account cannot be one
    the club has no way to contact.
    """
    code: str = Field(min_length=4, max_length=40)
    display_name: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=200)
    phone: str = Field(max_length=40)
    relationship: str = Field(default="parent", max_length=40)

    @field_validator("email")
    @classmethod
    def _email_shape(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or "." not in v.split("@")[-1] or " " in v:
            raise ValueError("that does not look like an email address")
        return v

    @field_validator("phone")
    @classmethod
    def _phone_shape(cls, v: str) -> str:
        digits = "".join(ch for ch in v if ch.isdigit())
        if len(digits) < 7:
            raise ValueError("a mobile number, please; at least seven digits")
        return v.strip()


@app.post("/api/guardians/redeem", status_code=201)
def redeem_guardian_invite(
    body: RedeemRequest, request: Request, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """Create a guardian account from an invite code. Unauthenticated by design."""
    attempt = throttle.Attempt.for_code(_client_host(request), body.code)
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        result = guardians_mod.redeem_invite(
            store.conn, body.code, body.display_name, body.email, body.relationship,
            phone=body.phone,
        )
    except GuardianError:
        throttle.record_failure(store.conn, attempt)
        raise
    throttle.record_success(store.conn, attempt)
    # A sign-up that came through the program's shared link: the director and the roster's address are told.
    team_link_mod.joined(store.conn, int(result["guardian_id"]))
    return result


class TeamLinkStart(BaseModel):
    contact: str = Field(min_length=3, max_length=200)


@app.get("/api/join/{code}")
def team_link_program(code: str, store: Store = Depends(get_store)) -> dict[str, Any]:
    """Which program a shared team link belongs to, so the page can say so. Nothing else."""
    org = team_link_mod.program(store.conn, code)
    if org is None:
        raise HTTPException(status_code=404, detail=team_link_mod.GONE)
    return {"program": org["name"]}


@app.post("/api/join/{code}")
def team_link_start(
    code: str, body: TeamLinkStart, request: Request, store: Store = Depends(get_store)
) -> dict[str, Any]:
    """A parent who came from the team's shared link says which roster parent they are.

    The email or mobile number has to be one the PROGRAM put on the roster. A match with no account yet is handed
    that family's invite (good for an hour) to finish the ordinary sign-up with. Wrong answers are counted per
    network, so the link cannot be used to work through a list of addresses.
    """
    attempt = throttle.Attempt.for_link(_client_host(request), "teamlink")
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        return team_link_mod.start(store.conn, code, body.contact)
    except team_link_mod.TeamLinkError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except team_link_mod.NoMatch as exc:
        throttle.record_failure(store.conn, attempt)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/coach/team-link")
def team_link_status(principal: Principal = Depends(_staff), store: Store = Depends(get_store)) -> dict[str, Any]:
    """The program's shared link, for a coach or director to copy. Who signed up through it is the director's."""
    out = team_link_mod.status(store.conn, principal.org_id)
    out["can_change"] = principal.role == "director"
    if principal.role != "director":
        out["signups"] = []
    return out


@app.post("/api/coach/team-link/{action}")
def team_link_change(
    action: str, principal: Principal = Depends(_staff), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """`new` makes the link (or replaces it: the old one stops working), `off` turns it off. Director only."""
    if principal.role != "director":
        raise HTTPException(status_code=403, detail="only a director can change the team link")
    if action == "new":
        out = team_link_mod.make(store.conn, principal.org_id)
    elif action == "off":
        out = team_link_mod.turn_off(store.conn, principal.org_id)
    else:
        raise HTTPException(status_code=404, detail="not found")
    out["can_change"] = True
    return out


@app.post("/api/coach/team-link/signups/{guardian_id}/remove")
def team_link_remove(
    guardian_id: int, principal: Principal = Depends(_staff), store: Store = Depends(get_store)
) -> dict[str, Any]:
    """A director removes a parent account that was made through the link by the wrong person.

    Only accounts that came through the link, only in this program. The children and their training stay; a child
    left with no parent is paused until a parent signs up, as with any parent who deletes their account.
    """
    if principal.role != "director":
        raise HTTPException(status_code=403, detail="only a director can remove an account")
    try:
        return team_link_mod.remove(store.conn, principal.org_id, guardian_id)
    except team_link_mod.TeamLinkError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class LinkAthleteBody(BaseModel):
    other_id: int


@app.get("/api/guardians/links/{athlete_id}")
def guardian_links(
    athlete_id: int,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where this athlete's work already counts, and other programs they could be linked to.

    A candidate appears only when the same parent (by an address the programs supplied) is a parent
    there too. Nothing links until the parent chooses.
    """
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return {
        "linked": [p for p in linked_mod.programs(store.conn, athlete_id) if p["athlete_id"] != athlete_id],
        "candidates": linked_mod.candidates(store.conn, principal.id, athlete_id),
    }


@app.post("/api/guardians/links/{athlete_id}", status_code=201)
def guardian_link(
    athlete_id: int,
    body: LinkAthleteBody,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Count this athlete's work in another program too. From now on; earlier work is not copied."""
    try:
        linked_mod.link(store.conn, principal.id, athlete_id, body.other_id)
    except linked_mod.LinkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return guardian_links(athlete_id, principal, store)


@app.delete("/api/guardians/links/{athlete_id}")
def guardian_unlink(
    athlete_id: int,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Stop counting this athlete's work in the other programs. Work already counted stays."""
    linked_mod.unlink(store.conn, principal.id, athlete_id)
    return guardian_links(athlete_id, principal, store)


@app.post("/api/guardians/athlete-link/{athlete_id}", status_code=201)
def guardian_athlete_link(
    athlete_id: int,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The child's standing sign-in link, for the parent to forward.

    The step a printed slip used to do. Not single-use and does not expire:
    the parent says yes once and the child is in for the season. Refused
    until that yes; each call issues a new code and retires the old link,
    which is how a parent revokes one that went astray.
    """
    return guardians_mod.athlete_signin_link(store.conn, principal.id, athlete_id)


class LinkRequest(BaseModel):
    code: str = Field(min_length=4, max_length=40)
    relationship: str = Field(default="parent", max_length=40)


@app.post("/api/guardians/link")
def link_another_athlete(
    body: LinkRequest,
    request: Request,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Attach a second child to an existing guardian account.

    Authenticated, but the code is still a guess at another family's invite,
    so it is throttled like the unauthenticated paths.
    """
    attempt = throttle.Attempt.for_code(_client_host(request), body.code)
    try:
        throttle.check(store.conn, attempt)
    except throttle.Throttled as exc:
        raise _throttled(exc) from None
    try:
        athlete_id = guardians_mod.link_existing(
            store.conn, body.code, principal.id, body.relationship
        )
    except GuardianError:
        throttle.record_failure(store.conn, attempt)
        raise
    throttle.record_success(store.conn, attempt)
    return {"athlete_id": athlete_id, "linked": True}


@app.get("/api/guardians/me")
def guardian_home(
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {
        "display_name": principal.display_name,
        "side": _side_words(store, principal.org_id),
        **store.guardian_summary(principal.id),
    }


class ConsentRequest(BaseModel):
    athlete_id: int
    scope: str = Field(max_length=60)
    granted: bool


@app.post("/api/guardians/consent")
def set_consent(
    body: ConsentRequest,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    guardians_mod.require_guardianship(store.conn, principal.id, body.athlete_id)
    result = guardians_mod.set_consent(
        store.conn, body.athlete_id, principal.id, body.scope, body.granted
    )
    purged = 0
    if body.scope == guardians_mod.Scope.DATA_RETENTION and not body.granted:
        # Applied now, not at the next scheduled prune.
        purged = store.purge_rep_detail(body.athlete_id)
    return {**result, "rep_rows_removed": purged}


@app.get("/api/guardians/export/{athlete_id}")
def export_athlete_data(
    athlete_id: int,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Everything held about one athlete."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return guardians_mod.export_athlete(store.conn, athlete_id)


class EraseRequest(BaseModel):
    athlete_id: int
    scope: Literal["training_data", "all"] = "training_data"
    # Typed to guard against a misrouted click deleting a child's history.
    confirm: str = Field(max_length=40)


@app.post("/api/guardians/erase")
def erase_athlete_data(
    body: EraseRequest,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    guardians_mod.require_guardianship(store.conn, principal.id, body.athlete_id)
    if body.confirm.strip().upper() != "DELETE":
        raise HTTPException(
            status_code=400, detail="type DELETE to confirm this cannot be undone"
        )
    return guardians_mod.erase_athlete(
        store.conn, body.athlete_id, body.scope, requested_by="guardian"
    )


class EraseAccountRequest(BaseModel):
    confirm: str
    also_children: bool = False


@app.post("/api/guardians/erase-account")
def erase_guardian_account(
    body: EraseAccountRequest,
    principal: Principal = Depends(_guardian),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A parent deletes their own account (required by both app stores).

    Whether their children's data goes too is their choice; see
    `guardians.erase_guardian`.
    """
    if body.confirm.strip().upper() != "DELETE":
        raise HTTPException(
            status_code=400, detail="type DELETE to confirm this cannot be undone"
        )
    try:
        return guardians_mod.erase_guardian(
            store.conn, principal.id, also_children=body.also_children
        )
    except guardians_mod.GuardianError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/benchmarks")
def my_benchmarks(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """How much training suits this athlete's age, and how they compare inside it."""
    return benchmarks_mod.report(store.conn, principal.id)


@app.get("/api/coach/budgets")
def team_budgets(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who is short of their age-appropriate budget, and who is past it.

    Both directions, deliberately. A dashboard that only surfaces the quiet
    ones teaches a squad that more is always better, which is the belief this
    whole feature exists to interrupt.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")

    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    sport = _org_sport(store, principal.org_id)
    return {
        **benchmarks_mod.program_summary(
            store.conn, [a["athlete_id"] for a in athletes], sport=sport,
            phase=season_mod.get(_org_phase(store, principal.org_id)),
        ),
        "bands": [b.to_dict() for b in benchmarks_mod.AGE_BANDS],
        "sport": sport,
    }


def _org_phase(store: Store, org_id: int) -> str:
    row = store.conn.execute(
        "SELECT season_phase FROM organizations WHERE id = ?", (org_id,)
    ).fetchone()
    return row["season_phase"] if row else ""


def _org_sport(store: Store, org_id: int) -> str:
    row = store.conn.execute(
        "SELECT sport FROM organizations WHERE id = ?", (org_id,)
    ).fetchone()
    return (row["sport"] if row else None) or "lacrosse"


def _sport_label(store: Store, org_id: int) -> str:
    """The program's sport as a coach would say it: "Lacrosse", not "lacrosse"."""
    sport = sports_mod.BY_KEY.get(_org_sport(store, org_id))
    return sport.label if sport else "Game"


def _side_words(store: Store, org_id: int) -> dict[str, str]:
    """What this program calls its weaker side, for the pages to render.

    Sent rather than hardcoded per page: a soccer club reading "Off-hand" on
    its own leaderboard is the tell that this is somebody else's product.
    """
    words = sports_mod.side_words(_org_sport(store, org_id))
    return {"noun": words.noun, "label": words.label,
            "weaker": words.weaker, "strong": words.strong,
            "both": words.both, "weaker_es": words.weaker_es}


class SeasonPhaseSetting(BaseModel):
    phase: str | None = Field(default=None, min_length=1, max_length=40)
    #: ISO date (YYYY-MM-DD) athlete access ends, or "" for no cutoff.
    ends_on: str | None = Field(default=None, max_length=10)
    #: ISO date the season (and billing) starts. Chosen by the director,
    #: like the end date; never inferred from a roster upload.
    starts_on: str | None = Field(default=None, max_length=10)
    #: Shots a day that count on the shooting drill, for the whole program.
    #: 0 leaves it to each age's own ceiling. Any number is still capped at
    #: that ceiling per child -- the director picks the target, the app keeps
    #: the arm -- so the field is bounded by the drill's hard cap, not the sky.
    daily_shots: int | None = Field(default=None, ge=0, le=1_000)


def _shots_setting(store: Store, org_id: int) -> dict[str, Any]:
    """The program's shots-a-day and the automatic ceiling it sits under."""
    from .drills import DRILLS_BY_KEY
    from .scoring import daily_cap_for

    drill = DRILLS_BY_KEY["lax_shooting"]
    chosen = store.daily_shots(org_id)
    bands = ((10, "10 and under"), (12, "11-12"), (14, "13-14"), (16, "15-16"), (200, "17+"))
    return {
        "chosen": chosen,
        "max": drill.scoring.daily_rep_cap,
        "ceiling_by_age": [
            {"band": label, "ceiling": daily_cap_for(drill, age),
             "counts": daily_cap_for(drill, age, chosen=chosen or None)}
            for age, label in bands
        ],
    }


class MailHoldSetting(BaseModel):
    held: bool


@app.get("/api/org/enrollment")
def get_enrollment(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Every team in the program with its player count, and whether the director has said that is all of them."""
    from . import enrollment
    return enrollment.status(store.conn, principal.org_id)


@app.post("/api/org/enrollment/confirm")
def confirm_enrollment(
    background: BackgroundTasks,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The director confirms these are all the teams the program is enrolling (offdays/enrollment.py)."""
    from . import enrollment
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can confirm the program's teams")
    try:
        st = enrollment.confirm(store.conn, principal.org_id)
    except enrollment.EnrollmentError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # Tell the operator now, so the season invoice can go out today. Never lets mail break the director's page.
    # Make, keep and email the season invoice with the wire instructions (offdays/wire_invoice.py), then tell the
    # operator what happened. Never lets either break the director's page: the confirmation stands regardless.
    from . import wire_invoice
    queued: list[int] = []
    try:
        line = enrollment.line_for(store.conn, principal.org_id)
        ops = enrollment.recipients(store.conn)
        invoice = None
        if line is not None and line["what"] == "season":
            invoice = wire_invoice.issue_season(store.conn, principal.org_id,
                                                reply_to=ops[0]["email"] if ops else "")
            queued += invoice.get("queued", [])
        queued += enrollment.confirmed_now(store.conn, principal.org_id, line=line, invoice=invoice)
    except Exception:  # noqa: BLE001
        store.conn.rollback()
        logger.exception("invoice or operator alert for program %s failed", principal.org_id)
    _send_now(store, queued, background)
    return st


@app.delete("/api/org/enrollment/confirm")
def reopen_enrollment(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """More teams to add after all."""
    from . import enrollment
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can change this")
    return enrollment.reopen(store.conn, principal.org_id)


@app.get("/api/org/mail-hold")
def get_mail_hold(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Is this program's email to families on hold, and could it send if not."""
    return {
        "held": mailer.mail_held(store.conn, principal.org_id),
        "provider_configured": CONFIG.smtp_configured,
        "sending": mailer.can_send(store.conn, principal.org_id),
    }


@app.put("/api/org/mail-hold")
def set_mail_hold(
    body: MailHoldSetting,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Hold or release all email to families. Directors only.

    On by default, so connecting the server to a mail provider never starts
    emailing parents by itself. Releasing it is a decision with a name on it.
    Holding it again stops new mail at once; mail already handed to the
    provider cannot be recalled.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can hold or release email")
    with transaction(store.conn) as c:
        c.execute(
            "UPDATE organizations SET mail_hold = ? WHERE id = ?",
            (1 if body.held else 0, principal.org_id),
        )
    return get_mail_hold(principal, store)


@app.get("/api/org/season")
def get_season_phase(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {
        "phase": season_mod.get(_org_phase(store, principal.org_id)).to_dict(),
        "phases": [p.to_dict() for p in season_mod.PHASES],
        "ends_on": store.season_ends_on(principal.org_id),
        "starts_on": store.season_starts_on(principal.org_id),
        "days": store.season_day_count(principal.org_id),
        "over": store.season_over(principal.org_id),
        "shots": _shots_setting(store, principal.org_id),
    }


@app.put("/api/org/season")
def set_season_phase(
    body: SeasonPhaseSetting,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where this program is in its year.

    Directors only, and chosen rather than inferred. Sports do not share a
    season, a club may run two, and getting it wrong silently changes what
    every child in the program is told to do -- which is exactly the kind of
    change that should have a person's name on it.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can change the season phase",
        )
    if body.phase is not None and body.phase not in season_mod.BY_KEY:
        raise HTTPException(status_code=400, detail=f"unknown phase: {body.phase}")
    if body.daily_shots is not None:
        from .drills import DRILLS_BY_KEY
        hard = DRILLS_BY_KEY["lax_shooting"].scoring.daily_rep_cap
        if body.daily_shots > hard:
            raise HTTPException(
                status_code=400,
                detail=f"shots a day can be at most {hard}; 0 leaves it to each age's ceiling",
            )
    from datetime import date as _date
    for label, value in (("end", body.ends_on), ("start", body.starts_on)):
        if value:
            try:
                _date.fromisoformat(value)
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=f"season {label} must be a date like 2027-06-30",
                ) from None
    starts = (body.starts_on.strip() if body.starts_on is not None
              else store.season_starts_on(principal.org_id))
    ends = (body.ends_on.strip() if body.ends_on is not None
            else store.season_ends_on(principal.org_id))
    if starts and ends and _date.fromisoformat(ends) < _date.fromisoformat(starts):
        raise HTTPException(
            status_code=400, detail="the season cannot end before it starts")
    with transaction(store.conn) as conn:
        if body.phase is not None:
            conn.execute(
                "UPDATE organizations SET season_phase = ? WHERE id = ?",
                (body.phase, principal.org_id),
            )
        if body.ends_on is not None:
            # Blank clears it: no cutoff. The date itself is the last day the
            # athletes can sign in; the morning after, they cannot.
            conn.execute(
                "UPDATE organizations SET season_ends_on = ? WHERE id = ?",
                (body.ends_on.strip(), principal.org_id),
            )
        if body.starts_on is not None:
            conn.execute(
                "UPDATE organizations SET season_starts_on = ? WHERE id = ?",
                (body.starts_on.strip(), principal.org_id),
            )
        if body.daily_shots is not None:
            conn.execute(
                "UPDATE organizations SET daily_shots = ? WHERE id = ?",
                (body.daily_shots, principal.org_id),
            )
    return {
        "phase": season_mod.get(_org_phase(store, principal.org_id)).to_dict(),
        "ends_on": store.season_ends_on(principal.org_id),
        "starts_on": store.season_starts_on(principal.org_id),
        "days": store.season_day_count(principal.org_id),
        "over": store.season_over(principal.org_id),
        "shots": _shots_setting(store, principal.org_id),
    }


class SpecialisationSetting(BaseModel):
    #: 0 means position guidance from the youngest band; 99 keeps every
    #: athlete on the general mix permanently. Anything between is an age.
    position_emphasis_min_age: int = Field(ge=0, le=99)


@app.put("/api/org/specialisation")
def set_specialisation_age(
    body: SpecialisationSetting,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """When position-specific training guidance switches on for this program.

    Directors only. It is a judgement about how children in this program should
    be developed, which is squarely a director's call and not an assistant
    coach's -- and not ours either, which is why it is a setting rather than a
    constant. The default of 15 is the conservative end of it.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can change when position training starts",
        )
    with transaction(store.conn) as conn:
        conn.execute(
            "UPDATE organizations SET position_emphasis_min_age = ? WHERE id = ?",
            (body.position_emphasis_min_age, principal.org_id),
        )
    return {
        "position_emphasis_min_age": body.position_emphasis_min_age,
        "applies_from": _specialisation_label(body.position_emphasis_min_age),
    }


def _specialisation_label(age: int) -> str:
    if age >= 99:
        return "Never, every athlete stays on the all-round plan"
    if age <= 0:
        return "All ages"
    return f"Age {age} and up"


class SportEntry(BaseModel):
    sport: str
    seasons: list[str] = Field(default_factory=list)
    is_primary: bool = False


class AthleteSports(BaseModel):
    sports: list[SportEntry] = Field(default_factory=list, max_length=12)


class CheckIn(BaseModel):
    soreness: Literal["fine", "niggle", "sore", "hurts"]


class DiscomfortReport(BaseModel):
    area: str
    severity: Literal["fine", "niggle", "sore", "hurts"]
    side: Literal["left", "right", "both", ""] = ""
    flags: list[str] = Field(default_factory=list, max_length=8)
    note: str = Field(default="", max_length=500)


class ClipQuestion(BaseModel):
    prompt: str = Field(min_length=1, max_length=300)
    options: list[str] = Field(min_length=2, max_length=4)
    answer: int = Field(ge=0, le=3)
    because: str = Field(default="", max_length=400)


class NewClip(BaseModel):
    video: str = Field(min_length=5, max_length=500)
    title: str = Field(min_length=1, max_length=160)
    focus: str = Field(default="", max_length=400)
    provider: Literal["youtube", "link", "instagram", "facebook"] = "youtube"
    start_s: int = Field(default=0, ge=0, le=86_400)
    end_s: int | None = Field(default=None, ge=1, le=86_400)
    positions: list[str] = Field(default_factory=list, max_length=8)
    min_age: int = Field(default=0, ge=0, le=99)
    max_age: int = Field(default=200, ge=0, le=200)
    question: ClipQuestion | None = None
    #: Who it is for (offdays/clip_for.py). Neither: everyone in the program.
    for_team_id: int | None = Field(default=None, ge=1)
    for_athlete_id: int | None = Field(default=None, ge=1)


def _clip_audience(store: Store, principal: Principal, team_id: int | None, athlete_id: int | None) -> None:
    """A coach may aim a clip only at a team they coach or a player on one."""
    if team_id is not None and athlete_id is not None:
        raise HTTPException(status_code=400, detail="Pick one team or one player, not both.")
    if team_id is not None:
        _own_team(store, principal, team_id)
    if athlete_id is not None and not _athlete_for_staff(store, principal, athlete_id):
        raise HTTPException(status_code=404, detail="no such player")


def _clip_added(store: Store, principal: Principal, clip: dict[str, Any]) -> dict[str, Any]:
    """Tell the athletes a new clip is for, and tell the coach who it reached and who cannot be shown it."""
    row = store.conn.execute("SELECT * FROM clips WHERE id = ?", (clip["id"],)).fetchone()
    reach = clip_for.announce(store.conn, row, store._row_to_clip(row), principal.display_name)
    # A clip sent to one team is passed to the other coaches, who can send it to theirs (offdays/clip_share.py).
    # Never allowed to undo the clip: it is saved and its players are told whatever happens here.
    try:
        reach["coaches_told"] = clip_share.tell_coaches(
            store.conn, row, store._row_to_clip(row),
            lambda user_id, role: store._team_scope(user_id, principal.org_id, role))
    except Exception:  # noqa: BLE001
        logger.exception("passing clip %s to the other coaches failed", clip["id"])
        reach["coaches_told"] = 0
    return {**clip, "for": clip_for.label(store.conn, row), "for_kind": clip_for.picked(row), "reach": reach}


def _clip_item(store: Store, principal: Principal, r: Any) -> dict[str, Any]:
    item = store._row_to_clip(r).to_dict(include_answer=True)
    if r["provider"] == "upload":
        # So the coach can play back what was put up. The key is theirs alone and expires.
        item["media_url"] = staff_film_mod.media_url(int(r["id"]), principal.id)
    return item


class SendClip(BaseModel):
    team_id: int = Field(ge=1)


@app.post("/api/coach/clips/{clip_id}/send", status_code=201)
def send_clip_to_team(
    clip_id: int,
    body: SendClip,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One button: send a clip another team was sent to a team of your own (offdays/clip_share.py)."""
    _own_team(store, principal, body.team_id)
    try:
        new_id = clip_share.send(store.conn, principal.org_id, clip_id, body.team_id, principal.id)
    except clip_share.ShareError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = store.conn.execute("SELECT * FROM clips WHERE id = ?", (new_id,)).fetchone()
    return _clip_added(store, principal, _clip_item(store, principal, row))


def _may_see_clip(store: Store, principal: Principal, row: Any) -> bool:
    """A coach sees the clips for everyone, for their own teams and for their own players."""
    if row["for_athlete_id"] is not None:
        return store.staff_can_see_athlete(principal, int(row["for_athlete_id"]))
    if row["for_team_id"] is not None:
        return principal.can_see_team(int(row["for_team_id"]))
    return True


class Beat(BaseModel):
    """One heartbeat from the player.

    Note what is *not* here: elapsed time. The server takes that from its own
    record of the previous beat, because a payload that reports its own elapsed
    time can report whatever makes the numbers work.
    """

    position_s: float = Field(ge=0, le=86_400)
    muted: bool = False
    hidden: bool = False
    rate: float = Field(default=1.0, ge=0.1, le=4.0)


class ClipAnswer(BaseModel):
    choice: int = Field(ge=0, le=3)


@app.get("/api/film")
def my_film(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Today's shortlist, and what is left of the day's allowance."""
    return store.clips_for_athlete(principal.id, principal.org_id)


@app.post("/api/film/watches/{watch_id}/unavailable")
def clip_unavailable(
    watch_id: int,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The player could not load this video on this phone.

    Gives back the day's slot and stops the clip being offered to this athlete again. A built-in
    clip that enough different athletes cannot play stops being offered to the whole program.
    """
    try:
        return store.report_unplayable(principal.id, watch_id)
    except StoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/film/history")
def my_film_history(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return store.film_history(principal.id)


@app.post("/api/film/{clip_id}/start", status_code=201)
def start_watch(
    clip_id: int,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    try:
        return store.start_watch(principal.id, clip_id)
    except StoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/film/watches/{watch_id}/beat")
def record_beat(
    watch_id: int,
    body: Beat,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    try:
        return store.record_beat(
            principal.id, watch_id, body.position_s,
            muted=body.muted, hidden=body.hidden, rate=body.rate,
        )
    except StoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/film/watches/{watch_id}/answer")
def answer_clip(
    watch_id: int,
    body: ClipAnswer,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    try:
        return store.answer_clip(principal.id, watch_id, body.choice)
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/coach/film")
def team_film(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who is putting the time in.

    Reports clips *completed* rather than minutes, and does not rank by volume
    -- the same rule the training boards follow. A kid who watches two clips
    properly has done the work; one who leaves six playing in a background tab
    has not, and neither number is a score to beat.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    return store.team_film([a["athlete_id"] for a in athletes])


@app.get("/api/coach/shelf")
def default_shelf(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The built-in Lacrosse IQ shelf as this program sees it: every clip, with a preview link.

    Counts how many athletes have watched one lately and names none of them: this is about whether
    the shelf is being used, not a list of who is behind.
    """
    athletes = coach_roster(
        store.conn, principal.org_id, None, "week", scope=principal.scope_filter()
    )
    return iq_shelf_mod.summary(
        store.conn, principal.org_id, [a["athlete_id"] for a in athletes]
    )


class ShelfSwitch(BaseModel):
    on: bool


class ShelfClipHidden(BaseModel):
    hidden: bool


@app.put("/api/org/shelf")
def set_default_shelf(
    body: ShelfSwitch,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Turn the built-in shelf on or off for the whole program. Directors only.

    Off leaves only the program's own clips. Nothing is deleted either way.
    """
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can turn the default shelf on or off")
    store.set_default_shelf(principal.org_id, body.on)
    return default_shelf(principal, store)


@app.put("/api/coach/shelf/clips/{clip_id}")
def hide_shelf_clip(
    clip_id: int,
    body: ShelfClipHidden,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Hide a built-in clip from this program's players, or bring it back."""
    if not store.set_shelf_clip_hidden(principal.org_id, clip_id, body.hidden):
        raise HTTPException(status_code=404, detail="no built-in clip with that id in this program")
    return {"id": clip_id, "hidden": body.hidden}


class SuggestionAdd(BaseModel):
    """What a coach may change when adding a suggestion. All optional: tapping Add with nothing
    filled in uses the suggestion's own title, a what-to-watch-for line, and the youngest age its
    length allows. The age can be raised, never lowered below what the length allows."""
    title: str | None = Field(default=None, max_length=160)
    focus: str | None = Field(default=None, max_length=400)
    min_age: int | None = Field(default=None, ge=0, le=99)


@app.get("/api/coach/suggestions")
def video_suggestions(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Videos the weekly scan found that this program has not decided on, best first.

    Nothing here is visible to an athlete. A suggestion becomes a clip only when a coach adds it.
    """
    sport = _org_sport(store, principal.org_id)
    return {
        "enabled": video_scout_mod.enabled(),
        "sport": sport,
        "suggestions": video_scout_mod.pending_for(store.conn, principal.org_id, sport)
        if sport == "lacrosse" else [],
        "last_scan": video_scout_mod.last_scan(store.conn),
    }


@app.post("/api/coach/suggestions/{suggestion_id}/add", status_code=201)
def add_suggestion(
    suggestion_id: int,
    body: SuggestionAdd,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Add a suggested video to this program's clips. Same rules as pasting a link."""
    try:
        return video_scout_mod.add(
            store, principal.org_id, principal.id, suggestion_id,
            title=body.title, focus=body.focus, min_age=body.min_age,
        )
    except StoreError as exc:
        message = str(exc)
        code = 404 if message.startswith("no such") else 409 if ("already" in message or "no longer" in message) else 400
        raise HTTPException(status_code=code, detail=message) from exc


@app.post("/api/coach/suggestions/{suggestion_id}/dismiss")
def dismiss_suggestion(
    suggestion_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Say no to a suggestion for good, for this program only."""
    try:
        video_scout_mod.dismiss(store.conn, principal.org_id, principal.id, suggestion_id)
    except StoreError as exc:
        message = str(exc)
        raise HTTPException(status_code=404 if message.startswith("no such") else 409, detail=message) from exc
    return {"id": suggestion_id, "dismissed": True}


@app.get("/api/coach/film/coverage")
def film_coverage(
    team_id: int | None = None,
    days: int = Query(default=28, ge=1, le=180),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who has watched each clip, and who has not.

    The pre-practice question `/api/coach/film` cannot answer: it reports how
    many clips each athlete finished, never which one. Grouped by clip, names
    alphabetical inside each bucket, and question results reported per clip
    rather than per athlete -- see `Store.clip_coverage`.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    return {
        # Named for the program's sport: a lacrosse club calls this Lacrosse
        # IQ and a hockey club calls it Hockey IQ, which is what coaches in
        # both already say.
        "label": f"{_sport_label(store, principal.org_id)} IQ",
        **store.clip_coverage(
            principal.org_id, [a["athlete_id"] for a in athletes], days=days
        ),
    }


@app.get("/api/coach/film/second-looks")
def film_second_looks(
    team_id: int | None = None,
    days: int = Query(default=28, ge=1, le=180),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Which clips athletes went back to for another look.

    The most useful thing in the film module for a coach who is planning a
    practice, and the easiest to turn into something ugly. It is grouped by
    clip, it is never ranked by athlete, and the response carries the sentence
    explaining how to read it -- because a list of children's names next to a
    count is a list that gets read as a ranking no matter what it is called.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    return store.second_looks([a["athlete_id"] for a in athletes], days=days)


@app.get("/api/coach/clips")
def list_clips(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    rows = store.conn.execute(
        "SELECT * FROM clips WHERE org_id = ? AND active = 1 AND shelf = '' ORDER BY id DESC",
        (principal.org_id,),
    ).fetchall()
    clips = []
    for r in rows:
        if not _may_see_clip(store, principal, r):
            continue
        item = store._row_to_clip(r).to_dict(include_answer=True)
        item["for"] = clip_for.label(store.conn, r)
        item["for_kind"] = clip_for.picked(r)
        if r["provider"] == "upload":
            # So the coach can play back what they put up. The key is theirs alone and expires.
            item["media_url"] = staff_film_mod.media_url(int(r["id"]), principal.id)
            item["media_mb"] = round(int(r["media_bytes"] or 0) / (1024 * 1024), 1)
        clips.append(item)
    return {
        "clips": clips,
        # Clips other teams were sent that this person could send to a team of theirs, one button each.
        "shared": [{**_clip_item(store, principal, r), **clip_share.describe(store.conn, r),
                    "mine": r["created_by"] == principal.id,
                    "teams": clip_share.sendable(store.conn, r, principal.can_see_team)}
                   for r in clip_share.offers(store.conn, principal.org_id, principal.can_see_team)],
        # Who this person may aim a clip at: their teams and the players on them.
        "audiences": {
            "teams": [{"id": int(t["id"]), "name": t["name"]} for t in store.conn.execute(
                "SELECT id, name FROM teams WHERE org_id = ? ORDER BY name", (principal.org_id,))
                if principal.can_see_team(int(t["id"]))],
            "athletes": sorted(
                ({"id": int(a["athlete_id"]), "name": a["display_name"]} for a in coach_roster(
                    store.conn, principal.org_id, None, "week", scope=principal.scope_filter())),
                key=lambda a: a["name"].lower()),
        },
        "bands": [b.to_dict() for b in film_mod.BANDS],
        "own_video": {
            "used_mb": round(store.uploaded_video_bytes(principal.org_id) / (1024 * 1024), 1),
            "room_mb": staff_film_mod.ORG_QUOTA_BYTES // (1024 * 1024),
            "max_mb": staff_film_mod.MAX_BYTES // (1024 * 1024),
            "max_s": max(b.clip_max_s for b in film_mod.BANDS),
        },
        "instagram_min_age": film_mod.INSTAGRAM_MIN_AGE,
        "embed_min_age": dict(film_mod.EMBED_MIN_AGE),
    }


@app.post("/api/coach/clips", status_code=201)
def create_clip(
    body: NewClip,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    # A pasted Instagram or Facebook link is that kind of clip whichever box it was pasted into.
    video = body.video
    if film_mod.parse_instagram(video):
        provider = "instagram"
    elif film_mod.parse_facebook(video):
        provider = "facebook"
    elif film_mod.facebook_share(video):
        # A share link (facebook.com/share/r/..., fb.watch/...) does not say which video it is. Facebook is asked
        # where it points; the video itself is never fetched.
        found = film_mod.resolve_facebook(video)
        if found is None:
            raise HTTPException(
                status_code=400,
                detail="Facebook would not say which video that share link is. Open the link, then copy the address "
                       "from the top of the browser (it has /reel/ or /videos/ and a long number) and paste that.")
        provider, video = "facebook", found
    else:
        provider = body.provider
    # Watching is scored as the share of the clip seen, so a clip with no end has
    # no length and can never be finished: it would sit on the shelf scoring
    # "partial" for every athlete who watched it properly. (Instagram's player
    # reports nothing, so there is no length to give and nothing to score.)
    if body.end_s is None and provider not in film_mod.EMBEDDED:
        raise HTTPException(
            status_code=400,
            detail="Give the clip an end time (in seconds). Without one nobody can "
                   "finish it, so nobody can be counted as having watched it.",
        )
    _clip_audience(store, principal, body.for_team_id, body.for_athlete_id)
    try:
        return _clip_added(store, principal, store.create_clip(
            principal.org_id, video, body.title,
            focus=body.focus, provider=provider,
            start_s=body.start_s, end_s=body.end_s, positions=body.positions,
            min_age=body.min_age, max_age=body.max_age,
            question=body.question.model_dump() if body.question else None,
            created_by=principal.id,
            for_team_id=body.for_team_id, for_athlete_id=body.for_athlete_id,
        ))
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _question_from_form(raw: str) -> dict[str, Any] | None:
    if not (raw or "").strip():
        return None
    try:
        return ClipQuestion.model_validate_json(raw).model_dump()
    except Exception as exc:  # noqa: BLE001 -- any bad question is the same answer
        raise HTTPException(status_code=400, detail="the question could not be read") from exc


@app.post("/api/coach/clips/file", status_code=201)
async def add_own_clip(
    file: UploadFile = File(...),
    title: str = Form(min_length=1, max_length=160),
    focus: str = Form(default="", max_length=400),
    length_s: float = Form(default=0, ge=0, le=86_400),
    rights: str = Form(default=""),
    question: str = Form(default="", max_length=2000),
    for_team_id: int | None = Form(default=None, ge=1),
    for_athlete_id: int | None = Form(default=None, ge=1),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A coach puts a video they made on the film shelf (offdays/staff_film.py).

    This is staff film, kept on the server so the team can watch it with no third party involved. It is not an
    athlete's training video: that still never leaves the phone.
    """
    if rights != "yes":
        raise HTTPException(
            status_code=400,
            detail="Tick the box to confirm this is your video to share, and that the people in it are fine with "
                   "the team seeing it.")
    _clip_audience(store, principal, for_team_id, for_athlete_id)
    marker = film_mod.looks_like_highlights(title)
    if marker is not None:
        raise HTTPException(status_code=400, detail=f"\u201c{marker}\u201d in the title -- this shelf is for clips "
                            "that teach a decision, not for highlight reels. " + film_mod.WHAT_TO_CUT)
    parsed_question = _question_from_form(question)
    used = store.uploaded_video_bytes(principal.org_id)
    if used >= staff_film_mod.ORG_QUOTA_BYTES:
        raise HTTPException(status_code=413, detail="Your program's own videos have filled its space. Remove one first.")

    head = await file.read(64)
    try:
        kind = staff_film_mod.sniff(head)
    except staff_film_mod.VideoError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    folder = staff_film_mod.folder()
    folder.mkdir(parents=True, exist_ok=True)
    name = staff_film_mod.new_name(principal.org_id, kind)
    path = folder / name
    size = len(head)
    try:
        with path.open("wb") as out:
            out.write(head)
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > staff_film_mod.MAX_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"That file is over {staff_film_mod.MAX_BYTES // (1024 * 1024)} MB. Trim it to the "
                               "moment that teaches something, or export it at a lower quality.")
                if used + size > staff_film_mod.ORG_QUOTA_BYTES:
                    raise HTTPException(status_code=413, detail="That would fill your program's space for its own "
                                        "videos. Remove one first.")
                out.write(chunk)
        # The file's own length where it says one (MP4, MOV); otherwise what the coach's browser measured.
        measured = staff_film_mod.mp4_duration_s(path) if kind in ("mp4", "mov") else None
        seconds = measured if measured else float(length_s or 0)
        if seconds < 1:
            raise HTTPException(status_code=400, detail="The video's length could not be read. Try exporting it as an MP4.")
        longest = max(b.clip_max_s for b in film_mod.BANDS)
        if seconds > longest + 1:
            raise HTTPException(
                status_code=400,
                detail=f"That video is {int(round(seconds))} seconds. Clips are capped at {longest} seconds, so trim "
                       "it to the moment that teaches something.")
        return _clip_added(store, principal, store.create_clip(
            principal.org_id, name, title, focus=focus, provider="upload", start_s=0,
            end_s=max(1, min(longest, int(round(seconds)))), question=parsed_question,
            created_by=principal.id, media_bytes=size,
            for_team_id=for_team_id, for_athlete_id=for_athlete_id))
    except HTTPException:
        staff_film_mod.remove(name)
        raise
    except StoreError as exc:
        staff_film_mod.remove(name)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception:
        staff_film_mod.remove(name)
        raise


@app.get("/api/film/media/{clip_id}")
def film_media(clip_id: int, request: Request, k: str = "", store: Store = Depends(get_store)) -> Response:
    """Play a coach's uploaded clip.

    Signed in by the key in the address, not a header, because a video element cannot send one. The key names one
    person and one clip and expires; who they are and whether the clip is still on the shelf is checked again here.
    """
    user_id = staff_film_mod.read_key(clip_id, k)
    found = store.uploaded_clip_file(clip_id, user_id) if user_id is not None else None
    if found is None:
        raise HTTPException(status_code=404, detail="no video here")
    path, mime = found
    size = path.stat().st_size
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600",
               "X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"}
    span = staff_film_mod.parse_range(request.headers.get("range"), size)
    if span == (-1, -1):
        return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
    if span is None:
        return FileResponse(path, media_type=mime, headers=headers)
    first, last = span

    def part():
        left = last - first + 1
        with path.open("rb") as f:
            f.seek(first)
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                left -= len(chunk)
                yield chunk

    return StreamingResponse(part(), status_code=206, media_type=mime, headers={
        **headers, "Content-Range": f"bytes {first}-{last}/{size}", "Content-Length": str(last - first + 1)})


@app.delete("/api/coach/clips/{clip_id}")
def retire_clip(
    clip_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    # A coach removes clips for everyone, their own teams and their own players: not another team's.
    row = store.conn.execute(
        "SELECT for_team_id, for_athlete_id FROM clips WHERE id = ? AND org_id = ?", (clip_id, principal.org_id)).fetchone()
    if row is not None and not _may_see_clip(store, principal, row):
        raise HTTPException(status_code=403, detail="That clip is for a team you do not coach.")
    return {"retired": store.retire_clip(principal.org_id, clip_id)}


@app.get("/api/wellness/form")
def wellness_form() -> dict[str, Any]:
    """The vocabulary the check-in form is built from.

    Public, like the drill catalog: it is a list of body parts and four
    phrasings of "how bad is it", and holding it behind auth would buy nothing.
    """
    return {
        "severities": [
            {"key": key, "prompt": wellness_mod.Severity.PROMPTS[key]}
            for key in wellness_mod.Severity.ORDER
        ],
        "areas": [a.to_dict() for a in wellness_mod.AREAS],
        "flags": [{"key": k, "prompt": v} for k, v in wellness_mod.FLAGS.items()],
        "sides": ["left", "right", "both"],
        "promise": (
            "Telling us you are sore never costs you a streak, points, or a "
            "place on any board. Your coach sees which area and how bad. "
            "Anything you type in the notes box is seen by you and your "
            "parent or guardian only."
        ),
    }


@app.get("/api/wellness")
def my_wellness(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return store.wellness_status(principal.id).to_dict()


@app.post("/api/wellness/checkin")
def post_checkin(
    body: CheckIn,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    result = store.check_in(principal.id, body.soreness)
    return {**result, **store.wellness_status(principal.id).to_dict()}


@app.post("/api/wellness/discomfort", status_code=201)
def post_discomfort(
    body: DiscomfortReport,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Report something that hurts.

    Escalation to a guardian happens here rather than in a nightly job: a head
    knock or a joint that gives way is not a thing to tell a parent about
    tomorrow morning.
    """
    try:
        saved = store.report_discomfort(
            principal.id, body.area, body.severity,
            side=body.side, flags=body.flags, note=body.note,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    status = store.wellness_status(principal.id)
    for report, assessment in zip(status.reports, status.assessments):
        if report.id == saved["id"]:
            notify.notify_discomfort(store.conn, principal.id, report, assessment)
            store.conn.commit()
            break
    return status.to_dict()


@app.post("/api/wellness/discomfort/{report_id}/resolved")
def resolve_discomfort(
    report_id: int,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    store.resolve_discomfort(principal.id, report_id)
    return store.wellness_status(principal.id).to_dict()


class Clearance(BaseModel):
    #: Required when the plan needs a clinician. Free text, and stored as an
    #: attestation by the person who typed it -- the app cannot verify it.
    clinician_name: str = Field(default="", max_length=120)


@app.get("/api/wellness/plans")
def my_return_plans(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"plans": [p.to_dict() for p in store.active_return_plans(principal.id)]}


@app.post("/api/wellness/plans/{plan_id}/advance")
def advance_plan(
    plan_id: int,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Move up a stage.

    The athlete's own action, but only once the gate opens: time served at the
    stage, a check-in today saying they feel fine, and -- for the first step --
    an adult having cleared them. The refusal explains itself, because a greyed
    out button with no reason is how a kid decides the app is broken and goes
    back to training on their own.
    """
    try:
        return store.advance_return_plan(principal.id, plan_id)
    except StoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/wellness/plans/{plan_id}/clearance")
def clear_plan(
    plan_id: int,
    body: Clearance,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Record that a human has said this athlete can start their ramp.

    **This endpoint never generates a clearance -- it stores someone else's.**
    An athlete cannot clear themselves, and a plan that needs a clinician can
    only be cleared by a guardian, who is the person with standing to say what
    a doctor told the family. A coach can clear the ordinary ones, which is a
    judgement coaches already make at every practice.
    """
    plan = store.conn.execute(
        "SELECT athlete_id, clearance FROM return_plans WHERE id = ?", (plan_id,)
    ).fetchone()
    if plan is None:
        raise HTTPException(status_code=404, detail="no return plan with that id")

    athlete_id = int(plan["athlete_id"])
    if principal.id == athlete_id:
        raise HTTPException(
            status_code=403,
            detail="you cannot clear your own return, so ask a parent or your coach",
        )

    is_guardian = guardians_mod.guards(store.conn, principal.id, athlete_id)
    if plan["clearance"] == rtp_mod.Clearance.CLINICIAN and not is_guardian:
        raise HTTPException(
            status_code=403,
            detail=(
                "this one has to be recorded by a parent or guardian, because it "
                "needs what a doctor or physio told the family"
            ),
        )
    if not is_guardian and not principal.is_staff:
        raise HTTPException(status_code=403, detail="not your athlete")
    if principal.is_staff and not is_guardian:
        owner = store.conn.execute(
            "SELECT org_id FROM users WHERE id = ?", (athlete_id,)
        ).fetchone()
        if owner is None or owner["org_id"] != principal.org_id:
            raise HTTPException(status_code=404, detail="no return plan with that id")

    try:
        return store.clear_return_plan(
            plan_id, principal.id, principal.display_name, body.clinician_name,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/wellness/plans/{plan_id}/history")
def plan_history(
    plan_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who decided what, and when. The one record here that may need answering
    for later, so it is readable by everyone with standing over the athlete."""
    plan = store.conn.execute(
        "SELECT athlete_id FROM return_plans WHERE id = ?", (plan_id,)
    ).fetchone()
    if plan is None:
        raise HTTPException(status_code=404, detail="no return plan with that id")
    athlete_id = int(plan["athlete_id"])

    allowed = principal.id == athlete_id or guardians_mod.guards(
        store.conn, principal.id, athlete_id
    )
    if not allowed and principal.is_staff:
        owner = store.conn.execute(
            "SELECT org_id FROM users WHERE id = ?", (athlete_id,)
        ).fetchone()
        allowed = owner is not None and owner["org_id"] == principal.org_id
    if not allowed:
        raise HTTPException(status_code=404, detail="no return plan with that id")
    return {"events": store.plan_history(plan_id)}


class RecognitionTemplate(BaseModel):
    milestone: str
    # Several wordings, one per paragraph, so the limit is on the whole pool
    # rather than on one message. The per-message cap lives in the store,
    # where the splitting happens.
    body: str = Field(default="", max_length=8000)
    enabled: bool = True
    from_voice: Literal["coach", "voice"] = "coach"


@app.get("/api/parent/athletes/{athlete_id}/report")
def parent_monthly_report(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Last complete month, for one child, to their guardian.

    The weekly team digest names nobody because it gets forwarded. This is
    the opposite object -- one household, one child, and naming them is the
    point. What it still will not do is compare them to their teammates.
    """
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    _require_feature(store, athlete_id, "parent_report")
    report = parent_report_mod.build(store.conn, athlete_id)
    if report is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    return {"subject": parent_report_mod.subject_line(report), **report.to_dict()}


@app.get("/api/parent/athletes/{athlete_id}/report/preview",
         response_class=HTMLResponse)
def parent_monthly_report_preview(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> str:
    """The email exactly as it will arrive, for a parent who wants to look."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    _require_feature(store, athlete_id, "parent_report")
    report = parent_report_mod.build(store.conn, athlete_id)
    if report is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    return parent_report_mod.render_html(report)


@app.get("/api/parent/athletes/{athlete_id}/drills")
def parent_drill_log(
    athlete_id: int,
    days: int = Query(default=30, ge=1, le=180),
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Everything their athlete has done, across every drill.

    A parent gets the same picture a coach does, for their own child: what was
    trained, how much, how it was scored, and what was held for review. Held
    sessions are shown rather than hidden -- a parent finding out from their
    child that something was queried is worse than reading it here.
    """
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    # Clamped rather than refused: a family without the parent plan still sees
    # the last month, which is enough for their child's own progress to be
    # visible. The limit is felt looking back over a season, which is exactly
    # who the paid product is for.
    window = entitlements.for_athlete(store.conn, athlete_id).history_days
    return store.drill_log(athlete_id, min(days, window) if window else days)


def _shot_payload(store: Store, athlete_id: int) -> dict[str, Any]:
    """Shot speed history plus this athlete's own standing.

    The same payload for the athlete, their parent and their coach. Standing is
    a percentile of this one athlete -- never a list, never anyone else's.
    """
    from datetime import date as _date

    return {
        "sessions": shotspeed_mod.history(store.conn, athlete_id),
        "standing": shotspeed_mod.standing(store.conn, athlete_id, clock.today().isoformat()),
        "limits": list(shotspeed_mod.LIMITS),
    }


def _parent_week(store: Store, athlete_id: int) -> dict[str, Any]:
    week = parent_weekly_mod.build(store.conn, athlete_id)
    if week is None:
        raise HTTPException(status_code=404, detail="unknown athlete")
    open_url = f"{CONFIG.app_base_url.rstrip('/')}/app/parent.html" if CONFIG.app_base_url else ""
    return {**week.to_dict(), "html": parent_weekly_mod.render_html(week, open_url)}


@app.get("/api/parent/athletes/{athlete_id}/week")
def parent_week(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Last week for one child, to their own parent, with the email exactly as it arrives on Monday."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return _parent_week(store, athlete_id)


@app.get("/api/coach/athletes/{athlete_id}/parent-week")
def coach_parent_week(
    athlete_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this player's parents are sent on Monday, for the staff who will be asked about it. Own teams only."""
    if not _athlete_for_staff(store, principal, athlete_id):
        raise HTTPException(status_code=404, detail="no such player on your teams")
    return _parent_week(store, athlete_id)


@app.get("/api/parent/athletes/{athlete_id}/shot-speed")
def parent_shot_speed(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Their child's shot speeds over recent sessions. Their child only."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return _shot_payload(store, athlete_id)


@app.get("/api/me/shot-speed")
def my_shot_speed(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """An athlete's own shot speeds over recent sessions."""
    return _shot_payload(store, principal.id)


@app.get("/api/coach/athletes/{athlete_id}/training")
def coach_athlete_training(
    athlete_id: int,
    days: int = Query(default=30, ge=7, le=180),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One player, drilled into: what they have been doing, drill by drill, for a coach whose team they are on.

    The same picture a parent gets of their own child (`store.drill_log`), plus the level, streak and badges and a strip of
    the last 28 days. Work the athlete logged themselves is marked as such, never mixed in as measured. No team targets,
    no rank and no other player appear here. A coach asking for a player outside their teams, or anyone who is not an
    athlete, is refused the same way, so a guessed id tells them nothing.
    """
    row = store.conn.execute(
        "SELECT id FROM users WHERE id = ? AND org_id = ? AND role = 'athlete' AND active = 1",
        (athlete_id, principal.org_id)).fetchone()
    if row is None or not _staff_sees(store, principal, athlete_id):
        raise HTTPException(status_code=404, detail="no such player on your teams")
    profile = store.athlete_profile(athlete_id)
    log = store.drill_log(athlete_id, days)
    teams = [r["name"] for r in store.conn.execute(
        "SELECT t.name FROM team_members tm JOIN teams t ON t.id = tm.team_id WHERE tm.user_id = ? AND t.org_id = ? "
        "ORDER BY t.name", (athlete_id, principal.org_id))]
    from datetime import timedelta
    today = clock.today()
    strip_days = {}
    for s in store.drill_log(athlete_id, 28)["sessions"]:
        if s["status"] != "counted":
            continue
        d = strip_days.setdefault(s["day"], {"sessions": 0, "logged": 0})
        d["sessions"] += 1
        d["logged"] += 1 if s["self_reported"] else 0
    strip = []
    for i in range(27, -1, -1):
        day = (today - timedelta(days=i)).isoformat()
        d = strip_days.get(day, {"sessions": 0, "logged": 0})
        strip.append({"day": day, **d})
    # Newest day first, whatever order they were synced in: an offline session recorded Sunday and uploaded Monday sits on
    # Sunday.
    log["sessions"] = sorted(log["sessions"], key=lambda s: (s["day"], s["session_id"]), reverse=True)
    counted = [s for s in log["sessions"] if s["status"] == "counted"]
    return {
        "athlete": {
            "athlete_id": athlete_id, "display_name": profile["display_name"], "teams": teams,
            "level": profile["level"], "streak": profile["streak"], "longest_streak": profile["longest_streak"],
            "badges": [{"name": b["name"], "tier": b["tier"]} for b in profile["badges"]],
            "last_active": counted[0]["day"] if counted else None,
        },
        "strip": strip,
        "film": store.film_watch_log(athlete_id, days),
        **log,
    }


@app.get("/api/coach/athletes/{athlete_id}/shot-speed")
def coach_shot_speed(
    athlete_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One athlete's shot speeds, for a coach whose team they are on.

    Per athlete on purpose: there is no endpoint that lists speeds across a
    team, so nothing can be sorted into a ranking from here.
    """
    if not _staff_sees(store, principal, athlete_id):
        raise HTTPException(status_code=403, detail="that athlete is not on your teams")
    return _shot_payload(store, athlete_id)




@app.get("/api/parent/athletes/{athlete_id}/messages")
def parent_messages(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Every message their athlete has been sent.

    A copy of all of it, because a parent should never learn what their child
    was told from the child. There is no reply field here and no endpoint
    behind one: these messages go one way by design.
    """
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    rows = store.conn.execute(
        "SELECT kind, title, body, from_name, created_at FROM notifications "
        "WHERE about_athlete_id = ? AND is_copy = 1 ORDER BY id DESC LIMIT 100",
        (athlete_id,),
    ).fetchall()
    return {
        "messages": [dict(r) for r in rows],
        "replies_allowed": False,
        "note": (
            "You see everything your athlete is sent. Messages here are "
            "one-way, so nobody can reply through the app, including you."
        ),
    }


@app.get("/api/guardians/onboarding")
def parent_onboarding(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this guardian still has to decide, per child.

    Short for a different reason than the athlete's: a parent's job here is
    not to set anything up, it is to make one decision that is genuinely
    theirs. Padding it with tasks would dress a consent screen up as a tour.
    """
    return onboarding_mod.parent_progress(store.conn, principal.id)


@app.get("/api/me/onboarding")
def athlete_onboarding(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where a new athlete is, and what is stopping them.

    Deliberately shorter than a coach's. Someone setting up a program will
    read six steps; a twelve-year-old who wants to go outside will read one,
    and the one that matters is recording a session.
    """
    return onboarding_mod.athlete_progress(store.conn, principal.id)


@app.get("/api/me/week-plan")
def athlete_week_plan(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The athlete's week in one glance: assignments, budget, film, and a plain
    line that says what this week actually asks for.
    """
    # _athlete_age lives in week_plan and was never imported here, so this
    # endpoint raised NameError on every call it ever received.
    from .week_plan import _athlete_age

    return {
        **store.week_plan(athlete_id=principal.id).to_dict(),
        "age": _athlete_age(store.conn, principal.id),
    }


@app.get("/api/coach/onboarding")
def coach_onboarding(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Where this program is in setting itself up.

    Derived from the database every time rather than from a flag saying
    somebody clicked "done" -- a remembered dismissal stays ticked after the
    team is deleted, and cannot tell a director who came back a week later
    where they actually got to.
    """
    # A coach who joined a program somebody else built gets orientation
    # rather than a setup checklist: the teams and athletes already exist, and
    # handing them "create your first team" would be telling them to redo work
    # that is done.
    if not principal.is_director:
        return onboarding_mod.staff_progress(
            store.conn, principal.id, principal.org_id,
        )
    return onboarding_mod.progress(
        store.conn,
        principal.org_id,
        "family" if store.is_family(principal.org_id) else "program",
    )


@app.get("/api/coach/recognition")
def recognition_templates(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The milestones, with whatever words this program has written for them.

    Each carries how many wordings it has and how far short of the squad that
    falls. No two athletes get the same sentence for the same milestone inside
    a month -- but that promise can only be kept while there are wordings
    left, and the coach is the only person who can write more.
    """
    milestones = store.recognition_templates(principal.org_id)
    return {
        "milestones": milestones,
        "tokens": list(recognition_mod.TOKENS),
        "voice": store.program_voice(principal.org_id),
        "voices": list(recognition_mod.Voice.ALL),
        "is_family": store.is_family(principal.org_id),
        "window_days": recognition_mod.WINDOW_DAYS,
        "short_by": max((m["short_by"] for m in milestones), default=0),
    }


class RecognitionPreview(BaseModel):
    body: str = Field(default="", max_length=8000)
    athlete_id: int | None = None


@app.post("/api/coach/recognition/preview")
def preview_recognition(
    body: RecognitionPreview,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this message will look like when it lands.

    Rendered by the same function that sends it, so the preview and the real
    thing cannot drift. It matters most for a parent writing to their own
    child, where there is no coach to notice the wording came out wrong.
    """
    return store.preview_recognition(principal.org_id, body.body, body.athlete_id)


@app.get("/api/coach/recognition/sent")
def recognition_sent(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What has actually gone out, and to whom.

    A coach can ask their athletes. A parent writing these for their own
    children is often the only person who would ever check, so it is worth
    being able to see the messages as sent rather than as intended.
    """
    return {"sent": store.recognition_sent(principal.org_id)}


@app.put("/api/coach/recognition")
def set_recognition_template(
    body: RecognitionTemplate,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Put a coach's own words on a milestone.

    Staff rather than directors only: the words a coach uses with their own
    athletes are theirs, and a program that wants that locked down can do it
    by not making people coaches.
    """
    try:
        return store.set_recognition_template(
            principal.org_id, body.milestone, body.body, body.enabled, principal.id,
            from_voice=body.from_voice,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/coach/ball")
def team_ball_drills(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Skill work across the squad, and who needs help pointing their phone."""
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    return store.team_ball_drills([a["athlete_id"] for a in athletes])


@app.get("/api/coach/evaluation")
def evaluation_export(
    team_id: int | None = None,
    weeks: int = Query(default=12, ge=4, le=52),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The artifact a coach takes into tryouts.

    Deliberate rather than incidental: coaches will use this data at selection
    whether or not anyone designs for it, and the realistic alternative is a
    screenshot of a leaderboard ranked by volume with a child's name at the
    bottom. Participation and improvement only, alphabetical, no totals.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return evaluation_mod.build(
        store.conn, principal.org_id, team_id, weeks=weeks,
        scope=principal.scope_filter(),
    ).to_dict()


@app.get("/api/coach/evaluation.csv", response_class=PlainTextResponse)
def evaluation_export_csv(
    team_id: int | None = None,
    weeks: int = Query(default=12, ge=4, le=52),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> str:
    """The same thing as a file, caveats included.

    The preamble rides along as comment lines because a caveat that lives only
    in the web page does not survive the export -- and the export is what
    reaches the selection meeting.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return evaluation_mod.build(
        store.conn, principal.org_id, team_id, weeks=weeks,
        scope=principal.scope_filter(),
    ).to_csv()


@app.get("/api/coach/practice")
def practice_briefing(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The ninety seconds before practice starts.

    One card: who is not training, who is on modified work, who is worth an
    eye, and what the squad has not got through. Composed from the same
    functions the full screens use, so it cannot drift from the screen a coach
    opens next.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    return practice_mod.brief(
        store, principal.org_id, team_id, scope=principal.scope_filter()
    ).to_dict()


@app.get("/api/coach/wellness")
def team_wellness(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who on this squad is carrying something.

    Coaches get what changes a training decision -- area, severity band, how
    long, which way it is going. They do not get the athlete's own note; that
    is the athlete's and their guardian's. The split is enforced here rather
    than in the client, because a client-side filter is a suggestion.
    """
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")

    athletes = coach_roster(
        store.conn, principal.org_id, team_id, "week", scope=principal.scope_filter()
    )
    carrying, counts = [], {}
    for athlete in athletes:
        status = store.wellness_status(athlete["athlete_id"])
        # A ramp counts as carrying something even once the pain has gone --
        # an athlete mid-return is exactly who a coach must not push.
        if not status.reports and not status.plans:
            continue
        counts[status.action] = counts.get(status.action, 0) + 1
        carrying.append({
            "athlete_id": athlete["athlete_id"],
            "display_name": athlete["display_name"],
            "action": status.action,
            **{k: v for k, v in status.to_dict(include_notes=False).items()
               if k in ("open_reports", "blocked_tissues", "plans")},
        })

    carrying.sort(key=lambda a: -wellness_mod.Action.rank(a["action"]))
    return {"athletes": carrying, "counts": counts, "roster": len(athletes)}


class ScheduleAbsence(BaseModel):
    athlete_id: int
    starts_on: str = Field(min_length=10, max_length=10)
    ends_on: str = Field(min_length=10, max_length=10)
    reason: str = Field(default="", max_length=200)


def _require_feature(store: Store, athlete_id: int, key: str) -> None:
    """Refuse a household feature this family has not got.

    One function, so the free-forever list cannot be worked around by a call
    site that forgets. `Entitlement.has` returns True for anything free
    regardless of payment, so passing a free key here is a no-op by
    construction rather than by discipline.

    402 rather than 403: this is not a permission problem and the copy should
    not read like one. A family that has not bought the parent product has
    done nothing wrong.
    """
    if entitlements.for_athlete(store.conn, athlete_id).has(key):
        return
    feature = entitlements.BY_KEY.get(key)
    raise HTTPException(
        status_code=402,
        detail=(
            f"{feature.label if feature else key} is part of the parent plan. "
            "Your child keeps training, and everything their coach sees is "
            "unaffected."
        ),
    )


def _may_set_absence(store: Store, principal: Principal, athlete_id: int) -> str:
    """A guardian of this child, or staff at their program. Not the athlete.

    A child who can declare their own absence has a button that undoes a
    missed day, and a streak with an undo button is not a streak. It is also
    the wrong call to hand a twelve-year-old: whether the family is away is a
    fact an adult knows.
    """
    if principal.role == "athlete":
        raise HTTPException(
            status_code=403,
            detail="a parent or your coach sets this, so ask them to add it",
        )
    if principal.role in ("coach", "director"):
        row = store.conn.execute(
            "SELECT org_id FROM users WHERE id = ? AND role = 'athlete'",
            (athlete_id,),
        ).fetchone()
        if row is None or int(row["org_id"]) != principal.org_id:
            raise HTTPException(status_code=404, detail="unknown athlete")
        return principal.display_name
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    return principal.display_name


@app.post("/api/absences", status_code=201)
def schedule_absence(
    body: ScheduleAbsence,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Book a holiday or a tournament weekend.

    The days come out of the streak timeline rather than counting as training,
    so the athlete returns to the streak they earned rather than a larger one.
    """
    setter = _may_set_absence(store, principal, body.athlete_id)
    return absence_mod.schedule(
        store.conn, body.athlete_id, body.starts_on, body.ends_on,
        set_by=principal.id, set_by_name=setter, reason=body.reason,
    ).to_dict()


@app.get("/api/absences")
def list_absences(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """An athlete may read their own; adults read the children they cover."""
    if principal.role == "athlete":
        if principal.id != athlete_id:
            raise HTTPException(status_code=403, detail="not your athlete")
    else:
        _may_set_absence(store, principal, athlete_id)
    return {
        "absences": [
            a.to_dict() for a in absence_mod.for_athlete(store.conn, athlete_id)
        ],
        "current": (lambda a: a.to_dict() if a else None)(
            absence_mod.current(store.conn, athlete_id)),
    }


@app.delete("/api/absences/{absence_id}")
def cancel_absence(
    absence_id: int,
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    _may_set_absence(store, principal, athlete_id)
    return {"removed": absence_mod.cancel(store.conn, absence_id, athlete_id)}


@app.get("/api/i18n/{locale}")
def strings(locale: str, prefix: str = "") -> dict[str, Any]:
    """The string bundle for a page.

    Public, like the drill catalog: it is interface copy and contains nothing
    about anybody. `prefix` narrows it so a page does not ship copy it never
    renders.
    """
    resolved = i18n.normalize(locale)
    return {
        "locale": resolved,
        "locales": [{"code": c, "label": lb} for c, lb in i18n.LOCALES],
        "strings": i18n.bundle(resolved, prefix),
    }


class LocaleSetting(BaseModel):
    locale: str = Field(min_length=2, max_length=10)


@app.get("/api/me/locale")
def get_locale(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {
        "locale": store.locale_for(principal.id),
        "locales": [{"code": c, "label": lb} for c, lb in i18n.LOCALES],
    }


@app.put("/api/me/locale")
def set_locale(
    body: LocaleSetting,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Anyone sets their own.

    A guardian's language is theirs, not their program's and not their
    child's -- a Spanish-speaking parent of an English-speaking teenager is an
    entirely ordinary household.
    """
    return {"locale": store.set_locale(principal.id, body.locale)}


class AdaptiveSetting(BaseModel):
    athlete_id: int
    accommodations: list[str] = Field(default_factory=list, max_length=10)
    #: Logistics only. "Uses a chair for lower-body work" is training
    #: information; anything more belongs with the family and their clinician.
    note: str = Field(default="", max_length=300)


@app.get("/api/adaptive/options")
def adaptive_options() -> dict[str, Any]:
    """What can be switched off, and why each exists.

    Public reference data. Every string is about what our analysis cannot do,
    never about an athlete -- a program evaluating this product should be able
    to read the stance before signing up to it.
    """
    return {
        "options": [
            {"key": a.key, "label": a.label, "detail": a.detail}
            for a in adaptive_mod.ACCOMMODATIONS
        ],
        "athlete_note": adaptive_mod.ATHLETE_NOTE,
    }


@app.get("/api/adaptive")
def get_adaptive(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """An athlete reads their own; adults read the children they cover."""
    if principal.role == "athlete":
        if principal.id != athlete_id:
            raise HTTPException(status_code=403, detail="not your athlete")
    else:
        _may_set_absence(store, principal, athlete_id)
    return store.adaptive_profile(athlete_id).to_dict()


@app.put("/api/adaptive")
def set_adaptive(
    body: AdaptiveSetting,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """A guardian or the athlete's staff records what does not fit.

    Same rule as a planned absence: an adult sets it. Unlike an absence, an
    athlete could reasonably set this for themselves -- but the parts it
    switches off are the parts that also gate self-reported sessions, so
    leaving it with an adult keeps one door rather than two.
    """
    setter = _may_set_absence(store, principal, body.athlete_id)
    return store.set_adaptive_profile(
        body.athlete_id, body.accommodations,
        set_by=principal.id, set_by_name=setter, note=body.note,
    ).to_dict()


class SelfReport(BaseModel):
    drill_key: str = Field(min_length=1, max_length=60)
    minutes: int = Field(ge=1, le=240)
    reps: int = Field(default=0, ge=0, le=5_000)
    note: str = Field(default="", max_length=200)


@app.post("/api/sessions/self-reported", status_code=201)
def log_self_reported(
    body: SelfReport,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Log work the camera could not count.

    Refused unless the accommodation is on, because a general self-report
    button would be a way around the integrity layer for anybody who wanted
    one. It exists here because the alternative is an athlete whose training
    this app structurally cannot see, and a streak that punishes them for it.
    """
    return store.log_self_reported(
        principal.id, body.drill_key, minutes=body.minutes,
        reps=body.reps, note=body.note,
    )


class TrainingEntry(BaseModel):
    minutes: int = Field(ge=1, le=600)
    activity: Literal["run", "swim"] = "run"
    day: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    note: str = Field(default="", max_length=200)


@app.post("/api/training-log", status_code=201)
def log_training(
    body: TrainingEntry,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Log training the camera will never see -- a run, or time in the pool.

    Open to every athlete, unlike a self-reported session, and the difference
    is what the number is wired to. A logged session earns **nothing** -- no
    XP, no streak, no leaderboard, no badge, no session row. It reaches the
    load model and stops, and the load model only ever raises cautions.

    That is the whole reason an unverifiable number is admissible here and
    nowhere else in this product: there is no direction in which lying about it
    pays. Inflate it and the app tells you to rest. Hide it and the app stays
    quiet when it should not have.
    """
    from datetime import date as _date
    try:
        day = _date.fromisoformat(body.day) if body.day else None
    except ValueError:
        raise HTTPException(status_code=400, detail="day must be YYYY-MM-DD")
    try:
        return store.log_training(
            principal.id, minutes=body.minutes, activity=body.activity,
            day=day, note=body.note,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/training-log")
def read_training_log(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this athlete has logged, and what it is used for."""
    entries = store.training_log(principal.id)
    by_activity: dict[str, int] = {}
    for entry in entries:
        by_activity[entry["activity"]] = (
            by_activity.get(entry["activity"], 0) + entry["minutes"]
        )
    return {
        "entries": entries,
        "minutes_by_activity": by_activity,
        "total_minutes": sum(by_activity.values()),
        "counts_toward": "training load only",
        "note": (
            "Logged training earns no XP and appears on no leaderboard. It "
            "exists so the load model can see the work that happens away from "
            "the camera, which for a runner or a swimmer is nearly all of it."
        ),
    }


@app.get("/api/org/export")
def program_export(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> Response:
    """Everything this program owns, as a zip of documented CSVs.

    Directors only: it is the whole program's data, and that is a director's
    call rather than an assistant coach's.

    A cautious director asks the lock-in question and is right to. The answer
    has to be an artifact rather than a promise -- a file they can take to a
    competitor with enough documentation inside it that a stranger can use it
    without asking us anything.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can export the whole program",
        )
    row = store.conn.execute(
        "SELECT name FROM organizations WHERE id = ?", (principal.org_id,)
    ).fetchone()
    slug = "".join(
        c.lower() if c.isalnum() else "-" for c in (row["name"] if row else "program")
    ).strip("-") or "program"
    return Response(
        content=portability_mod.build(store.conn, principal.org_id),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}-export.zip"'
        },
    )


@app.get("/api/org/export/roster.csv", response_class=PlainTextResponse)
def program_roster_csv(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> str:
    """Just the roster, in the shape our own importer reads.

    The piece a program most often wants on its own, and the file that proves
    the format is a format: it round-trips through this product's own parser,
    so it will parse anywhere.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can export the whole program",
        )
    return portability_mod.roster_csv(store.conn, principal.org_id)


@app.get("/api/pricing")
def pricing() -> dict[str, Any]:
    """The whole feature line and what a household pays, in public.

    A family deciding whether to pay should be able to read exactly what they
    are and are not buying -- including the reason every free feature is free,
    which is the part that stops the line moving quietly later.
    """
    return {
        "club": {
            "plan": billing_mod.PLANS_BY_CODE["club_free"].to_dict(),
            "costs_the_club": 0,
            "note": (
                "Free for the club, for ever. Everything a coach or an athlete "
                "needs is included at zero paying parents."
            ),
        },
        "household": {
            "season_months": billing_mod.SEASON_MONTHS,
            "first_child_cents": billing_mod.HOUSEHOLD_SEASON_CENTS,
            "sibling_cents": billing_mod.HOUSEHOLD_SIBLING_CENTS,
            "free_from_child": billing_mod.HOUSEHOLD_FREE_FROM_CHILD,
            "monthly_cents": billing_mod.HOUSEHOLD_MONTHLY_CENTS,
            "trial_days": billing_mod.HOUSEHOLD_TRIAL_DAYS,
            "examples": [billing_mod.household_quote(n) for n in (1, 2, 3)],
        },
        "club_roster": {
            "plan": billing_mod.PLANS_BY_CODE["club_roster"].to_dict(),
            "per_athlete_day_cents":
                billing_mod.PLANS_BY_CODE["club_roster"].per_athlete_day_cents,
            # Worked example at the length the pitch is usually made for.
            "example": {
                "athletes": 500,
                "season_starts_on": "2027-02-01",
                "season_ends_on": "2027-06-30",
                "days": 150,
                "per_athlete_cents": 150 * billing_mod.PLANS_BY_CODE["club_roster"].per_athlete_day_cents,
                "total_cents": 500 * 150 * billing_mod.PLANS_BY_CODE["club_roster"].per_athlete_day_cents,
            },
            "recommended_dues_multiple": billing_mod.RECOMMENDED_DUES_MULTIPLE,
            # No automatic rebate. One may be granted per club by the operator.
            "rebate_rate": 0.0,
            "note": (
                "The club pays per rostered athlete per day of its season, between "
                "the start and end dates the director sets, and covers it by "
                "adding a line to its own season fee. The "
                "money still comes from parents, through the channel they already "
                "pay through, and so the club is out nothing, every athlete is "
                "covered. A sponsorship rebate may be arranged for a club "
                "individually; it is not part of the standard price."
            ),
        },
        "club_pays_instead": {
            "note": (
                "A club that would rather cover its families buys a "
                "seat-metered plan. Those include the parent product for "
                "every athlete on the roster, which is what paying for seats "
                "means here, and it is cheaper than covering families one at "
                "a time."
            ),
            "plans": [
                p.to_dict() for p in billing_mod.PLANS
                if p.offered and p.payer == billing_mod.PAYER_PROGRAM
                and p.price_cents > 0
            ],
        },
        "features": entitlements.catalog(),
    }


@app.get("/api/parent/athletes/{athlete_id}/plan")
def household_plan(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What this family has, and what a season would cost them."""
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    children = len(guardians_mod.athletes_for(store.conn, principal.id))
    return {
        **entitlements.for_athlete(store.conn, athlete_id).to_dict(),
        "quote": billing_mod.household_quote(children),
    }


@app.post("/api/parent/athletes/{athlete_id}/plan/hardship", status_code=201)
def request_hardship(
    athlete_id: int,
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The parent product, free, no questions and nobody told.

    Self-service on purpose. A family that has to ask their child's coach for
    a discount is a family that will not ask, and this product already
    promises it does not score what a household can afford.
    """
    guardians_mod.require_guardianship(store.conn, principal.id, athlete_id)
    billing_mod.grant_hardship(store.conn, athlete_id, actor=f"guardian:{principal.id}")
    return entitlements.for_athlete(store.conn, athlete_id).to_dict()


class Sponsorship(BaseModel):
    #: Empty means every athlete on the roster.
    athlete_ids: list[int] = Field(default_factory=list, max_length=2000)


@app.post("/api/org/sponsor", status_code=201)
def sponsor(
    body: Sponsorship,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Cover the parent product for particular athletes, free to the club.

    The scaled-up hardship path: a director who knows their community
    covering families who will not ask. A club wanting to cover everybody
    should buy a seat plan, which includes it by definition.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can sponsor athletes")
    covered = billing_mod.sponsor_athletes(
        store.conn, principal.org_id, body.athlete_ids or None)
    return {"sponsored": covered, "cost_to_the_club_cents": 0}


class RebateSpend(BaseModel):
    amount_cents: int = Field(ge=1, le=1_000_000)
    reason: str = Field(min_length=1, max_length=200)


@app.get("/api/org/invoice")
def org_invoice(
    dues_add_cents: int | None = Query(default=None, ge=0, le=50_000),
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What a season costs this club, and what the arrangement returns.

    Written to be read by a director deciding, so it leads with the number
    that makes it an easy yes: they are not being asked to find budget, they
    are being shown a line on dues that covers it. A sponsorship rebate
    appears only for a club the operator granted one.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can see the invoice")
    invoice = billing_mod.roster_invoice(
        store.conn, principal.org_id, dues_add_cents=dues_add_cents)
    return {
        **invoice.to_dict(),
        "rebate_balance_cents": billing_mod.rebate_balance(
            store.conn, principal.org_id),
    }


@app.get("/api/org/sponsorship-fund")
def sponsorship_rebate(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The sponsorship rebate's balance and where it came from and went."""
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can see the rebate")
    return {
        "balance_cents": billing_mod.rebate_balance(store.conn, principal.org_id),
        "ledger": billing_mod.rebate_ledger(store.conn, principal.org_id),
    }


@app.post("/api/org/sponsorship-fund/spend", status_code=201)
def spend_sponsorship_rebate(
    body: RebateSpend,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Draw the rebate down, typically for a family who cannot afford the
    season.

    The reason is recorded because a director will be asked where it went,
    and the answer should be in the product rather than in their memory.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can spend the rebate")
    balance = billing_mod.spend_rebate(
        store.conn, principal.org_id, body.amount_cents, body.reason)
    return {"balance_cents": balance}


class TopicVideo(BaseModel):
    """One curriculum topic and the video a coach chose for it.

    Named for what it is rather than what it produces: the request carries
    *topics*, and clips are what the endpoint creates from them. That also
    keeps it clear of the privacy guard, which requires any field named for a
    clip or a video to be something the schema can prove cannot carry one --
    `video` below is a 200-character string, which qualifies.
    """

    topic: str = Field(min_length=1, max_length=80)
    #: A link or a bare id, capped short.
    video: str = Field(min_length=1, max_length=200)


class CurriculumInstall(BaseModel):
    #: Topics left out simply stay uninstalled; nothing is created without a
    #: real video behind it.
    topics: list[TopicVideo] = Field(default_factory=list, max_length=200)
    provider: str = Field(default="youtube", max_length=20)


@app.get("/api/curriculum/{sport}")
def sport_curriculum(sport: str) -> dict[str, Any]:
    """A sport's IQ film curriculum, with the videos still to be chosen.

    Public reference data. Every topic carries its focus, age band, target
    positions, the length the cut should be, a note on what footage to look
    for, and the comprehension question with the reason its answer is right.
    The one field it does not carry is a video id -- see curriculum.py for why
    inventing those would be worse than shipping none.

    A sport with no syllabus returns an empty list and a note saying so, rather
    than a 404: "nothing written yet" is a real answer to this question, and a
    coach asking it deserves to be told rather than to see an error.
    """
    return curriculum.catalogue(sport)


@app.post("/api/coach/curriculum/{sport}", status_code=201)
def install_sport_curriculum(
    sport: str,
    body: CurriculumInstall,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Load the curriculum, creating a clip for every topic given a video.

    Safe to run repeatedly: a coach can paste in five links today and the rest
    next week without duplicating what is already there.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403,
            detail="only a director can load a curriculum for the program",
        )
    if not curriculum.topics_for(sport):
        raise HTTPException(
            status_code=404, detail=f"there is no curriculum for {sport} yet",
        )
    return curriculum.install(
        store, principal.org_id,
        {item.topic: item.video for item in body.topics},
        sport=sport, provider=body.provider, created_by=principal.id,
    )


@app.get("/api/technique/{drill_key}")
def technique_reference(drill_key: str) -> dict[str, Any]:
    """What a good rep of this drill looks like.

    Public reference data, like the drill catalog itself -- it describes a
    movement and contains nothing about any athlete. Served from here rather
    than pointing a browser at somebody else's video: a third-party embed
    brings an ad before a drill, a sidebar of recommendations, and a way out
    of the app, none of which belong in front of a child mid-session.
    """
    reference = technique_mod.reference(drill_key)
    if not reference:
        raise HTTPException(status_code=404, detail=f"unknown drill: {drill_key}")
    # No animated stick figure is sent. It used to ride along here as an inline
    # SVG; it was taken off every drill. offdays/demo.py is left in place, unused.
    return reference


@app.get("/api/technique")
def technique_coverage() -> dict[str, Any]:
    """Which drills have cues written for them, and which have a clip on disk.

    Reported rather than hidden. "Every drill has a reference" is only true in
    the sense that every drill has something, and a caller deserves to know
    the difference.
    """
    return technique_mod.coverage()


@app.get("/api/sports")
def list_sports() -> dict[str, Any]:
    """The sports an athlete can say they play, for the picker.

    Public reference data, like the drill catalog. Seasons rather than hours,
    because a twelve-year-old can answer which seasons they play basketball
    and cannot answer how many hours a year.
    """
    return {
        "seasons": list(sports_mod.SEASONS),
        "sports": [s.to_dict() for s in sports_mod.CATALOG],
    }


@app.get("/api/me/sports")
def get_my_sports(
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"sports": store.athlete_sports(principal.id)}


@app.put("/api/me/sports")
def set_my_sports(
    body: AthleteSports,
    principal: Principal = Depends(_athlete),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Record what else this athlete plays.

    The athlete's own to set. It relaxes their specialisation gate and trims
    their weekly budget, so it is worth being clear that it is self-reported:
    a coach sees the list on the roster, which is the check that matters.
    """
    saved = store.set_athlete_sports(
        principal.id, [entry.model_dump() for entry in body.sports]
    )
    # Nested, not spread: Profile.to_dict() carries its own "sports" key and
    # spreading it silently replaced the ordered list we just saved.
    profile = benchmarks_mod.sport_profile(store.conn, principal.id)
    return {"sports": saved, "profile": profile.to_dict()}


@app.put("/api/athletes/{athlete_id}/sports")
def set_athlete_sports(
    athlete_id: int,
    body: AthleteSports,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Same, filled in by a coach -- usually from a roster form at signup."""
    owner = store.conn.execute(
        "SELECT org_id FROM users WHERE id = ?", (athlete_id,)
    ).fetchone()
    if owner is None or owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=404, detail="unknown athlete")
    saved = store.set_athlete_sports(
        athlete_id, [entry.model_dump() for entry in body.sports]
    )
    profile = benchmarks_mod.sport_profile(store.conn, athlete_id)
    return {"sports": saved, "profile": profile.to_dict()}


class CreateFamily(BaseModel):
    family_name: str = Field(default="", max_length=200)
    parent_name: str = Field(min_length=1, max_length=120)
    email: str | None = None


class FamilyAthlete(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    dominant_hand: Literal["left", "right"] | None = None


@app.post("/api/family", status_code=201)
def create_family(body: CreateFamily, store: Store = Depends(get_store)) -> dict[str, Any]:
    """Set up a household with no club behind it.

    The parent ends up wearing both hats: director of their own small program,
    and guardian of their own children. Those are genuinely different roles --
    one sets the training, the other consents to it -- and they stay two
    records rather than one blurred super-role, so the consent checks keep
    meaning something even with the same person on both sides.
    """
    made = store.create_family(body.family_name, body.parent_name, body.email)
    return made


@app.post("/api/family/athletes", status_code=201)
def add_family_athlete(
    body: FamilyAthlete,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Add a child to a family account, guardian link and all."""
    if not store.is_family(principal.org_id):
        raise HTTPException(
            status_code=400,
            detail="that is a program account, so add athletes from the coach dashboard",
        )
    team = store.conn.execute(
        "SELECT join_code FROM teams WHERE org_id = ? ORDER BY id LIMIT 1",
        (principal.org_id,),
    ).fetchone()
    try:
        return store.add_family_athlete(
            principal.org_id, principal.id, body.display_name,
            birth_year=body.birth_year, dominant_hand=body.dominant_hand,
            join_code=team["join_code"] if team else None,
        )
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class SiblingCompare(BaseModel):
    on: bool


@app.get("/api/family/board")
def family_board(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """What a household sees instead of a leaderboard.

    Not a ranking by default. A club board works because forty athletes of
    roughly the same age are already competing for the same places; a
    household is a nine-year-old and a thirteen-year-old, and ranking them by
    reps says nothing except which of them is older.
    """
    if not store.is_family(principal.org_id):
        raise HTTPException(
            status_code=400,
            detail="that is a program account, and the team leaderboard is at /leaderboard",
        )
    return store.family_board(principal.org_id)


@app.put("/api/family/board/compare")
def set_sibling_compare(
    body: SiblingCompare,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Turn the side-by-side view on or off.

    The parent's call, because parents know their own children. Even on, it
    compares consistency and form and never volume -- a younger sibling can
    win turning up and can win moving well, and cannot win reps against
    someone four years older.
    """
    try:
        return store.set_sibling_compare(principal.org_id, body.on)
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class ProgramVoice(BaseModel):
    name: str = Field(default="", max_length=120)
    title: str = Field(default="", max_length=120)


@app.put("/api/coach/voice")
def set_program_voice(
    body: ProgramVoice,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Name the senior figure whose recognition carries extra weight.

    Directors only: whose name goes on a message to a child is a decision
    about the program, not about one team.
    """
    if not principal.is_director:
        raise HTTPException(
            status_code=403, detail="only a director can set the program voice",
        )
    return store.set_program_voice(principal.org_id, body.name, body.title)


@app.get("/api/sports/catalog")
def sports_catalog() -> dict[str, Any]:
    """Every sport a program can sign up as, for the signup dropdown.

    Public and unauthenticated: it is the list you need *before* you have an
    account. Each entry says whether positions are modelled for it, so the
    signup form can be honest rather than promising a position picker that
    turns out to be empty.
    """
    return {
        "sports": [
            {
                **sport.to_dict(),
                "positions": len(positions_mod.for_sport(sport.key)),
            }
            for sport in sports_mod.CATALOG
        ]
    }


@app.get("/api/positions")
def list_positions(
    principal: Principal = Depends(_principal),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """The positions this org's sport actually models.

    Exists so the join form can offer a list instead of a text box. Free-text
    positions are normalised on read, but normalising a guess is repair work;
    a dropdown means there is nothing to repair. A sport with no position
    model returns an empty list, and the form falls back to free text rather
    than showing another sport's positions.
    """
    sport = _org_sport(store, principal.org_id)
    row = store.conn.execute(
        "SELECT position_emphasis_min_age FROM organizations WHERE id = ?",
        (principal.org_id,),
    ).fetchone()
    min_age = 15 if row is None or row[0] is None else int(row[0])
    return {
        "sport": sport,
        "positions": [p.to_dict() for p in positions_mod.for_sport(sport)],
        "position_emphasis_min_age": min_age,
        "applies_from": _specialisation_label(min_age),
        # So the join form can say what recording a position will and will not
        # do, instead of implying it changes training for everyone.
        "note": (
            "Position is recorded for every athlete. It shapes training "
            f"guidance from age {min_age}." if min_age < 99 else
            "Position is recorded for every athlete, and this program keeps "
            "all ages on the all-round training plan."
        ),
    }


# ----------------------------------------------------------------------
# The director's home: all teams, one team, one player
# ----------------------------------------------------------------------

@app.get("/api/coach/overview")
def coach_overview(
    window: Literal["week", "month", "season", "all"] = "week",
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One row per team and the short list of things that need a person. A coach sees only their own teams."""
    waiting = 0
    if _org_sport(store, principal.org_id) == "lacrosse" and video_scout_mod.enabled():
        waiting = len(video_scout_mod.pending_for(store.conn, principal.org_id, "lacrosse"))
    return overview_mod.program_overview(store.conn, principal.org_id, principal.team_ids, window,
                                         suggestions=waiting if principal.is_director else 0)


@app.get("/api/coach/overview/team/{team_id}")
def coach_overview_team(
    team_id: int,
    window: Literal["week", "month", "season", "all"] = "week",
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    _one_team_scope(principal, store, team_id)          # 404 for another program, 403 for a team that is not theirs
    return overview_mod.team_detail(store.conn, principal.org_id, team_id, window)


@app.get("/api/coach/overview/player/{athlete_id}")
def coach_overview_player(
    athlete_id: int,
    window: Literal["week", "month", "season", "all"] = "week",
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    owner = store.conn.execute(
        "SELECT org_id FROM users WHERE id = ? AND role = 'athlete' AND active = 1", (athlete_id,)).fetchone()
    if owner is None or owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=404, detail="unknown athlete")
    if not _staff_sees(store, principal, athlete_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that athlete's team")
    return overview_mod.player_detail(store.conn, principal.org_id, athlete_id, window)


@app.get("/api/coach/overview/coaches")
def coach_overview_coaches(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Who is coaching, who has opened the app, who is sending videos. Directors only."""
    if not principal.is_director:
        raise HTTPException(status_code=403, detail="only a director can see every coach")
    return overview_mod.coaches_overview(store.conn, principal.org_id)


@app.get("/api/coach/team-ranking")
def coach_team_ranking(
    window: Literal["week", "month", "season", "all"] = "week",
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Every athlete in the program (or one team), by full name, ranked, including those with nothing done.

    A director sees the whole program and may narrow to one team; a coach sees their own teams and is
    refused one that is not theirs. Athletes and parents never reach this (`_staff`).
    """
    scope = _one_team_scope(principal, store, team_id)
    rows = team_ranking_rows(store.conn, principal.org_id, scope, window)
    team = None
    if team_id is not None:
        found = store.conn.execute("SELECT id, name FROM teams WHERE id = ?", (team_id,)).fetchone()
        team = {"id": found["id"], "name": found["name"]} if found else None
    return {"window": window, "team": team, "total": len(rows),
            "trained": sum(1 for r in rows if r["trained"]), "rows": rows}


@app.get("/api/standings")
def get_standings(
    window: Literal["week", "month", "season", "all"] = "week",
    principal: Principal = Depends(_competitor),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    return {"window": window, "teams": team_standings(store.conn, principal.org_id, window)}


# ----------------------------------------------------------------------
# Coach dashboard
# ----------------------------------------------------------------------

@app.get("/api/coach/roster")
def get_roster(
    team_id: int | None = None,
    window: Literal["week", "month", "season", "all"] = "week",
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    if team_id is not None and not principal.can_see_team(team_id):
        raise HTTPException(status_code=403, detail="you are not assigned to that team")
    athletes = coach_roster(
        store.conn, principal.org_id, team_id, window, scope=principal.scope_filter()
    )
    states = {a["athlete_id"]: store.load_state(a["athlete_id"]).to_dict() for a in athletes}
    return {
        "window": window,
        "team_id": team_id,
        "athletes": attach_load(athletes, states),
    }


@app.get("/api/coach/teams")
def get_teams(
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    rows = store.conn.execute(
        "SELECT t.id, t.name, t.season, t.join_code, "
        "  COALESCE(t.daily_wall_ball, 0) AS daily_wall_ball, COALESCE(t.daily_shots, 0) AS daily_shots, "
        "  (SELECT COUNT(*) FROM team_members tm WHERE tm.team_id = t.id) AS roster, "
        "  (SELECT GROUP_CONCAT(u.display_name, ', ') FROM team_staff ts JOIN users u ON u.id = ts.user_id "
        "   WHERE ts.team_id = t.id) AS coaches "
        "FROM teams t WHERE t.org_id = ? ORDER BY t.name",
        (principal.org_id,),
    ).fetchall()
    return {
        "teams": [dict(r) for r in rows if principal.can_see_team(r["id"])],
        "team_scoped": principal.team_scoped,
    }


@app.get("/api/coach/teams/{team_id}/detail")
def team_detail(
    team_id: int,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """One team, drilled into: who is on it, who has a login and who has not, and what each has been doing.

    A director may open any team in the program, a coach their own teams. Anything else (another program's team, an unknown
    id, a team a coach is not on) is the same 404. Per player: where their family is in getting started (the same stages as the
    Families list), whether the parent and the athlete have an email login, and their recent activity. Logged work is
    counted apart from measured work. No team targets, no ranking.
    """
    team = store.conn.execute(
        "SELECT id, name, season, join_code FROM teams WHERE id = ? AND org_id = ?", (team_id, principal.org_id)).fetchone()
    if team is None or not principal.can_see_team(team_id):
        raise HTTPException(status_code=404, detail="no such team")
    fam = funnel_mod.funnel(store.conn, principal.org_id, team_ids=[team_id])
    ids = [a["athlete_id"] for a in fam["athletes"]]
    marks = ",".join("?" * len(ids)) or "NULL"
    today = clock.today()
    d7, d30 = (today - timedelta(days=6)).isoformat(), (today - timedelta(days=29)).isoformat()
    act = {}
    for r in store.conn.execute(
        "SELECT athlete_id, MAX(local_day(COALESCE(completed_at, submitted_at))) AS last_day, "
        "  SUM(CASE WHEN local_day(COALESCE(completed_at, submitted_at)) >= ? THEN 1 ELSE 0 END) AS s7, "
        "  SUM(CASE WHEN local_day(COALESCE(completed_at, submitted_at)) >= ? THEN 1 ELSE 0 END) AS s30, "
        "  SUM(CASE WHEN local_day(COALESCE(completed_at, submitted_at)) >= ? AND self_reported = 1 THEN 1 ELSE 0 END) AS l30 "
        f"FROM sessions WHERE status = 'counted' AND athlete_id IN ({marks}) GROUP BY athlete_id", (d7, d30, d30, *ids)):
        act[int(r["athlete_id"])] = r
    kid_login = {int(r[0]) for r in store.conn.execute(
        f"SELECT user_id FROM credentials WHERE user_id IN ({marks})", ids)}
    parent_login = {int(r[0]) for r in store.conn.execute(
        f"SELECT DISTINCT g.athlete_id FROM guardians g JOIN credentials c ON c.user_id = g.guardian_id "
        f"WHERE g.athlete_id IN ({marks})", ids)}
    players = []
    for a in fam["athletes"]:
        r = act.get(a["athlete_id"])
        stage = a["stage"]
        players.append({
            "athlete_id": a["athlete_id"], "display_name": a["display_name"], "stage": stage, "label": a["label"],
            "who": a["who"], "parent_name": a["parent_name"], "parent_email": a["parent_email"],
            "parent_signed_up": stage not in ("no_parent", "invite_unsent", "invited"),
            "athlete_signed_in": stage in ("signed_in", "training"),
            "parent_email_login": a["athlete_id"] in parent_login, "athlete_email_login": a["athlete_id"] in kid_login,
            "last_trained": r["last_day"] if r else None, "sessions_7d": int(r["s7"]) if r else 0,
            "sessions_30d": int(r["s30"]) if r else 0, "logged_30d": int(r["l30"]) if r else 0,
        })
    coaches = [{**dict(c), "has_login": bool(c["has_login"]), "has_signed_in": bool(c["has_signed_in"])} for c in store.conn.execute(
        "SELECT u.id, u.display_name, u.email, m.role, "
        "  EXISTS(SELECT 1 FROM credentials c WHERE c.user_id = u.id) AS has_login, "
        "  (u.last_seen_at IS NOT NULL) AS has_signed_in "
        "FROM team_staff ts JOIN users u ON u.id = ts.user_id "
        "JOIN memberships m ON m.user_id = u.id AND m.org_id = ? AND m.active = 1 "
        "WHERE ts.team_id = ? AND u.active = 1 ORDER BY u.display_name", (principal.org_id, team_id))]
    return {
        "team": {"id": team["id"], "name": team["name"], "season": team["season"], "join_code": team["join_code"]},
        "coaches": coaches, "players": players,
        "summary": {
            "players": len(players),
            "parent_signed_up": sum(1 for p in players if p["parent_signed_up"]),
            "athlete_signed_in": sum(1 for p in players if p["athlete_signed_in"]),
            "email_login": sum(1 for p in players if p["parent_email_login"] or p["athlete_email_login"]),
            "trained_7d": sum(1 for p in players if p["sessions_7d"]),
            "no_coach": not coaches,
        },
        "can_manage": principal.is_director, "mail_sending": fam["mail_sending"],
    }


@app.get("/api/coach/review-queue")
def review_queue(
    team_id: int | None = None,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    """Sessions held for a human decision, with the reason attached.

    A coach sees held sessions from their own teams only; a director sees the
    whole program. Either can narrow to one team.
    """
    import json as _json

    scope_ids = _one_team_scope(principal, store, team_id)
    scope = ""
    params: list[Any] = [principal.org_id]
    if scope_ids is not None:
        if not scope_ids:
            return {"sessions": []}
        marks = ",".join("?" * len(scope_ids))
        scope = f"AND u.id IN (SELECT user_id FROM team_members WHERE team_id IN ({marks})) "
        params += scope_ids
    rows = store.conn.execute(
        "SELECT s.id, s.drill_key, s.submitted_at, s.duration_ms, s.reps_total, "
        "       s.integrity_score, s.integrity_notes, s.mean_confidence, "
        "       u.display_name, u.id AS athlete_id "
        "FROM sessions s JOIN users u ON u.id = s.athlete_id "
        f"WHERE s.status = 'review' AND u.org_id = ? {scope}"
        "ORDER BY s.submitted_at DESC LIMIT 100",
        params,
    ).fetchall()

    out = []
    for r in rows:
        item = dict(r)
        try:
            item["integrity_notes"] = _json.loads(r["integrity_notes"])
        except (ValueError, TypeError):
            item["integrity_notes"] = [r["integrity_notes"]] if r["integrity_notes"] else []
        item["drill_name"] = (
            DRILLS_BY_KEY[r["drill_key"]].name if r["drill_key"] in DRILLS_BY_KEY else r["drill_key"]
        )
        out.append(item)
    return {"sessions": out}


class ReviewDecision(BaseModel):
    approve: bool


@app.post("/api/coach/review/{session_id}")
def decide_review(
    session_id: int,
    body: ReviewDecision,
    principal: Principal = Depends(_staff),
    store: Store = Depends(get_store),
) -> dict[str, Any]:
    owner = store.conn.execute(
        "SELECT u.org_id, u.id AS athlete_id FROM sessions s JOIN users u ON u.id = s.athlete_id WHERE s.id = ?",
        (session_id,),
    ).fetchone()
    if owner is None:
        raise HTTPException(status_code=404, detail="unknown session")
    if owner["org_id"] != principal.org_id:
        raise HTTPException(status_code=403, detail="session belongs to another program")
    if principal.team_ids is not None:
        mine = store.conn.execute(
            "SELECT 1 FROM team_members WHERE user_id = ? AND team_id IN (%s)"
            % ",".join("?" * len(principal.team_ids)) if principal.team_ids else "SELECT NULL WHERE 0",
            [owner["athlete_id"], *principal.team_ids] if principal.team_ids else [],
        ).fetchone()
        if mine is None:
            raise HTTPException(status_code=403, detail="that athlete is not on your teams")
    try:
        return store.review_session(session_id, body.approve, principal.id)
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ----------------------------------------------------------------------
# Static app
# ----------------------------------------------------------------------

@app.get("/uploads/{name}")
def serve_upload(name: str) -> FileResponse:
    """A program's uploaded badge. Flat names only; the directory is the
    config's at request time, so a test (or an operator moving the data
    volume) does not have to restart the process to be believed."""
    if "/" in name or "\\" in name or name.startswith(".") or not name.startswith("org-"):
        raise HTTPException(status_code=404)
    path = CONFIG.uploads_dir / name
    if not path.is_file():
        raise HTTPException(status_code=404)
    media = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "svg": "image/svg+xml"}.get(
        path.suffix.lstrip("."), "application/octet-stream")
    return FileResponse(path, media_type=media, headers={"Cache-Control": "public, max-age=300"})


if CONFIG.static_dir.is_dir():
    app.mount(
        "/app",
        StaticFiles(
            directory=CONFIG.static_dir,
            html=True,
            follow_symlink=False,
        ),
        name="app",
    )

    @app.get("/")
    def index(request: Request) -> Response:
        """The bare domain goes to /app/, where the page lives.

        Serving index.html's bytes from "/" looked the same and was not:
        every relative link in it (styles.css, api.js, the lockup) resolved
        against the root and 404ed, so whoever typed the domain got an
        unstyled page with dead buttons while /app/index.html was fine.
        A redirect keeps one true URL and any ?code= / ?invite= query.
        """
        from fastapi.responses import RedirectResponse
        q = ("?" + request.url.query) if request.url.query else ""
        return RedirectResponse("/app/index.html" + q, status_code=307)
