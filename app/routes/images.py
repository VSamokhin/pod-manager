import asyncio
import base64
import json
import re
import secrets
import threading
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import autotag, config, imaging, printfit, render, tags
from .. import drops as drop_links
from ..auth import current_user
from ..db import Drop, DropImage, Image, Tag, Template, User, get_db
from ..db import image_tags as image_tag_links
from ..drops import add_images_to_drop, image_areas
from ..packages.compose import compose
from ..packages.forms import editor, submitted
from ..packages.store import list_packages
from ..web import back, flash, form_str, is_htmx, page, redirect, templates

router = APIRouter()

OUTCOMES = ("unknown", "successful", "unsuccessful")
# Undo data lives in the signed session cookie, so only small bulk changes can be undone.
UNDO_LIMIT = 300


def get_image(db: Session, image_id: int) -> Image:
    img = db.get(Image, image_id)
    if not img:
        raise HTTPException(404, "Image not found")
    return img


def create_image(
    db: Session,
    data: bytes,
    filename: str,
    user: User | None,
    *,
    stand_in: tuple[bytes, float, float] | None = None,
    **extra: Any,
) -> Image:
    kind, mime = imaging.classify(filename)
    stored = imaging.store_original(data, filename)
    stem = re.sub(r"[_\-]+", " ", filename.rsplit(".", 1)[0]).strip()
    img = Image(
        title=extra.pop("title", None) or stem[:255],
        original_filename=filename[:255],
        stored_filename=stored,
        mime=mime,
        kind=kind,
        size_bytes=len(data),
        uploaded_by=user,
        **extra,
    )
    db.add(img)
    db.flush()
    if kind in ("raster", "vector"):
        try:
            img.width, img.height = imaging.make_derivatives(
                img.id, kind, imaging.original_path(stored), stand_in=stand_in
            )
            img.has_preview = True
        except Exception as exc:  # noqa: BLE001 - Pillow/Cairo raise many types on corrupt files; keep the file
            img.kind = "other"
            img.notes = f"Could not read image: {exc}"[:500]
    autotag.apply(db, img)
    return img


def delete_image_files(img: Image) -> None:
    for p in (imaging.original_path(img.stored_filename), imaging.thumb_path(img.id), imaging.preview_path(img.id)):
        p.unlink(missing_ok=True)


# ------------------------------------------------------------------ list / upload


