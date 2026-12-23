"""Print areas are optional and belong to a drop (SOA-150)."""

import re

import pytest
from sqlalchemy import create_engine, inspect

from app import db as app_db
from app.db import Drop, DropImage, GoodsType, PrintArea, session_factory
from app.drops import parse_area

from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}


@pytest.fixture
def planned(admin_client):
    """A drop with one image to print on a mug, and the ids of the drop, image and goods."""
    img = _upload(admin_client, "area.png")
    drop = _new_drop(admin_client, "Area drop")
    admin_client.post(f"/drops/{drop}/add", data={"ids": [str(img)]})
    with session_factory()() as s:
        mug = s.query(GoodsType).filter_by(name="Area mug").first() or GoodsType(name="Area mug")
        s.query(DropImage).filter_by(drop_id=drop).one().goods = [mug]
        s.commit()
        goods = mug.id
    yield drop, img, goods
    with session_factory()() as s:
        for d in s.query(Drop).filter_by(name="Area drop"):
            s.delete(d)
        s.commit()


def _areas(drop: int) -> dict[int, tuple[float, float]]:
    with session_factory()() as s:
        return {a.goods_type_id: (a.width_mm, a.height_mm) for a in s.query(PrintArea).filter_by(drop_id=drop)}


def _set(client, drop, goods, w, h, **kw):
    return client.post(f"/drops/{drop}/areas", data={"goods_id": goods, "width_mm": w, "height_mm": h}, **kw)


def test_goods_types_have_no_print_area(admin_client):
    page = admin_client.get("/admin/goods").text
    assert "print_width_mm" not in page and "Print area (mm" not in page


def test_set_change_and_clear(admin_client, planned):
    drop, _, goods = planned
    page = admin_client.get(f"/drops/{drop}").text
    assert '<details class="card collapsible" id="print-areas">' in page  # folded away until asked for
    assert f'id="area-{goods}"' in page and _areas(drop) == {}

    r = _set(admin_client, drop, goods, "200", "85.5", headers=HX)
    assert r.text.lstrip().startswith("<form") and 'value="85.5"' in r.text and "Saved" in r.text
    assert _areas(drop) == {goods: (200, 85.5)}
    assert "Print areas saved." in _set(admin_client, drop, goods, "210", "90").text
    assert _areas(drop) == {goods: (210, 90)}
    _set(admin_client, drop, goods, "", "", headers=HX)
    assert _areas(drop) == {}
    _set(admin_client, drop, goods, "", "", headers=HX)  # clearing twice is fine


def test_bad_sizes_change_nothing(admin_client, planned):
    drop, _, goods = planned
    _set(admin_client, drop, goods, "200", "85")
    r = _set(admin_client, drop, goods, "300", "", headers=HX)
    assert "Not saved" in r.text and "Area mug" in r.text and 'value="300"' in r.text  # what was typed stays
    assert "Not saved" in _set(admin_client, drop, goods, "300", "-1").text
    assert _areas(drop) == {goods: (200, 85)}
    r = admin_client.post(f"/drops/{drop}/areas", data={"goods_id": goods, "width_mm": "1"})
    assert r.status_code == 400
    assert _set(admin_client, 9999, goods, "1", "1").status_code == 404
    _set(admin_client, drop, 9999, "1", "1")  # goods deleted meanwhile
    assert _areas(drop) == {goods: (200, 85)}


@pytest.mark.parametrize("size", [("nan", "1"), ("inf", "1"), ("0", "1"), ("1", "x"), ("1", "10001")])
def test_parse_area_refuses(size):
    with pytest.raises(ValueError, match=r".+"):
        parse_area(*size)


def test_export_offers_the_areas_of_the_images_drops(admin_client, planned):
    drop, img, goods = planned
    other = _upload(admin_client, "area_other.png")
    assert "goods-select" not in admin_client.get(f"/images/{img}/apply").text
    _set(admin_client, drop, goods, "200", "85")
    page = admin_client.get(f"/images/{img}/apply").text
    assert re.search(r'data-w="200.0" data-h="85.0">Area mug, Area drop \(200 × 85 mm\)', page)
    assert "goods-select" not in admin_client.get(f"/images/{other}/apply").text


def test_an_area_outlives_unticking_but_not_its_goods_or_drop(admin_client, planned):
    drop, img, goods = planned
    _set(admin_client, drop, goods, "200", "85")
    with session_factory()() as s:
        s.query(DropImage).filter_by(drop_id=drop).one().goods = []
        s.commit()
    assert f'id="area-{goods}"' in admin_client.get(f"/drops/{drop}").text  # still there to be cleared
    assert "goods-select" not in admin_client.get(f"/images/{img}/apply").text
    admin_client.post(f"/admin/goods/{goods}/delete")
    assert _areas(drop) == {}


def test_deleting_the_drop_deletes_its_areas(admin_client, planned):
    drop, _, goods = planned
    _set(admin_client, drop, goods, "200", "85")
    admin_client.post(f"/drops/{drop}/delete")
    assert _areas(drop) == {}


def test_existing_database_gets_the_table_and_keeps_old_sizes(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    old = create_engine(url)
    with old.begin() as c:
        c.exec_driver_sql(
            "CREATE TABLE goods_types (id INTEGER PRIMARY KEY, name VARCHAR(100) NOT NULL UNIQUE, description TEXT "
            "NOT NULL, print_width_mm FLOAT, print_height_mm FLOAT, active BOOLEAN NOT NULL)"
        )
        c.exec_driver_sql("INSERT INTO goods_types VALUES (1, 'Mug', '', 200, 85, 1)")
    monkeypatch.setattr(app_db, "engine", app_db.engine)
    monkeypatch.setattr(app_db, "SessionLocal", app_db.SessionLocal)
    engine = app_db.init_engine(url)
    assert "drop_print_areas" in inspect(engine).get_table_names()
    with app_db.session_factory()() as s:
        s.add(GoodsType(name="Cap"))
        s.commit()
        assert {g.name for g in s.query(GoodsType)} == {"Mug", "Cap"}
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT print_width_mm FROM goods_types WHERE id = 1").scalar() == 200
