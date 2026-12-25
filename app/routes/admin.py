import json

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import autotag, render, tags
from ..auth import admin_user, hash_password
from ..db import Drop, DropState, GoodsType, Image, Tag, Template, TemplatePackage, User, get_db, image_tags
from ..packages import store
from ..packages.expr import PackageError
from ..packages.forms import editor, submitted
from ..packages.lifecycle import install, remember, removed, seed_packages, uninstall
from ..web import flash, form_str, is_htmx, page, redirect

router = APIRouter(prefix="/admin")
NAME_TAKEN = "That name is already taken."


def _save(request: Request, db: Session, ok_msg: str) -> bool:
    try:
        db.commit()
        if not is_htmx(request):
            flash(request, ok_msg)
        return True
    except IntegrityError:
        db.rollback()
        if not is_htmx(request):
            flash(request, NAME_TAKEN, "error")
        return False


def _refused(request: Request, message: str, url: str) -> Response:
    """Why something was not saved: next to the row for a list that saves by itself, else on the reloaded page."""
    if is_htmx(request):
        return PlainTextResponse(message, status_code=422)
    flash(request, message, "error")
    return redirect(url)


@router.get("")
def admin_home(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    counts = {
        "Images": db.scalar(select(func.count(Image.id))),
        "Drops": db.scalar(select(func.count(Drop.id))),
        "Tags": db.scalar(select(func.count(Tag.id))),
        "Templates": db.scalar(select(func.count(Template.id))),
        "Goods types": db.scalar(select(func.count(GoodsType.id))),
        "Users": db.scalar(select(func.count(User.id))),
    }
    return page(request, "admin/home.html", counts=counts)


# ------------------------------------------------------------------ drop states


@router.get("/states")
def states(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    rows = db.scalars(select(DropState).order_by(DropState.sort_order, DropState.name)).all()
    usage = dict(db.execute(select(Drop.state_id, func.count(Drop.id)).group_by(Drop.state_id)).all())
    return page(request, "admin/states.html", states=rows, usage=usage)


@router.post("/states")
def state_save(
    request: Request,
    row_id: str = Form("", alias="id"),
    name: str = Form(...),
    color: str = Form("#888888"),
    sort_order: int = Form(0),
    is_default: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    st = db.get(DropState, int(row_id)) if row_id.isdigit() else DropState()
    if st is None:
        raise HTTPException(404)
    if is_default:
        for other in db.scalars(select(DropState)).all():
            other.is_default = False
    st.is_default = bool(is_default)
    # Last, so that the query above doesn't already write a name that is taken: _save reports that.
    st.name, st.color, st.sort_order = name.strip()[:64], render._color(color, "#888888"), sort_order
    if not st.id:
        db.add(st)
    if not _save(request, db, "State saved.") and is_htmx(request):
        return PlainTextResponse(NAME_TAKEN, status_code=422)
    return redirect("/admin/states")


@router.post("/states/{state_id}/delete")
def state_delete(
    request: Request,
    state_id: int,
    move_to: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    st = db.get(DropState, state_id)
    if not st:
        raise HTTPException(404)
    target = int(move_to) if move_to.isdigit() and int(move_to) != state_id else None
    for d in db.scalars(select(Drop).where(Drop.state_id == state_id)).all():
        d.state_id = target
    db.delete(st)
    db.commit()
    flash(request, "State deleted.")
    return redirect("/admin/states")


# ------------------------------------------------------------------ tags


@router.get("/tags")
def tag_list(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    rows = db.execute(select(image_tags.c.tag_id, func.count()).group_by(image_tags.c.tag_id)).all()
    usage = {int(r[0]): int(r[1]) for r in rows}
    return page(request, "admin/tags.html", tags=tags.all_tags(db), usage=usage, rules=autotag.RULES)


@router.post("/tags/auto-apply")
def tag_auto_apply(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    added = autotag.apply_all(db)
    flash(request, f"Automatic tags applied to existing images ({added} added).")
    return redirect("/admin/tags")


@router.post("/tags")
def tag_add(
    request: Request,
    names: str = Form(...),
    color: str = Form(tags.DEFAULT_COLOR),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    added, existing = [], []
    for name in tags.split_names(names):
        if tags.find(db, name):
            existing.append(name)
        else:
            db.add(Tag(name=name, color=render._color(color, tags.DEFAULT_COLOR)))
            added.append(name)
    db.commit()
    if added:
        flash(request, f"Added {len(added)} tag(s).")
    if existing:
        flash(request, "Already on the list: " + ", ".join(existing), "error")
    return redirect("/admin/tags")


@router.post("/tags/{tag_id}")
def tag_save(
    request: Request,
    tag_id: int,
    name: str = Form(...),
    color: str = Form(tags.DEFAULT_COLOR),
    auto_rule: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    tag = db.get(Tag, tag_id)
    if not tag:
        raise HTTPException(404)
    clean = tags.clean_name(name)
    if not clean:
        return _refused(request, "A tag needs a name.", "/admin/tags")
    other = tags.find(db, clean)
    if other and other.id != tag.id:
        msg = f"“{other.name}” already exists. To merge, delete this tag and move its images there."
        return _refused(request, msg, "/admin/tags")
    tag.name, tag.color = clean, render._color(color, tags.DEFAULT_COLOR)
    autotag.assign(db, tag, auto_rule)
    db.commit()
    if not is_htmx(request):
        flash(request, "Tag saved.")
    return redirect("/admin/tags")


@router.post("/tags/{tag_id}/delete")
def tag_delete(
    request: Request,
    tag_id: int,
    move_to: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    tag = db.get(Tag, tag_id)
    if not tag:
        raise HTTPException(404)
    target = db.get(Tag, int(move_to)) if move_to.isdigit() and int(move_to) != tag_id else None
    if target:
        for img in tag.images:
            if target not in img.tags:
                img.tags.append(target)
    db.delete(tag)
    db.commit()
    flash(request, f"Tag deleted. Its images now have “{target.name}”." if target else "Tag deleted.")
    return redirect("/admin/tags")


# ------------------------------------------------------------------ goods types


@router.get("/goods")
def goods(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    rows = db.scalars(select(GoodsType).order_by(GoodsType.name)).all()
    return page(request, "admin/goods.html", goods=rows)


@router.post("/goods")
def goods_save(
    request: Request,
    row_id: str = Form("", alias="id"),
    name: str = Form(...),
    description: str = Form(""),
    active: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    g = db.get(GoodsType, int(row_id)) if row_id.isdigit() else GoodsType()
    if g is None:
        raise HTTPException(404)
    if not g.id:
        db.add(g)
    g.name, g.description = name.strip()[:100], description
    g.active = bool(active)
    if not _save(request, db, "Goods type saved.") and is_htmx(request):
        return PlainTextResponse(NAME_TAKEN, status_code=422)
    return redirect("/admin/goods")


@router.post("/goods/{goods_id}/delete")
def goods_delete(
    request: Request, goods_id: int, user: User = Depends(admin_user), db: Session = Depends(get_db)
) -> Response:
    g = db.get(GoodsType, goods_id)
    if g:
        db.delete(g)
        db.commit()
        flash(request, "Goods type deleted.")
    return redirect("/admin/goods")


# ------------------------------------------------------------------ templates


@router.get("/templates")
def templates_list(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    rows = db.scalars(select(Template).order_by(Template.name)).all()
    sample = db.scalar(select(Image).where(Image.has_preview.is_(True)).order_by(Image.id.desc()))
    return page(
        request,
        "admin/templates.html",
        templates=rows,
        sample=sample,
        packages=[
            {"row": row, "manifest": store.load(row.id), "templates": [t for t in rows if t.package_id == row.id]}
            for row in db.scalars(select(TemplatePackage).order_by(TemplatePackage.name))
        ],
        removed=sorted(removed(db)),
    )


@router.get("/templates/{tpl_id}")
def template_edit(
    request: Request,
    tpl_id: str,
    sample: int | None = None,
    package: str | None = None,
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    tpl = None if tpl_id == "new" else db.get(Template, int(tpl_id)) if tpl_id.isdigit() else None
    if tpl_id != "new" and not tpl:
        raise HTTPException(404)
    samples = db.scalars(
        select(Image)
        .where(Image.has_preview.is_(True))
        .order_by(Image.parent_id.is_not(None))
        .order_by(Image.id.desc())
        .limit(100)
    ).all()
    img = db.get(Image, sample) if sample else (samples[0] if samples else None)

    return page(request, "admin/template_edit.html", tpl=tpl, img=img, samples=samples, **editor(tpl, package))


@router.post("/templates/{tpl_id}")
async def template_save(
    request: Request, tpl_id: str, user: User = Depends(admin_user), db: Session = Depends(get_db)
) -> Response:
    form = await request.form()
    tpl = Template() if tpl_id == "new" else db.get(Template, int(tpl_id)) if tpl_id.isdigit() else None
    if tpl is None:
        raise HTTPException(404)
    if not tpl.id:
        db.add(tpl)
    tpl.name = form_str(form, "name").strip()[:100] or "Untitled template"
    tpl.description = form_str(form, "description")
    package, values = submitted(form)
    tpl.params_json = json.dumps(values)
    tpl.package_id = package["id"]
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return _refused(request, NAME_TAKEN, f"/admin/templates/{tpl_id}")
    flash(request, "Template saved.")  # app.js moves on to another page after saving, which shows this
    url = f"/admin/templates/{tpl.id}"
    return Response(status_code=204, headers={"HX-Redirect": url}) if is_htmx(request) else redirect(url)


@router.post("/templates/{tpl_id}/duplicate")
def template_duplicate(
    request: Request, tpl_id: int, user: User = Depends(admin_user), db: Session = Depends(get_db)
) -> Response:
    tpl = db.get(Template, tpl_id)
    if not tpl:
        raise HTTPException(404)
    base, n = f"{tpl.name} copy", 1
    name = base
    while db.scalar(select(Template).where(Template.name == name)):
        n += 1
        name = f"{base} {n}"
    new = Template(name=name, package_id=tpl.package_id, description=tpl.description, params_json=tpl.params_json)
    db.add(new)
    db.commit()
    flash(request, "Template duplicated.")
    return redirect(f"/admin/templates/{new.id}")


@router.post("/templates/{tpl_id}/delete")
def template_delete(
    request: Request, tpl_id: int, user: User = Depends(admin_user), db: Session = Depends(get_db)
) -> Response:
    tpl = db.get(Template, tpl_id)
    if tpl:
        db.delete(tpl)
        db.commit()
        flash(request, "Template deleted.")
    return redirect("/admin/templates")


# ------------------------------------------------------------------ users


@router.get("/users")
def users(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    rows = db.scalars(select(User).order_by(User.username)).all()
    return page(request, "admin/users.html", users=rows)


@router.post("/users")
def user_save(
    request: Request,
    row_id: str = Form("", alias="id"),
    username: str = Form(...),
    password: str = Form(""),
    role: str = Form("user"),
    is_active: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    if (password or not row_id) and len(password) < 8:
        flash(request, "Password must be at least 8 characters.", "error")
        return redirect("/admin/users")
    if row_id:
        u = db.get(User, int(row_id)) if row_id.isdigit() else None
        if u is None:
            raise HTTPException(404)
        if password:
            u.password_hash = hash_password(password)
    else:
        u = User(password_hash=hash_password(password))
        db.add(u)
    new_role = role if role in ("admin", "user") else "user"
    new_active = bool(is_active)
    if u.id == user.id and (new_role != "admin" or not new_active):
        flash(request, "You can't remove your own admin rights or deactivate yourself.", "error")
        return redirect("/admin/users")
    u.username = username.strip()[:64]
    u.role, u.is_active = new_role, new_active
    _save(request, db, "User saved.")
    return redirect("/admin/users")


@router.post("/users/{user_id}/delete")
def user_delete(
    request: Request, user_id: int, user: User = Depends(admin_user), db: Session = Depends(get_db)
) -> Response:
    if user_id == user.id:
        flash(request, "You can't delete yourself.", "error")
        return redirect("/admin/users")
    u = db.get(User, user_id)
    if u:
        db.delete(u)
        db.commit()
        flash(request, "User deleted.")
    return redirect("/admin/users")


@router.post("/packages/import")
async def import_package(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    form = await request.form()
    upload = form.get("package")
    if not upload or isinstance(upload, str):
        flash(request, "Choose a .podtpl package file to import.", "error")
        return redirect("/admin/templates")
    try:
        row = install(db, await upload.read(10 * 1024**2 + 1), "uploaded", replace=bool(form.get("replace")))
    except PackageError as error:
        flash(request, f"Package not imported: {error}", "error")
    else:
        flash(request, f"Installed {row.name} {row.version}.")
    return redirect("/admin/templates")


@router.get("/packages/{ident}/download")
def download_package(ident: str, user: User = Depends(admin_user)) -> Response:
    try:
        data = store.download(ident)
    except PackageError as error:
        raise HTTPException(404, str(error)) from error
    return Response(
        data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{ident}.podtpl"'}
    )


@router.get("/packages/{ident}/preview")
def package_preview(ident: str, user: User = Depends(admin_user)) -> Response:
    try:
        return FileResponse(store.directory(ident) / "preview.png", media_type="image/png")
    except PackageError as error:
        raise HTTPException(404, str(error)) from error


@router.post("/packages/{ident}/remove")
def remove_package(
    request: Request,
    ident: str,
    confirm: str = Form(""),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
) -> Response:
    if confirm != ident:
        raise HTTPException(400, "Confirm package removal")
    try:
        uninstall(db, ident)
    except PackageError as error:
        flash(request, f"Package not removed: {error}", "error")
    else:
        flash(request, "Package removed. Restore bundled packages brings it back.")
    return redirect("/admin/templates")


@router.post("/packages/restore")
def restore_packages(request: Request, user: User = Depends(admin_user), db: Session = Depends(get_db)) -> Response:
    remember(db, set())
    db.commit()
    seed_packages(db)
    flash(request, "Bundled packages restored.")
    return redirect("/admin/templates")
