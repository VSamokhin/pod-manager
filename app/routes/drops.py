from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import drops as drop_links
from ..auth import current_user
from ..db import Drop, DropImage, DropState, GoodsType, Image, User, get_db
from ..drops import add_images_to_drop, default_state_id
from ..web import back, flash, is_htmx, page, redirect, templates

router = APIRouter()


def get_drop(db: Session, drop_id: int) -> Drop:
    drop = db.get(Drop, drop_id)
    if not drop:
        raise HTTPException(404, "Drop not found")
    return drop


@router.get("/drops")
def list_drops(
    request: Request, state: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    states = db.scalars(select(DropState).order_by(DropState.sort_order, DropState.name)).all()
    stmt = select(Drop).options(
        selectinload(Drop.items).selectinload(DropImage.image),
        selectinload(Drop.items).selectinload(DropImage.goods),
        selectinload(Drop.state),
    )
    if state.isdigit():
        stmt = stmt.where(Drop.state_id == int(state))
    drops = db.scalars(stmt.order_by(Drop.planned_date.desc(), Drop.id.desc())).all()
    groups: list[tuple[DropState | None, list[Drop]]] = [(s, [d for d in drops if d.state_id == s.id]) for s in states]
    no_state = [d for d in drops if d.state_id is None]
    if no_state:
        groups.append((None, no_state))
    return page(request, "drops.html", groups=groups, states=states, state_filter=state)


@router.post("/drops")
def create_drop(
    request: Request,
    name: str = Form(...),
    description: str = Form(""),
    planned_date: str = Form(""),
    state_id: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    chosen = db.get(DropState, int(state_id)) if state_id.isdigit() else None
    sid = chosen.id if chosen else default_state_id(db)
    drop = Drop(
        name=name.strip()[:200] or "Untitled drop",
        description=description,
        planned_date=planned_date[:10],
        state_id=sid,
    )
    db.add(drop)
    db.commit()
    flash(request, "Drop created.")
    return redirect(f"/drops/{drop.id}")


@router.get("/drops/{drop_id}")
def drop_detail(
    request: Request, drop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    drop = get_drop(db, drop_id)
    states = db.scalars(select(DropState).order_by(DropState.sort_order, DropState.name)).all()
    goods = db.scalars(select(GoodsType).order_by(GoodsType.name)).all()
    in_drop = [it.image for it in drop.items]
    others = db.scalars(
        select(Image)
        .options(selectinload(Image.tags))
        .where(Image.id.not_in([i.id for i in in_drop]))
        .order_by(Image.interesting.desc(), Image.id.desc())
    ).all()
    return page(
        request,
        "drop_detail.html",
        drop=drop,
        states=states,
        goods=goods,
        all_images=[*in_drop, *others],
        goods_count=drop_links.goods_count(drop),
    )


@router.post("/drops/{drop_id}")
def update_drop(
    request: Request,
    drop_id: int,
    name: str = Form(...),
    description: str = Form(""),
    planned_date: str = Form(""),
    state_id: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    drop = get_drop(db, drop_id)
    drop.name = name.strip()[:200] or drop.name
    drop.description = description
    drop.planned_date = planned_date[:10]
    state = db.get(DropState, int(state_id)) if state_id.isdigit() else None
    drop.state_id = state.id if state else None
    db.commit()
    if not is_htmx(request):  # saved while typing, the page says so next to the fields
        flash(request, "Drop saved.")
    return redirect(f"/drops/{drop_id}")


@router.post("/drops/{drop_id}/state")
def set_state(
    request: Request,
    drop_id: int,
    state_id: int = Form(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    drop = get_drop(db, drop_id)
    state = db.get(DropState, state_id)
    if not state:
        raise HTTPException(404)
    drop.state_id = state.id
    db.commit()
    flash(request, f"“{drop.name}” is now {state.name}.")
    return redirect(back(request, f"/drops/{drop_id}"))


@router.post("/drops/{drop_id}/delete")
def delete_drop(
    request: Request, drop_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    if not user.is_admin:
        raise HTTPException(403, "Admins only")
    drop = get_drop(db, drop_id)
    db.delete(drop)
    db.commit()
    flash(request, "Drop deleted. Its images were kept.")
    return redirect("/drops")


@router.post("/drops/{drop_id}/add")
def add_to_drop(
    request: Request,
    drop_id: int,
    ids: list[int] = Form(default=[]),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    drop = get_drop(db, drop_id)
    images = db.scalars(select(Image).where(Image.id.in_(ids))).all() if ids else []
    n = add_images_to_drop(db, drop, images)
    db.commit()
    flash(request, f"Added {n} image(s).")
    return redirect(f"/drops/{drop_id}")


@router.post("/drops/{drop_id}/images")
def set_images(
    request: Request,
    drop_id: int,
    image_ids: list[int] = Form([]),
    listed: list[int] = Form([]),
    confirmed: list[int] = Form([]),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Set a drop's images from its image picker: the ticked ones are in, the unticked listed ones are out.

    Images with goods, notes or sample photos in this drop are only taken out once the person confirmed it in the
    picker. New images go to the end; the reply adds and removes their rows on the page without touching the others.
    """
    drop = get_drop(db, drop_id)
    wanted = set(image_ids)
    before = {it.image_id: it.id for it in drop.items}
    kept = drop_links.sync_links(db, drop.items, wanted, set(listed), set(confirmed), "image_id")
    new = db.scalars(select(Image).where(Image.id.in_(wanted - before.keys())).order_by(Image.id)).all()
    add_images_to_drop(db, drop, new)
    db.commit()
    db.refresh(drop)
    now = {it.image_id for it in drop.items}
    gone = [item_id for image_id, item_id in before.items() if image_id not in now]
    added = [it for it in drop.items if it.image_id not in before]
    if not is_htmx(request):
        if kept:
            names = "”, “".join(it.image.display_title for it in kept)
            flash(
                request,
                f"Kept “{names}”: goods, notes or sample photos would be lost. Use “Remove from drop” on its row.",
            )
        flash(request, f"Added {len(added)}, removed {len(gone)} image(s).")
        return redirect(f"/drops/{drop_id}")
    ctx = {"request": request, "user": user, "drop": drop, "oob": True}
    goods = db.scalars(select(GoodsType).order_by(GoodsType.name)).all()
    html = [
        templates.get_template("_drop_summary.html").render({**ctx, "goods_count": drop_links.goods_count(drop)}),
        templates.get_template("_drop_count.html").render(ctx),
        *(f'<div id="item-{i}" hx-swap-oob="delete"></div>' for i in gone),
    ]
    if added:
        rows = "".join(
            templates.get_template("_drop_item.html").render({**ctx, "it": it, "goods": goods}) for it in added
        )
        html.append(f'<div hx-swap-oob="beforeend:#drop-items">{rows}</div>')
    did = f"drop-{drop.id}-images"
    for it in kept:  # ticked again in the open picker
        row = {**ctx, "img": it.image, "did": did}
        html.append(templates.get_template("_image_option.html").render(row))
    headers = {"Cache-Control": "no-store", "HX-Trigger": "drop-items-changed"}
    if kept:
        names = "”, “".join(it.image.display_title for it in kept)
        headers["X-Pick-Note"] = quote(
            f"Kept “{names}”: goods, notes or sample photos would be lost. Untick it again to confirm."
        )
    return HTMLResponse("".join(html), headers=headers)


@router.post("/drops/{drop_id}/items/{item_id}")
def update_item(
    request: Request,
    drop_id: int,
    item_id: int,
    goods: list[int] = Form(default=[]),
    notes: str = Form(""),
    position: int = Form(0),
    area_goods: list[int] = Form([]),
    width_mm: list[str] = Form([]),
    height_mm: list[str] = Form([]),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Save a row of the drop page.

    The page saves by itself while the person edits (`HX-Request`). A print area that is only half typed then keeps
    its stored size and is named in X-Save-Note, and everything else in the row is saved. Without JS it is an error.
    """
    item = db.get(DropImage, item_id)
    if not item or item.drop_id != drop_id:
        raise HTTPException(404)
    chosen = list(db.scalars(select(GoodsType).where(GoodsType.id.in_(goods)))) if goods else []
    if not len(area_goods) == len(width_mm) == len(height_mm):
        raise HTTPException(400, "Incomplete print areas")
    typed = {i: (w, h) for i, w, h in zip(area_goods, width_mm, height_mm, strict=True)}
    sizes, wrong = {}, []
    for g in chosen:
        if g.id not in typed:
            continue
        try:
            sizes[g.id] = drop_links.parse_area(*typed[g.id])
        except ValueError:
            wrong.append(g.name)
    if wrong and not is_htmx(request):
        problem = f"Not saved. Enter both width and height of the print area for: {', '.join(wrong)}."
        flash(request, problem, "error")
        return redirect(f"/drops/{drop_id}#item-{item_id}")
    item.goods = chosen
    drop_links.set_areas(db, item, sizes)
    item.notes = notes
    item.position = position
    db.commit()
    if is_htmx(request):
        db.refresh(item)
        drop = item.drop
        ctx = {"request": request, "user": user, "drop": drop, "it": item, "goods_count": drop_links.goods_count(drop)}
        samples = templates.get_template("_samples.html").render(ctx)
        html = templates.get_template("_drop_summary.html").render(ctx) + f'<div id="samples-{item.id}">{samples}</div>'
        headers = {"Cache-Control": "no-store"}
        if wrong:
            headers["X-Save-Note"] = quote(f"Enter both width and height of the print area for: {', '.join(wrong)}.")
        return HTMLResponse(html, headers=headers)
    flash(request, f"Saved “{item.image.display_title}”.")
    return redirect(f"/drops/{drop_id}#item-{item_id}")


@router.post("/drops/{drop_id}/items/{item_id}/remove")
def remove_item(
    request: Request, drop_id: int, item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    item = db.get(DropImage, item_id)
    if not item or item.drop_id != drop_id:
        raise HTTPException(404)
    db.delete(item)
    db.commit()
    flash(request, "Removed from drop.")
    return redirect(f"/drops/{drop_id}")
