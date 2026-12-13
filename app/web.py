"""Shared helpers for route modules."""

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.datastructures import FormData

from . import config

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals["FONTS"] = config.FONTS
templates.env.globals["APP_VERSION"] = config.APP_VERSION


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
    return templates.TemplateResponse(
        request, name, {"user": getattr(request.state, "user", None), "messages": messages, **ctx}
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
