"""Every response carries the browser protections, and a server can switch the public route list off."""
from __future__ import annotations

import importlib
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

import offdays.api as api_module
from offdays.db import connect
from offdays.store import Store


@pytest.fixture
def client(tmp_path):
    api_module._store = Store(connect(tmp_path / "h.db"))
    yield TestClient(api_module.app)
    api_module._store = None


@pytest.mark.parametrize("path", ["/api/live", "/app/index.html", "/app/api.js", "/api/me", "/no/such/page"])
def test_every_kind_of_response_carries_them(client, path):
    r = client.get(path)
    for name, value in api_module.SECURITY_HEADERS.items():
        assert r.headers.get(name) == value, (path, name)


def test_what_they_say(client):
    h = client.get("/app/index.html").headers
    assert "max-age=31536000" in h["strict-transport-security"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "SAMEORIGIN" and "frame-ancestors 'self'" in h["content-security-policy"]
    # A sign-in link carries its code in the address. Another company's player must be told the site, not the page.
    # (Not "no-referrer": YouTube's player refuses to play when it is told nothing.)
    assert h["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "camera=(self)" in h["permissions-policy"] and "microphone=(self)" in h["permissions-policy"]


def test_the_pages_still_get_their_no_cache_headers(client):
    assert "no-store" in client.get("/app/index.html").headers["cache-control"]


def test_a_server_can_switch_the_route_list_off():
    code = ("from fastapi.testclient import TestClient; import offdays.api as a; c = TestClient(a.app); "
            "print([c.get(p).status_code for p in ('/docs', '/redoc', '/openapi.json', '/api/live')])")
    import os
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    off = subprocess.run([sys.executable, "-c", code], env={**env, "OFFDAYS_API_DOCS": "0"}, capture_output=True, text=True)
    assert off.stdout.strip().endswith("[404, 404, 404, 200]"), off.stdout + off.stderr[-600:]


def test_the_production_compose_file_switches_it_off():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "infra" / "compose.prod.yaml").read_text(encoding="utf-8")
    assert 'OFFDAYS_API_DOCS: "0"' in text