@router.get("/images")
def list_images(
    request: Request,
    q: str = "",
    kind: str = "",
    flag: str = "",
    tag: str = "",
    drop: str = "",
    sort: str = "new",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    stmt = select(Image).options(
        selectinload(Image.drop_links).selectinload(DropImage.samples), selectinload(Image.tags)
    )
    if q:
        like = f"%{q}%"
        stmt = stmt.where(
            or_(
                Image.title.ilike(like),
                Image.original_filename.ilike(like),
                Image.notes.ilike(like),
                Image.tags.any(Tag.name.ilike(like)),
            )
        )
    if kind in ("raster", "vector", "other"):
        stmt = stmt.where(Image.kind == kind)
    if flag == "interesting":
        stmt = stmt.where(Image.interesting.is_(True))
    elif flag in OUTCOMES:
        stmt = stmt.where(Image.outcome == flag)
    elif flag == "renders":
        stmt = stmt.where(Image.parent_id.is_not(None))
    elif flag == "originals":
        stmt = stmt.where(Image.parent_id.is_(None))
    if tag:
        stmt = stmt.where(Image.tags.any(func.lower(Tag.name) == tag.strip().lower()))
    if drop == "none":
        stmt = stmt.where(~Image.drop_links.any())
    elif drop.isdigit():
        stmt = stmt.where(Image.drop_links.any(DropImage.drop_id == int(drop)))
    orders: dict[str, ColumnElement[Any]] = {"old": Image.id.asc(), "title": Image.title.asc(), "new": Image.id.desc()}
    order = orders.get(sort, orders["new"])
    stmt = stmt.order_by(order)
    images = db.scalars(stmt).all()
    drops = db.scalars(
        select(Drop).options(selectinload(Drop.state), selectinload(Drop.items)).order_by(Drop.id.desc())
    ).all()
    ctx: dict[str, Any] = {
        "images": images,
        "drops": drops,
        "all_tags": tags.all_tags(db),
        "f": {"q": q, "kind": kind, "flag": flag, "tag": tag, "drop": drop, "sort": sort},
    }
    if is_htmx(request) and request.headers.get("HX-Target") == "results":
        return _fragments(request, ("_results.html", ctx))
    stats = {
        "total": db.scalar(select(func.count(Image.id))) or 0,
        "interesting": db.scalar(select(func.count(Image.id)).where(Image.interesting.is_(True))) or 0,
        "no_drop": db.scalar(select(func.count(Image.id)).where(~Image.drop_links.any())) or 0,
    }
    return page(request, "images.html", stats=stats, accept=",".join(sorted(imaging.ALLOWED_EXT)), **ctx)


def _fragments(request: Request, *parts: tuple[str, dict[str, Any]], **headers: str) -> Response:
    """Render one or more partial templates into a single htmx response."""
    user = getattr(request.state, "user", None)
    html = "".join(
        templates.get_template(name).render({"request": request, "user": user, **ctx}) for name, ctx in parts
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store", **headers})


@router.post("/images/upload")
async def upload(
    request: Request,
    files: list[UploadFile] = File(...),
    tag_input: str = Form("", alias="tags"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    ok, errors = 0, []
    batch_tags, unknown = tags.resolve(db, tag_input)
    limit = config.MAX_UPLOAD_MB * 1024 * 1024
    for f in files:
        if not f.filename:
            continue
        data = await f.read()
        if len(data) > limit:
            errors.append(f"{f.filename}: larger than {config.MAX_UPLOAD_MB} MB")
            continue
        try:
            create_image(db, data, f.filename, user, tags=list(batch_tags))
            ok += 1
        except imaging.IngestError as exc:
            errors.append(f"{f.filename}: {exc}")
    db.commit()
    if ok:
        flash(request, f"Uploaded {ok} file(s).")
    if unknown:
        flash(request, tags.unknown_message(unknown), "error")
    for e in errors:
        flash(request, e, "error")
    return redirect("/images")


@router.post("/images/bulk")
def bulk(
    request: Request,
    action: str = Form(""),
    ids: list[int] = Form(default=[]),
    drop_id: str = Form(""),
    to_drop: str = Form(""),
    new_drop: str = Form(""),
    tag_id: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    images = db.scalars(select(Image).where(Image.id.in_(ids))).all() if ids else []
    if not images:
        flash(request, "Select at least one image.", "error")
        return redirect(back(request, "/images"))
    if to_drop or action in ("add_to_drop", "add_to_new_drop"):
        return _bulk_add_to_drop(
            request, db, images, to_drop or drop_id, new_drop if action == "add_to_new_drop" else None
        )
    undo: dict[str, Any] | None = None
    if action in ("add_tag", "remove_tag"):
        if not tag_id.isdigit() or not (tag := db.get(Tag, int(tag_id))):
            flash(request, "Choose a tag.", "error")
            return redirect(back(request, "/images"))
        changed = _bulk_tag(images, tag, add=action == "add_tag")
        undo = {"a": "tag", "tag": tag.id, "add": action == "add_tag", "ids": changed}
    elif action in ("interesting", "not_interesting"):
        undo = {
            "a": "star",
            "to": action == "interesting",
            "on": [i.id for i in images if i.interesting],
            "off": [i.id for i in images if not i.interesting],
        }
        for img in images:
            img.interesting = action == "interesting"
    elif action in OUTCOMES:
        prev: dict[str, list[int]] = {}
        for img in images:
            prev.setdefault(img.outcome, []).append(img.id)
            img.outcome = action
        undo = {"a": "outcome", "to": action, "prev": prev}
    elif action == "delete":
        if not user.is_admin:
            raise HTTPException(403, "Admins only")
        for img in images:
            delete_image_files(img)
            db.delete(img)
    else:
        raise HTTPException(400, "Unknown action")
    db.commit()
    _offer_undo(request, undo)
    n = len(images)
    noun = "image" if n == 1 else "images"
    flash(request, f"Deleted {n} {noun}." if action == "delete" else f"Updated {n} {noun}.")
    return redirect(back(request, "/images"))


def _bulk_add_to_drop(
    request: Request, db: Session, images: Sequence[Image], drop_id: str, new_name: str | None
) -> Response:
    """Add the selection to a drop: one picked by id, or (new_name given) one named in the bar's drop dialog,
    reusing a drop of that name in any case."""
    made = False
    if new_name is not None:
        if not (name := drop_links.clean_name(new_name)):
            flash(request, "Type a name for the new drop.", "error")
            return redirect(back(request, "/images"))
        drop, made = drop_links.find_or_create(db, name)
    elif not drop_id.isdigit() or not (found := db.get(Drop, int(drop_id))):
        flash(request, "Choose a drop.", "error")
        return redirect(back(request, "/images"))
    else:
        drop = found
    before = {it.id for it in drop.items}
    added = add_images_to_drop(db, drop, images)
    db.commit()
    new_items = [it.id for it in drop.items if it.id not in before]
    _offer_undo(request, {"a": "drop", "items": new_items} if new_items else None)
    noun = "image" if added == 1 else "images"
    if made:
        flash(request, f"Created the drop “{drop.name}” and added {added} {noun}.")
    else:
        flash(request, f"Added {added} {noun} to “{drop.name}”.")
    return redirect(f"/drops/{drop.id}")


def _offer_undo(request: Request, undo: dict[str, Any] | None) -> None:
    """Remember how to reverse the last bulk change, if it is small enough for the session cookie."""
    request.session.pop("undo", None)
    if undo is None or len(str(undo)) > UNDO_LIMIT * 8:
        return
    request.session["undo"] = {**undo, "token": secrets.token_urlsafe(8)}
    request.session["undo_offer"] = True


def _bulk_tag(images: Sequence[Image], tag: Tag, *, add: bool) -> list[int]:
    changed = []
    for img in images:
        if add and tag not in img.tags:
            img.tags.append(tag)
            changed.append(img.id)
        elif not add and tag in img.tags:
            img.tags.remove(tag)
            changed.append(img.id)
    return changed


@router.post("/images/undo")
def undo_last(
    request: Request, token: str = Form(""), user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    """Reverse the last bulk change made in this session, if the toast's token still names it.

    Images edited again since then keep their newer values, and drop items that got goods, notes or sample photos stay.
    """
    undo = request.session.get("undo")
    to = back(request, "/images")
    if not isinstance(undo, dict) or not token or undo.get("token") != token:
        flash(request, "That change can no longer be undone.", "error")
        return redirect(to)
    request.session.pop("undo", None)
    request.session.pop("undo_offer", None)
    kind, kept = undo.get("a"), 0
    if kind == "star":
        for value, key in ((True, "on"), (False, "off")):
            for img in db.scalars(select(Image).where(Image.id.in_(undo.get(key, [])))):
                if img.interesting == undo.get("to"):
                    img.interesting = value
                else:
                    kept += 1
    elif kind == "outcome":
        for outcome, ids in undo.get("prev", {}).items():
            for img in db.scalars(select(Image).where(Image.id.in_(ids))):
                if img.outcome == undo.get("to"):
                    img.outcome = outcome if outcome in OUTCOMES else "unknown"
                else:
                    kept += 1
    elif kind == "tag" and (tag := db.get(Tag, int(undo.get("tag", 0)))):
        _bulk_tag(db.scalars(select(Image).where(Image.id.in_(undo.get("ids", [])))).all(), tag, add=not undo["add"])
    elif kind == "drop":
        stmt = select(DropImage).options(selectinload(DropImage.goods)).where(DropImage.id.in_(undo.get("items", [])))
        for item in db.scalars(stmt):
            if drop_links.holds_work(item):
                kept += 1
            else:
                db.delete(item)
    db.commit()
    flash(request, "Undone." + (f" {kept} changed since then and kept their newer values." if kept else ""))
    return redirect(to)


# ------------------------------------------------------------------ quick curation from the library


def _panel_ctx(img: Image, db: Session) -> dict[str, Any]:
    return {
        "img": img,
        "all_tags": tags.all_tags(db),
        "tag_usage": tags.usage(db),
        "all_drops": _all_drops(db),
        "print_hints": printfit.suggest(img.width, img.height, img.kind),
        "min_dpi": printfit.MIN_DPI,
    }


def _all_drops(db: Session) -> Sequence[Drop]:
    return db.scalars(select(Drop).options(selectinload(Drop.state)).order_by(Drop.id.desc())).all()


@router.get("/images/{image_id}/panel")
def image_panel(
    request: Request, image_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    return _fragments(request, ("_inspector.html", _panel_ctx(get_image(db, image_id), db)))


def _quick_reply(request: Request, db: Session, img: Image, view: str) -> Response:
    if not is_htmx(request):
        return redirect(back(request, f"/images/{img.id}"))
    if view == "panel":  # inspector: new panel, plus the card in the grid out of band
        return _fragments(request, ("_inspector.html", _panel_ctx(img, db)), ("_tile.html", {"img": img, "oob": True}))
    return _fragments(request, ("_tile.html", {"img": img}), **{"HX-Trigger": json.dumps({"image-changed": img.id})})


@router.post("/images/{image_id}/star")
def image_star(
    request: Request,
    image_id: int,
    interesting: str = Form(""),
    view: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    img = get_image(db, image_id)
    img.interesting = interesting == "1"
    db.commit()
    return _quick_reply(request, db, img, view)


@router.post("/images/{image_id}/outcome")
def image_outcome(
    request: Request,
    image_id: int,
    outcome: str = Form("unknown"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    img = get_image(db, image_id)
    img.outcome = outcome if outcome in OUTCOMES else "unknown"
    db.commit()
    return _quick_reply(request, db, img, "panel")


# ------------------------------------------------------------------ detail


@router.get("/images/{image_id}")
def image_detail(
    request: Request, image_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    img = get_image(db, image_id)
    tpls = db.scalars(select(Template).order_by(Template.name)).all()
    return page(
        request,
        "image_detail.html",
        img=img,
        all_drops=_all_drops(db),
        templates=tpls,
        outcomes=OUTCOMES,
        all_tags=tags.all_tags(db),
        tag_usage=tags.usage(db),
        print_hints=printfit.suggest(img.width, img.height, img.kind),
        min_dpi=printfit.MIN_DPI,
    )


@router.post("/images/{image_id}")
def image_update(
    request: Request,
    image_id: int,
    title: str = Form(""),
    tag_input: str | None = Form(None, alias="tags"),
    notes: str = Form(""),
    interesting: str = Form(""),
    outcome: str = Form("unknown"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    img = get_image(db, image_id)
    img.title = title.strip()[:255]
    unknown: list[str] = []
    if tag_input is not None:  # the image page edits tags in its own dialog; older clients may still send them
        img.tags, unknown = tags.resolve(db, tag_input)
    img.notes = notes
    img.interesting = bool(interesting)
    img.outcome = outcome if outcome in OUTCOMES else "unknown"
    db.commit()
    if not is_htmx(request):  # saved while typing, the page says so next to the fields
        flash(request, "Saved.")
    if unknown:
        flash(request, tags.unknown_message(unknown), "error")
    return redirect(f"/images/{image_id}")


@router.post("/images/{image_id}/tags")
def image_tags(
    request: Request,
    image_id: int,
    tag_ids: list[int] = Form([]),
    q: str = Form(""),
    create: str = Form(""),
    view: str = Form("page"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Set an image's tags from the tag editor: the ticked ones, plus (admins only) a new tag typed in the search."""
    img = get_image(db, image_id)
    chosen = list(db.scalars(select(Tag).where(Tag.id.in_(tag_ids)))) if tag_ids else []
    made: Tag | None = None
    is_new = False
    if create:
        if not user.is_admin:
            raise HTTPException(403, "Only admins can add tags to the list")
        name = tags.clean_name(q)
        if not name:  # checked before anything is written, so the open editor keeps what was typed
            raise HTTPException(422, "A tag needs a name")
        made = tags.find(db, name)
        if made is None:
            made, is_new = Tag(name=name, color=tags.next_color(db)), True
            db.add(made)
        if made not in chosen:
            chosen.append(made)
    img.tags = chosen
    db.commit()
    if not is_htmx(request):
        flash(request, f"Tag “{made.name}” added." if made else "Tags saved.")
        return redirect(back(request, f"/images/{img.id}"))
    did = f"tags-{img.id}"
    parts: list[tuple[str, dict[str, Any]]] = [("_tag_chips.html", {"img": img})]
    if made:  # the new (or matched) tag goes into the open list, ticked, without re-rendering the form
        row = {"t": made, "picked": [made.id], "did": did, "oob": not is_new, "tag_usage": tags.usage(db)}
        if is_new:
            parts.append(("_tag_option_append.html", row))
        else:
            parts.append(("_tag_option.html", row))
    if view == "panel":
        parts.append(("_tile.html", {"img": img, "oob": True}))
    return _fragments(request, *parts, **{"HX-Trigger": "tags-changed"})


def _tag_list_reply(request: Request, img: Image, view: str) -> Response:
    """After a tag was renamed or deleted in the dialog: fresh chips, the grid card, and a hint to reload the grid."""
    parts: list[tuple[str, dict[str, Any]]] = [("_tag_chips.html", {"img": img})]
    if view == "panel":
        parts.append(("_tile.html", {"img": img, "oob": True}))
    return _fragments(request, *parts, **{"HX-Trigger": "tag-list-changed"})


def _admin_tag(user: User, db: Session, tag_id: int) -> Tag:
    if not user.is_admin:
        raise HTTPException(403, "Only admins can change the tag list")
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(404, "Tag not found")
    return tag


@router.post("/images/{image_id}/tags/{tag_id}/rename")
def image_tag_rename(
    request: Request,
    image_id: int,
    tag_id: int,
    name: str = Form(""),
    view: str = Form("page"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Rename a tag in place from the tag dialog (admins). Answers 409 with a message the dialog shows inline."""
    img = get_image(db, image_id)
    tag = _admin_tag(user, db, tag_id)
    clean = tags.clean_name(name)
    if problem := tags.rename_problem(db, tag, clean):
        return PlainTextResponse(problem, status_code=409)
    tag.name = clean
    try:
        db.commit()
    except IntegrityError:  # another admin took the name meanwhile
        db.rollback()
        return PlainTextResponse(f"“{clean}” already exists. To merge the two, use the tags page.", status_code=409)
    db.refresh(img)
    return _tag_list_reply(request, img, view)


@router.post("/images/{image_id}/tags/{tag_id}/delete")
def image_tag_delete(
    request: Request,
    image_id: int,
    tag_id: int,
    view: str = Form("page"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a tag from the dialog (admins), but only one no other image uses; those go to the tags page."""
    img = get_image(db, image_id)
    tag = _admin_tag(user, db, tag_id)
    # One conditional statement, so an image that gets the tag meanwhile keeps it (the delete is then refused).
    on_others = select(image_tag_links.c.tag_id).where(
        image_tag_links.c.tag_id == tag.id, image_tag_links.c.image_id != img.id
    )
    gone = db.execute(delete(Tag).where(Tag.id == tag.id, ~on_others.exists()))
    if not getattr(gone, "rowcount", 0):
        db.rollback()
        others = db.scalar(select(func.count()).select_from(on_others.subquery())) or 0
        msg = f"Used on {others} other image{'s' if others != 1 else ''}. Delete or merge it on the tags page."
        return PlainTextResponse(msg, status_code=409)
    db.commit()  # the image_tags link of this image goes with it (ON DELETE CASCADE)
    db.expire_all()
    img = get_image(db, image_id)
    return _tag_list_reply(request, img, view)


@router.post("/images/{image_id}/add-to-drop")
def image_add_to_drop(
    request: Request,
    image_id: int,
    drop_id: int = Form(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    img = get_image(db, image_id)
    drop = db.get(Drop, drop_id)
    if not drop:
        raise HTTPException(404)
    n = add_images_to_drop(db, drop, [img])
    db.commit()
    flash(request, f"Added to “{drop.name}”." if n else "Already in that drop.")
    return redirect(f"/images/{image_id}")


@router.post("/images/{image_id}/drops")
def image_drops(
    request: Request,
    image_id: int,
    drop_ids: list[int] = Form([]),
    listed: list[int] = Form([]),
    confirmed: list[int] = Form([]),
    q: str = Form(""),
    create: str = Form(""),
    view: str = Form("page"),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Set which drops an image is in from its drop dialog: the ticked ones, plus a new drop typed in the search.

    Unticking a drop where the image already has goods, notes or sample photos only removes it once the
    person confirmed it.
    """
    img = get_image(db, image_id)
    wanted = set(drop_ids)
    made: Drop | None = None
    is_new = False
    if create:
        name = drop_links.clean_name(q)
        if not name:
            raise HTTPException(422, "A drop needs a name")
        made, is_new = drop_links.find_or_create(db, name)
        wanted.add(made.id)
    kept = drop_links.sync_links(db, img.drop_links, wanted, set(listed), set(confirmed), "drop_id")
    have = {link.drop_id for link in img.drop_links}
    for drop in db.scalars(select(Drop).where(Drop.id.in_(wanted - have))):
        add_images_to_drop(db, drop, [img])
    db.commit()
    db.refresh(img)
    kept_names = "”, “".join(link.drop.name for link in kept)
    if not is_htmx(request):
        if kept:
            flash(
                request,
                f"Kept it in “{kept_names}”: it has goods, notes or sample photos there. Remove it on the drop page.",
            )
        flash(request, f"Drop “{made.name}” added." if made else "Drops saved.")
        return redirect(back(request, f"/images/{img.id}"))
    did = f"drops-{img.id}"
    all_drops = _all_drops(db)
    ctx = {"img": img, "did": did, "all_drops": all_drops}
    parts: list[tuple[str, dict[str, Any]]] = [("_drop_chips.html", ctx)]
    if made:  # the new (or matched) drop goes into the open list, ticked, without re-rendering the form
        parts.append(
            ("_drop_option_append.html" if is_new else "_drop_option.html", {**ctx, "d": made, "oob": not is_new})
        )
    parts.extend(("_drop_option.html", {**ctx, "d": link.drop, "oob": True}) for link in kept)  # ticked again
    if view == "panel":
        parts.append(("_tile.html", {"img": img, "oob": True}))
    headers = {"HX-Trigger": "drops-changed"}
    if kept:
        headers["X-Pick-Note"] = quote(
            f"Kept in “{kept_names}”: it has goods, notes or sample photos there. Untick it again to confirm."
        )
    return _fragments(request, *parts, **headers)


@router.post("/images/{image_id}/delete")
def image_delete(
    request: Request, image_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    img = get_image(db, image_id)
    delete_image_files(img)
    db.delete(img)
    db.commit()
    flash(request, "Image deleted.")
    return redirect("/images")


# ------------------------------------------------------------------ media


@router.get("/media/{image_id}/{variant}")
def media(
    image_id: int, variant: str, download: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    img = get_image(db, image_id)
    headers = {"Cache-Control": "private, max-age=86400"}
    if variant == "thumb" and img.has_preview:
        return FileResponse(imaging.thumb_path(img.id), media_type="image/webp", headers=headers)
    if variant == "preview" and img.has_preview:
        return FileResponse(imaging.preview_path(img.id), media_type="image/webp", headers=headers)
    if variant == "original":
        # Never let an uploaded SVG run scripts in our origin.
        headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
        headers["X-Content-Type-Options"] = "nosniff"
        return FileResponse(
            imaging.original_path(img.stored_filename),
            media_type=img.mime,
            filename=img.original_filename,
            content_disposition_type="attachment" if download or img.kind == "other" else "inline",
            headers=headers,
        )
    raise HTTPException(404)


# ------------------------------------------------------------------ templates applied to images


@router.get("/images/{image_id}/apply")
def apply_page(
    request: Request,
    image_id: int,
    template_id: int | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    img = get_image(db, image_id)
    if not img.has_preview:
        flash(request, "Templates can only be applied to raster or SVG images.", "error")
        return redirect(f"/images/{image_id}")
    tpls = db.scalars(select(Template).order_by(Template.name)).all()
    tpl = db.get(Template, template_id) if template_id else (tpls[0] if tpls else None)
    if not tpl:
        raise HTTPException(404, "Install a template package first")
    return page(
        request,
        "apply.html",
        img=img,
        templates=tpls,
        tpl=tpl,
        print_areas=image_areas(img),
        categories={p["id"]: p["category"] for p in list_packages()},
        **editor(tpl),
    )


PREVIEW_PX = 2000  # longest side of the rendered preview
DRAFT_PX = 1000  # the same while a setting is still being changed


def _export_options(form: Any, pkg: dict[str, Any]) -> tuple[str, str, float, float | None, int]:
    """Format, layers, bleed (mm), width (mm) and DPI from the export settings, as the download uses them."""
    fmt = form_str(form, "format", "png")
    if fmt not in ("png", "pdf", "svg"):
        raise HTTPException(400, "Unknown format")
    try:
        width_mm = float(form_str(form, "width_mm") or 0) or None
        dpi = max(36, min(1200, int(form_str(form, "dpi") or 300)))
    except ValueError:
        raise HTTPException(400, "Invalid size") from None
    layers = form_str(form, "layers") or ("print" if fmt == "png" else "both")
    if layers not in ("print", "cut", "both"):
        raise HTTPException(400, "Unknown layer selection")
    try:
        bleed = float(form_str(form, "bleed_mm") or pkg["print"]["default_bleed_mm"])
        if not 0 <= bleed <= 20:
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Invalid bleed") from None
    return fmt, layers, bleed, width_mm, dpi


def _layout(
    pkg: dict[str, Any],
    img: Image,
    params: dict[str, Any],
    href: str,
    layers: str,
    bleed: float,
    width_mm: float | None,
    dpi: int,
    draft: bool = False,
) -> Any:
    """Compose exactly as the download does; only the embedded picture differs."""
    title = img.display_title
    scale = dpi / 25.4
    if width_mm and width_mm > 0:
        # The layout's size does not depend on the embedded picture, so measure it without one.
        scale = compose(pkg, img, params, href="", title=title, layers=layers, draft=draft).width / width_mm
    return compose(
        pkg, img, params, href=href, title=title, layers=layers, bleed_mm=bleed, px_per_mm=scale, draft=draft
    )


def _preview_work(
    pkg: dict[str, Any], img: Image, values: dict[str, Any], form: Any, gone: threading.Event
) -> Response:
    draft = form_str(form, "draft") == "1"
    if gone.is_set():
        return Response(status_code=499)
    if "format" in form:
        _fmt, layers, bleed, width_mm, dpi = _export_options(form, pkg)
    else:  # the template editor has no export settings: show print and cut lines, no bleed
        layers, bleed, width_mm, dpi = "both", 0.0, None, 300
    result = _layout(pkg, img, values, imaging.preview_data_uri(img.id), layers, bleed, width_mm, dpi, draft)
    if gone.is_set():
        return Response(status_code=499)
    # Draw it with Cairo, the renderer of the download, so fonts and effects look the same as in the file.
    factor = min(1.0, (DRAFT_PX if draft else PREVIEW_PX) / max(result.width, result.height, 1))
    size = round(result.width * factor), round(result.height * factor)
    data, mime = render.screen(result.svg, *size, draft=draft)
    w, h = f"{result.width:.2f}", f"{result.height:.2f}"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f'<image width="{w}" height="{h}" href="data:{mime};base64,{base64.b64encode(data).decode()}"/></svg>'
    )
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={
            "X-Size": f"{result.width:.0f}x{result.height:.0f}",
            "X-Template-Warnings": json.dumps(result.warnings),
        },
    )


@router.post("/api/preview")
async def api_preview(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    image_id = form_str(form, "image_id")
    img = get_image(db, int(image_id) if image_id.isdigit() else 0)
    if not img.has_preview:
        raise HTTPException(400, "No preview for this file type")
    pkg, values = submitted(form)
    # The page drops a request when a newer change overtakes it: stop at the next step then instead of drawing it.
    gone = threading.Event()

    async def watch() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass
        gone.set()

    watcher = asyncio.create_task(watch())
    try:
        return await run_in_threadpool(_preview_work, pkg, img, values, form, gone)
    finally:
        watcher.cancel()


@router.post("/images/{image_id}/export")
async def export(
    request: Request, image_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    form = await request.form()
    img = get_image(db, image_id)
    pkg, params = submitted(form)
    fmt, layers, bleed, width_mm, dpi = _export_options(form, pkg)
    save = form_str(form, "action") == "save"
    tpl_id = form_str(form, "template_id")
    tpl = db.get(Template, int(tpl_id)) if tpl_id.isdigit() else None
    # Rendering a large photo takes seconds of CPU: keep it off the event loop so other pages stay responsive.
    return await run_in_threadpool(
        _export_work, request, db, user, img, pkg, params, fmt, layers, bleed, width_mm, dpi, tpl, save
    )


def _export_work(
    request: Request,
    db: Session,
    user: User,
    img: Image,
    pkg: dict[str, Any],
    params: dict[str, Any],
    fmt: str,
    layers: str,
    bleed: float,
    width_mm: float | None,
    dpi: int,
    tpl: Template | None,
    save: bool,
) -> Response:
    original = imaging.original_path(img.stored_filename)
    href = imaging.embed_data_uri(img.kind, img.mime, original, for_raster=fmt in ("png", "pdf") and not save)

    def draw(link: str) -> Any:
        return _layout(pkg, img, params, link, layers, bleed, width_mm, dpi)

    result = draw(href)
    svg, w, h = result.svg, result.width, result.height

    if save:
        name = f"{img.display_title} ({tpl.name})" if tpl else f"{img.display_title} (render)"
        # Thumbnails come from the same layout around the preview, not from the full-size render.
        light = draw(imaging.preview_data_uri(img.id)).svg if img.has_preview else svg
        # Keep px units so the render keeps its full resolution when reused.
        new = create_image(
            db,
            svg.encode(),
            re.sub(r"[^\w\-. ]", "_", img.display_title)[:80] + "-render.svg",
            user,
            stand_in=(light.encode(), w, h),
            title=name[:255],
            parent_id=img.id,
            template_id=tpl.id if tpl else None,
            tags=list(img.tags),
        )
        db.commit()
        flash(request, "Saved as a new image. It keeps a link to the original.")
        url = f"/images/{new.id}"
        # Asked for while leaving the page (app.js): the message shows wherever the person goes next.
        return Response(status_code=204, headers={"HX-Redirect": url}) if is_htmx(request) else redirect(url)

    data, mime = render.export(svg, w, h, fmt, width_mm, dpi)
    safe = re.sub(r"[^\w\-]+", "_", img.display_title).strip("_")[:60] or f"image{img.id}"
    return Response(
        data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{safe}-print.{fmt}"'}
    )
