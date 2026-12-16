"""CSRF protection (SOA-145): every data-changing route checks the request's origin and the session's token."""

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from starlette.requests import Request

from app import config, csrf
from app.main import app
from app.web import back

from .client import TestClient
from .conftest import login

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
TEMPLATES = Path(__file__).parent.parent / "app" / "templates"


def _api_routes(routes: list[Any], prefix: str = "") -> list[tuple[str, APIRoute]]:
    """Every APIRoute with its full path, also inside included routers (FastAPI >= 0.16x keeps those nested)."""
    found: list[tuple[str, APIRoute]] = []
    for route in routes:
        if isinstance(route, APIRoute):
            found.append((prefix + route.path, route))
        elif (sub := getattr(route, "original_router", None)) is not None:
            found += _api_routes(sub.routes, prefix + getattr(route.include_context, "prefix", ""))
    return found


def _unsafe_routes() -> list[tuple[str, str]]:
    return [
        (method, re.sub(r"\{[^}]+\}", "1", path))
        for path, route in _api_routes(app.routes)
        for method in sorted(route.methods & UNSAFE)
    ]


ROUTES = _unsafe_routes()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        login(c)
        yield c


def test_route_walk_finds_the_app_routes():
    paths = {p for _, p in ROUTES}
    assert len(ROUTES) >= 30
    assert {"/login", "/logout", "/images/upload", "/images/1/tags", "/images/1/tags/1/rename", "/admin/users"} <= paths


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_every_unsafe_route_rejects_forged_requests(client, method, path):
    token = client.csrf_token()
    forged = [
        {csrf.HEADER: ""},  # no token
        {csrf.HEADER: "not-the-token"},  # wrong token
        {csrf.HEADER: token, "Origin": "https://evil.example"},  # right token, other site
        {csrf.HEADER: token, "Origin": "http://testserver.evil.example"},
        {csrf.HEADER: token, "Origin": "null"},
        {csrf.HEADER: token, "Referer": "https://evil.example/page"},  # no Origin: Referer decides
    ]
    for headers in forged:
        r = client.request(method, path, headers=headers, data={"csrf_token": "nope"}, follow_redirects=False)
        assert r.status_code == 403, (method, path, headers, r.status_code)
    assert client.get("/healthz").status_code == 200  # still logged in, nothing broke


def test_token_in_form_field_or_header_and_own_origin_pass(client):
    token = client.csrf_token()
    r = client.post(
        "/admin/states",
        data={"name": "CSRF form", "color": "#123456", csrf.FIELD: token},
        headers={csrf.HEADER: "", "Origin": "http://testserver"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    r = client.post(
        "/admin/states",
        data={"name": "CSRF header", "color": "#123456"},
        headers={"Referer": "http://testserver/admin/states"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert "CSRF form" in client.get("/admin/states").text


def test_multipart_upload_with_token_field(client):
    from .conftest import png_bytes

    r = client.post(
        "/images/upload",
        files=[("files", ("csrf.png", png_bytes(), "image/png"))],
        data={csrf.FIELD: client.csrf_token()},
        headers={csrf.HEADER: ""},
        follow_redirects=False,
    )
    assert r.status_code == 303


def test_configured_trusted_origins(client, monkeypatch):
    monkeypatch.setattr(config, "TRUSTED_ORIGINS", config.parse_origins(" https://POD.example.com/ ,http://nas:8380"))
    ok = {"Origin": "https://pod.example.com"}
    assert client.post("/images/1/star", data={"interesting": "1"}, headers=ok).status_code != 403
    for bad in ("http://testserver", "http://pod.example.com", "https://pod.example.com:8443"):
        r = client.post("/images/1/star", data={"interesting": "1"}, headers={"Origin": bad})
        assert r.status_code == 403, bad


def test_messages_for_browsers_and_htmx(client):
    r = client.post("/drops", data={"name": "x"}, headers={csrf.HEADER: "bad", "Accept": "text/html"})
    assert r.status_code == 403 and "out of date" in r.text and "<html" in r.text
    assert r.headers["cache-control"] == "no-store"
    r = client.post("/drops", data={"name": "x"}, headers={"Origin": "https://evil.example", "HX-Request": "true"})
    assert r.status_code == 403 and r.text == "This request came from another website, so it was blocked."


def test_logged_out_forms_go_to_login_and_token_changes_on_login():
    with TestClient(app) as c:
        before = c.csrf_token()
        # A stale login form (e.g. from before a logout) leads back to a fresh login page.
        r = c.post("/login", data={"username": "admin", "password": "x"}, headers={csrf.HEADER: "old"})
        assert r.url.path == "/login" and "out of date" in r.text
        # Other forms from a logged-out session: log in again, nothing is done.
        r = c.post("/drops", data={"name": "x"}, headers={csrf.HEADER: "old"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        login(c)
        assert c.csrf_token() != before
        # The token is part of the signed session cookie and not readable from another session.
        with TestClient(app) as other:
            assert other.csrf_token() != c.csrf_token()


def test_every_post_form_in_the_templates_carries_the_token():
    for path in TEMPLATES.rglob("*.html"):
        for m in re.finditer(r"<form\b[^>]*>", path.read_text()):
            if re.search(r'method="post"', m.group(0), re.I):
                rest = path.read_text()[m.end() :]
                assert rest.startswith("{{ csrf_field() }}"), f"{path.name}: {m.group(0)[:80]}"


def test_pages_carry_token_and_are_not_cached(client):
    r = client.get("/images")
    token = client.csrf_token()
    assert r.headers["cache-control"] == "no-store"
    assert f'<meta name="csrf-token" content="{token}">' in r.text
    assert f'hx-headers=\'{{"X-CSRF-Token": "{token}"}}\'' in r.text
    assert f'name="csrf_token" value="{token}"' in r.text


def _request(referer: str | None) -> Request:
    headers = [(b"host", b"testserver")]
    if referer is not None:
        headers.append((b"referer", referer.encode()))
    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers, "scheme": "http", "query_string": b""}
    return Request(scope)


@pytest.mark.parametrize(
    ("referer", "expected"),
    [
        (None, "/images"),
        ("http://testserver/drops/3?x=1", "/drops/3?x=1"),
        ("/admin/tags", "/admin/tags"),
        ("https://evil.example/x", "/images"),
        ("http://testserver//evil.example/x", "/images"),
        ("javascript:alert(1)", "/images"),
        ("relative/path", "/images"),
    ],
)
def test_back_only_returns_local_paths(referer, expected):
    assert back(_request(referer), "/images") == expected
