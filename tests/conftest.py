"""Every test gets its own database. None of them may touch data/offdays.db.

Fourteen API fixtures used to set OFFDAYS_DB (the variable config.py reads is
OFFDAYS_DB_PATH, and CONFIG is frozen at import anyway) and never reset the
module-level store, so they all shared the developer's real database. It
went unnoticed while a failed sign-in wrote nothing; the guess throttle
writes on every failure, and the shared file started locking.

This fixture runs for every test: api._store is pointed at a fresh temp
database before, and closed after. Fixtures that build their own Store on
a tmp_path keep working; they simply replace what this set up.

health.py holds a second, module-level probe connection, opened at import
against the configured path -- the developer's real database again. /api/health
read that, so test_health passed on a machine with a seeded data/offdays.db and
failed on a clean CI runner. It is pointed at the same temp database.
"""

from __future__ import annotations

import pytest

from offdays import api as api_module
from offdays import app_push
from offdays import game_watch
from offdays import second_step
from offdays import health as health_module
from offdays.db import connect
from offdays import store as store_module
from offdays.store import Store


@pytest.fixture(autouse=True)
def _isolated_api_store(tmp_path):
    previous = api_module._store
    previous_probe = (health_module._probe_conn, health_module._db_ok)
    api_module._store = Store(connect(tmp_path / "autouse.db"))
    # Most fixtures make a program straight through POST /api/orgs. The real flow (verify the director's email first) is switched
    # on by the tests of that flow (tests/test_program_signup.py).
    previous_gate = api_module.REQUIRE_VERIFIED_SIGNUP
    api_module.REQUIRE_VERIFIED_SIGNUP = False
    health_module._probe_conn = api_module._store.conn
    health_module._db_ok = True
    # No test may reach the real push service. The tests of it pass their own sender in.
    previous_push = app_push.LIVE
    app_push.LIVE = False
    # Nor the real TV schedule. The tests of game of the week pass their own reader in.
    previous_watch = game_watch.LIVE
    game_watch.LIVE = False
    # Signing in with a password is one step in every test but the tests of the second step.
    previous_second = second_step.ENABLED
    second_step.ENABLED = False
    # Most fixtures import a roster on a program with no season dates. The rule that a roster waits for the dates
    # is switched on by its own tests (tests/test_season_first.py).
    previous_season = store_module.REQUIRE_SEASON_FOR_ROSTER
    store_module.REQUIRE_SEASON_FOR_ROSTER = False
    try:
        yield
    finally:
        api_module.REQUIRE_VERIFIED_SIGNUP = previous_gate
        app_push.LIVE = previous_push
        game_watch.LIVE = previous_watch
        second_step.ENABLED = previous_second
        store_module.REQUIRE_SEASON_FOR_ROSTER = previous_season
        health_module._probe_conn, health_module._db_ok = previous_probe
        current = api_module._store
        api_module._store = previous
        if current is not None and current is not previous:
            current.close()
