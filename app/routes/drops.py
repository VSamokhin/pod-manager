from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import drops as drop_links
from ..auth import current_user
from ..db import Drop, DropImage, DropState, GoodsType, Image, PrintArea, User, get_db
from ..drops import add_images_to_drop, default_state_id
from ..web import back, flash, fragment, is_htmx, page, redirect, templates

router = APIRouter()


def get_drop(db: Session, drop_id: int) -> Drop:
    drop = db.get(Drop, drop_id)
    if not drop:
        raise HTTPException(404, "Drop not found")
    return drop


def _area_rows(drop: Drop) -> list[tuple[GoodsType, str, str]]:
    """Goods with their print area as the form shows it: empty fields when none is set."""
    return [
        (g, f"{a.width_mm:g}" if a else "", f"{a.height_mm:g}" if a else "") for g, a in drop_links.goods_areas(drop)
    ]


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
        area_rows=_area_rows(drop),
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


@router.post("/drops/{drop_id}/areas")
def set_print_areas(
    request: Request,
    drop_id: int,
    goods_id: list[int] = Form([]),
    width_mm: list[str] = Form([]),
    height_mm: list[str] = Form([]),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Set the print areas of a drop's goods; empty fields clear one. Goods the form did not list are left alone."""
    drop = get_drop(db, drop_id)
    if not len(goods_id) == len(width_mm) == len(height_mm):
        raise HTTPException(400, "Incomplete print areas")
    known = {g.id: g for g in db.scalars(select(GoodsType).where(GoodsType.id.in_(goods_id)))}
    sent = {i: (w, h) for i, w, h in zip(goods_id, width_mm, height_mm, strict=True) if i in known}
    sizes: dict[int, tuple[float, float] | None] = {}
    wrong = []
    for i, (w, h) in sent.items():
        try:
            sizes[i] = drop_links.parse_area(w, h)
        except ValueError:
            wrong.append(known[i].name)
    problem = f"Not saved. Enter both width and height in mm for: {', '.join(wrong)}." if wrong else ""
    if not wrong:
        current = {a.goods_type_id: a for a in drop.print_areas}
        for i, size in sizes.items():
            area = current.get(i)
            if size is None:
                if area:
                    drop.print_areas.remove(area)
            elif area:
                area.width_mm, area.height_mm = size
            else:
                drop.print_areas.append(PrintArea(goods=known[i], width_mm=size[0], height_mm=size[1]))
        db.commit()
    if is_htmx(request):
        rows = _area_rows(drop)
        if wrong:  # keep what was typed
            rows = [(g, *sent.get(g.id, (w, h))) for g, w, h in rows]
        return fragment(request, "_print_areas.html", drop=drop, area_rows=rows, problem=problem, saved=not wrong)
    flash(request, problem or "Print areas saved.", "error" if wrong else "ok")
    return redirect(f"/drops/{drop_id}")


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
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    item = db.get(DropImage, item_id)
    if not item or item.drop_id != drop_id:
        raise HTTPException(404)
    item.goods = list(db.scalars(select(GoodsType).where(GoodsType.id.in_(goods)))) if goods else []
    item.notes = notes
    item.position = position
    db.commit()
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
