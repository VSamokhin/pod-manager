"""Edits save by themselves (SOA-158): forms marked data-autosave, driven by app.js. Without JS, Save buttons show."""

import re
from pathlib import Path

from app.db import Drop, DropImage, DropState, GoodsType, Image, Tag, session_factory

from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}
TEMPLATES = Path(__file__).resolve().parent.parent / "app" / "templates"


def _get(model, row_id):
    with session_factory()() as s:
        return s.get(model, row_id)


def _add(row):
    with session_factory()() as s:
        s.add(row)
        s.commit()
        return row.id


def test_autosave_forms_say_how_it_went_and_hide_their_save_button():
    found = 0
    for path in TEMPLATES.rglob("*.html"):
        for form in re.findall(r"<form\b[^>]*data-autosave.*?</form>", path.read_text(), re.S):
            found += 1
            assert 'class="save-status small" role="status"' in form, path.name
            assert re.search(r'<button class="[^"]*js-hide">Save', form), path.name
            # A browser that puts old values back after a reload would have them saved over newer ones.
            assert 'autocomplete="off"' in form, path.name
    assert found == 6


def test_drop_row_answers_with_the_parts_that_change(admin_client):
    img, drop = _upload(admin_client, "auto_row.png"), _new_drop(admin_client, "Auto rows")
    admin_client.post(f"/drops/{drop}/add", data={"ids": [img]})
    goods = _add(GoodsType(name="Auto cap"))
    with session_factory()() as s:
        item = s.query(DropImage).filter_by(drop_id=drop).one().id
    r = admin_client.post(f"/drops/{drop}/items/{item}", data={"goods": goods, "notes": "front"}, headers=HX)
    assert r.status_code == 200 and "<html" not in r.text
    assert 'id="drop-summary" data-live' in r.text and "1 of 1" in r.text and "Auto cap × 1" in r.text
    assert f'<div id="samples-{item}">' in r.text and "Add photos" in r.text
    assert _get(DropImage, item).notes == "front"
    r = admin_client.post(f"/drops/{drop}/items/{item}", data={"notes": "front"}, headers=HX)
    assert "0 of 1" in r.text and "Choose the goods first" in r.text
    assert "Saved “" not in admin_client.get(f"/drops/{drop}").text  # no message left over for the next page


def test_drop_details_and_image_page(admin_client):
    img, drop = _upload(admin_client, "auto_page.png"), _new_drop(admin_client, "Auto details")
    r = admin_client.post(f"/drops/{drop}", data={"name": "Auto renamed", "description": "Hello"}, headers=HX)
    assert '<h1 id="drop-title" data-live>Auto renamed' in r.text and "Drop saved." not in r.text
    assert '<p id="drop-description" data-live>Hello</p>' in r.text and _get(Drop, drop).name == "Auto renamed"

    r = admin_client.post(f"/images/{img}", data={"title": "Auto title", "outcome": "successful"}, headers=HX)
    assert '<h1 id="image-title" data-live>Auto title</h1>' in r.text and "Saved." not in r.text
    assert "Delete “Auto title”?" in r.text and _get(Image, img).outcome == "successful"


def test_admin_lists_save_rows_and_refuse_clashing_names(admin_client):
    a, b = _add(GoodsType(name="Auto one")), _add(GoodsType(name="Auto two"))
    r = admin_client.post("/admin/goods", data={"id": a, "name": "Auto 1", "active": "1"}, headers=HX)
    assert f'id="goods-{a}-delete" data-live' in r.text and "Goods type saved." not in r.text
    r = admin_client.post("/admin/goods", data={"id": b, "name": "Auto 1"}, headers=HX)
    assert r.status_code == 422 and r.text == "That name is already taken."
    assert _get(GoodsType, b).name == "Auto two"

    st = _add(DropState(name="Auto state", sort_order=99))
    r = admin_client.post("/admin/states", data={"id": st, "name": "Future", "is_default": "1"}, headers=HX)
    assert r.status_code == 422 and _get(DropState, st).name == "Auto state"
    with session_factory()() as s:
        assert s.query(DropState).filter_by(is_default=True).one().id != st  # refused as a whole
    r = admin_client.post("/admin/states", data={"id": st, "name": "Auto state 2", "sort_order": 98}, headers=HX)
    assert r.status_code == 200 and "Delete the state “Auto state 2”?" in r.text

    t, u = _add(Tag(name="auto-a", color="#111111")), _add(Tag(name="auto-b", color="#111111"))
    r = admin_client.post(f"/admin/tags/{t}", data={"name": "auto-c", "color": "#222222"}, headers=HX)
    assert r.status_code == 200 and _get(Tag, t).name == "auto-c" and "Tag saved." not in r.text
    r = admin_client.post(f"/admin/tags/{u}", data={"name": "auto-c"}, headers=HX)
    assert r.status_code == 422 and "already exists" in r.text
    assert admin_client.post(f"/admin/tags/{u}", data={"name": " , "}, headers=HX).text == "A tag needs a name."
    with session_factory()() as s:
        for model, ids in ((GoodsType, (a, b)), (DropState, (st,)), (Tag, (t, u))):
            for i in ids:
                s.delete(s.get(model, i))
        s.commit()
