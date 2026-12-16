"""Protection against cross-site request forgery (CSRF).

Every request that can change data (any method but GET, HEAD, OPTIONS) must
pass two checks, done by `protect`, a dependency of the whole app:

1. Where it comes from. When the browser names the page that sent it (the
   `Origin` header, else `Referer`), that origin must be the app's own:
   the scheme and host the request was made to, or one of the origins in
   `POD_TRUSTED_ORIGINS` when that is set (for example behind a reverse
   proxy that changes the Host header).
2. A per-session secret token. Pages put it in every form as the hidden
   field `csrf_token` (`csrf_field()` in templates), and in the `X-CSRF-Token`
   header of htmx and fetch requests (`hx-headers` on <body>, and the
   `csrf-token` meta tag for app.js). Tokens are compared in constant time.

A session gets its token the first time a page is rendered. Logging in or out
clears the session, so the token changes with each login.
"""

import hmac
import secrets
from urllib.parse import urlsplit

from fastapi import Request
from jinja2 import pass_context
from jinja2.runtime import Context
from markupsafe import Markup

from . import config

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
FIELD = "csrf_token"
HEADER = "X-CSRF-Token"
SESSION_KEY = "csrf"
_FORM_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")


class CSRFError(Exception):
    """A data-changing request failed the CSRF checks. `reason` is "origin" or "token"."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def token(request: Request) -> str:
    """This session's CSRF token, created on first use."""
    value = request.session.get(SESSION_KEY)
    if not isinstance(value, str) or not value:
        value = secrets.token_urlsafe(32)
        request.session[SESSION_KEY] = value
    return value


def _origin(url: str) -> str | None:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def trusted_origins(request: Request) -> frozenset[str]:
    if config.TRUSTED_ORIGINS:
        return config.TRUSTED_ORIGINS
    return frozenset({f"{request.url.scheme}://{request.url.netloc}".lower()})


def origin_ok(request: Request) -> bool:
    """False when the browser says the request came from a page outside this app."""
    origin = request.headers.get("origin")
    if origin is not None:
        # "null" (sandboxed frames, some redirects) is never one of ours.
        return origin.strip().lower() in trusted_origins(request)
    referer = request.headers.get("referer")
    source = _origin(referer) if referer else None
    # No usable header at all (non-browser clients, privacy settings): the token alone decides.
    return source is None or source in trusted_origins(request)


async def sent_token(request: Request) -> str:
    if value := request.headers.get(HEADER):
        return value
    if request.headers.get("content-type", "").lower().startswith(_FORM_TYPES):
        # FastAPI has usually parsed the form already; Starlette caches it, so this costs nothing.
        field = (await request.form()).get(FIELD)
        if isinstance(field, str):
            return field
    return ""


async def protect(request: Request) -> None:
    """App-wide dependency: rejects data-changing requests from other sites or without the session's token."""
    if request.method in SAFE_METHODS:
        return
    if not origin_ok(request):
        raise CSRFError("origin")
    expected = request.session.get(SESSION_KEY)
    sent = await sent_token(request)
    if not isinstance(expected, str) or not expected or not sent:
        raise CSRFError("token")
    if not hmac.compare_digest(sent.encode(), expected.encode()):
        raise CSRFError("token")


def _request(ctx: Context) -> Request:
    request = ctx.get("request")
    if not isinstance(request, Request):
        raise TypeError("templates that use the CSRF token need `request` in their context")
    return request


@pass_context
def csrf_token(ctx: Context) -> str:
    return token(_request(ctx))


@pass_context
def csrf_field(ctx: Context) -> Markup:
    """The hidden form field; Markup.format escapes the token."""
    return Markup('<input type="hidden" name="{}" value="{}">').format(FIELD, token(_request(ctx)))
