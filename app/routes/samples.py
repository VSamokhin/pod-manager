"""Sample photos: adding them to an image of a drop, showing and deleting them."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from .. import config, samples
from ..auth import current_user
from ..db import DropImage, GoodsType, Image, SamplePhoto, User, get_db
from ..web import back, flash, fragment, is_htmx, redirect, templates

router = APIRouter()
templates.env.globals["sample_groups"] = samples.groups


def _group(request: Request, item: DropImage, goods: GoodsType | None, problems: list[str] | None = None) -> Response:
    """The photos of one kind of goods, or nothing when it has none left and is not chosen for the drop."""
    for g, photos in samples.groups(item):
        if g is goods:
            return fragment(request, "_sample_group.html", it=item, g=g, photos=photos, problems=problems)
    return Response("", media_type="text/html")


@router.post("/drops/{drop_id}/items/{item_id}/samples")
def add_samples(
    request: Request,
    drop_id: int,
    item_id: int,
    goods_id: int = Form(...),
    files: list[UploadFile] = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    item = db.get(DropImage, item_id)
    goods = db.get(GoodsType, goods_id)
    if not item or item.drop_id != drop_id or not goods:
        raise HTTPException(404)
    problems: list[str] = []
    added = 0
    if goods not in item.goods:
        problems.append(f"{goods.name} is no longer chosen for this image, so nothing was added.")
        files = []
    for f in files:
        if not f.filename:
            continue
        if (f.size or 0) > config.MAX_UPLOAD_MB * 1024 * 1024:
            problems.append(f"{f.filename}: larger than {config.MAX_UPLOAD_MB} MB.")
            continue
        try:
            samples.add(db, item, goods, f.file, f.filename, user)
            added += 1
        except samples.SampleError as exc:
            problems.append(str(exc))
    db.commit()
    if is_htmx(request):
        return _group(request, item, goods, problems)
    if added:
        flash(request, f"Added {added} sample photo{'s' if added != 1 else ''}.")
    for p in problems:
        flash(request, p, "error")
    return redirect(back(request, f"/drops/{drop_id}"))


def _photo(db: Session, photo_id: int) -> SamplePhoto:
    photo = db.get(SamplePhoto, photo_id)
    if not photo:
        raise HTTPException(404, "Sample photo not found")
    return photo


@router.post("/samples/{photo_id}/delete")
def delete_sample(
    request: Request, photo_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    photo = _photo(db, photo_id)
    item, goods = photo.item, photo.goods
    item.samples.remove(photo)
    db.commit()
    if is_htmx(request):
        return _group(request, item, goods)
    flash(request, "Sample photo deleted.")
    return redirect(back(request, f"/drops/{item.drop_id}"))


@router.get("/samples/{photo_id}/{variant}")
def sample_file(
    photo_id: int, variant: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> Response:
    photo = _photo(db, photo_id)
    headers = {"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}
    if variant == "thumb":
        return FileResponse(samples.thumb_path(photo.stored_filename), media_type="image/webp", headers=headers)
    if variant == "original":
        return FileResponse(samples.original_path(photo.stored_filename), media_type=photo.mime, headers=headers)
    raise HTTPException(404)


@router.get("/images/{image_id}/samples")
def image_samples(
    request: Request,
    image_id: int,
    view: str = "page",
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> Response:
    """An image's sample photos, reloaded on its page and in the library panel when its drops change."""
    img = db.get(Image, image_id)
    if not img:
        raise HTTPException(404, "Image not found")
    return fragment(request, "_panel_samples.html" if view == "panel" else "_image_samples.html", img=img)
