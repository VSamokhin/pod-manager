"""Shared helpers for route modules."""

import hashlib
import re
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.datastructures import FormData

from . import config, csrf

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals["FONTS"] = config.FONTS
templates.env.globals["APP_VERSION"] = config.APP_VERSION
STATIC_DIR = Path(__file__).parent / "static"


@cache
def static_url(name: str) -> str:
    """URL of a file in app/static with a content hash, so browsers never keep an old copy after a deploy."""
    digest = hashlib.sha256((STATIC_DIR / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


templates.env.globals["static_url"] = static_url
templates.env.globals["csrf_token"] = csrf.csrf_token
templates.env.globals["csrf_field"] = csrf.csrf_field


def required_label(text: str) -> Markup:
    """Label text with the asterisk for a mandatory field, for forms that have more than one field.

    The asterisk is hidden from screen readers: the input's `required` attribute already tells them.
    """
    return Markup('<span>{} <span class="req" title="Required" aria-hidden="true">*</span></span>').format(text)


templates.env.globals["required_label"] = required_label

REPO_URL = "https://github.com/VSamokhin/pod-manager"
_SEMVER = re.compile(r"v?(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")
_PREVIEW = re.compile(r"preview (?P<branch>\S+)@(?P<sha>[0-9a-f]{7,40})")


def version_info(raw: str) -> dict[str, str | None]:
    """How the running build names itself in the UI: short label, tooltip, link.

    Release images carry the release version ("0.1.0"), preview images
    "preview <branch>@<sha7>", local runs "dev".
    """
    raw = (raw or "dev").strip()
    if m := _SEMVER.fullmatch(raw):
        tag = f"v{m.group(1)}"
        return {
            "label": tag,
            "title": f"POD Manager {tag}",
            "link_label": f"{tag} release notes",
            "url": f"{REPO_URL}/releases/tag/{tag}",
        }
    if m := _PREVIEW.fullmatch(raw):
        sha = m["sha"][:7]
        return {
            "label": f"preview {sha}",
            "title": f"Preview build of {m['branch']} at {sha}",
            "link_label": f"Preview {sha} commit",
            "url": f"{REPO_URL}/commit/{m['sha']}",
        }
    return {"label": raw, "title": f"POD Manager {raw} build", "link_label": None, "url": None}


templates.env.filters["version_info"] = version_info


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append([kind, message])


def form_str(form: FormData, key: str, default: str = "") -> str:
    """A text field from a parsed form (uploads and missing keys give `default`)."""
    value = form.get(key)
    return value if isinstance(value, str) else default


def page(request: Request, name: str, **ctx: Any) -> Response:
    messages = request.session.pop("flash", [])
    undo = request.session.get("undo")
    undo_offer = bool(request.session.pop("undo_offer", False)) and isinstance(undo, dict)
    token = undo.get("token", "") if undo_offer and isinstance(undo, dict) else ""
    ctx = {"undo_offer": undo_offer, "undo_token": token, **ctx}
    # no-store: pages show private data and carry the session's CSRF token, so never keep them in a cache.
    return templates.TemplateResponse(
        request,
        name,
        {"user": getattr(request.state, "user", None), "messages": messages, **ctx},
        headers={"Cache-Control": "no-store"},
    )


def is_htmx(request: Request) -> bool:
    """True for requests htmx sends to update part of a page (as opposed to full navigations)."""
    return request.headers.get("HX-Request") == "true" and request.headers.get("HX-Boosted") != "true"


def fragment(request: Request, name: str, **ctx: Any) -> Response:
    """Render a partial template for htmx without consuming flash messages."""
    return templates.TemplateResponse(
        request, name, {"user": getattr(request.state, "user", None), **ctx}, headers={"Cache-Control": "no-store"}
    )


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def back(request: Request, default: str) -> str:
    """The page a form was posted from, as a local path; anything else falls back to `default`."""
    ref = urlsplit(request.headers.get("referer", ""))
    if ref.netloc and ref.netloc != request.url.netloc:
        return default
    path = ref.path or ""
    if not path.startswith("/") or path.startswith("//"):
        return default
    return path + (f"?{ref.query}" if ref.query else "")


def csrf_rejected(request: Request, exc: csrf.CSRFError) -> Response:
    """What a request that failed the CSRF checks gets back. Nothing was changed."""
    if exc.reason == "token" and not request.session.get("uid"):
        # A form from before a logout or an expired session: just log in again.
        if request.url.path == "/login":
            flash(request, "The login page was out of date. Please try again.", "error")
        return redirect("/login")
    message = (
        "This request came from another website, so it was blocked."
        if exc.reason == "origin"
        else "This page was out of date, so nothing was saved. Reload it and try again."
    )
    if is_htmx(request) or "text/html" not in request.headers.get("accept", ""):
        return PlainTextResponse(message, status_code=403, headers={"Cache-Control": "no-store"})
    ctx: dict[str, Any] = {
        "user": None,
        "messages": [],
        "title": "Not saved",
        "message": message,
        "back": back(request, "/images"),
    }
    return templates.TemplateResponse(
        request, "error.html", ctx, status_code=403, headers={"Cache-Control": "no-store"}
    )
