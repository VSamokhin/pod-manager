"""Print areas are optional and belong to one kind of goods chosen for one image of a drop (SOA-150)."""

import re
from urllib.parse import unquote

import pytest
from sqlalchemy import create_engine, inspect

from app import db as app_db
from app.db import Drop, DropImage, GoodsType, PrintArea, session_factory
from app.drops import parse_area

from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}


class Plan:
    """A drop with two images, and the ids of two kinds of goods to print them on."""

    def __init__(self, client):
        self.client = client
        self.images = [_upload(client, f"area{i}.png") for i in (1, 2)]
        self.drop = _new_drop(client, "Area drop")
        client.post(f"/drops/{self.drop}/add", data={"ids": [str(i) for i in self.images]})
        with session_factory()() as s:
            goods = [
                s.query(GoodsType).filter_by(name=n).first() or GoodsType(name=n) for n in ("Area mug", "Area shirt")
            ]
            s.add_all(goods)
            s.commit()
            self.mug, self.shirt = (g.id for g in goods)
            by_image = {it.image_id: it.id for it in s.query(DropImage).filter_by(drop_id=self.drop)}
        self.items = [by_image[i] for i in self.images]

    def save(self, item, goods, areas=(), **kw):
        data = {
            "goods": [str(g) for g in goods],
            "area_goods": [str(g) for g, _, _ in areas],
            "width_mm": [w for _, w, _ in areas],
            "height_mm": [h for _, _, h in areas],
        }
        return self.client.post(f"/drops/{self.drop}/items/{item}", data=data, **kw)

    def areas(self, item):
        with session_factory()() as s:
            rows = s.query(PrintArea).filter_by(drop_image_id=item)
            return {a.goods_type_id: (a.width_mm, a.height_mm) for a in rows}


@pytest.fixture
def plan(admin_client):
    p = Plan(admin_client)
    yield p
    with session_factory()() as s:
        for d in s.query(Drop).filter_by(name="Area drop"):
            s.delete(d)
        s.commit()


def test_goods_types_have_no_print_area(admin_client):
    page = admin_client.get("/admin/goods").text
    assert "print_width_mm" not in page and "Print area (mm" not in page


def test_each_image_has_its_own_area_per_good(plan):
    one, two = plan.items
    assert '<details class="item-areas">' in plan.client.get(f"/drops/{plan.drop}").text  # folded until asked for
    r = plan.save(one, [plan.mug, plan.shirt], [(plan.mug, "200", "85.5"), (plan.shirt, "300", "400")])
    assert "Area mug 200 × 85.5 mm, Area shirt 300 × 400 mm" in r.text
    plan.save(two, [plan.mug], [(plan.mug, "90", "90"), (plan.shirt, "1", "")])  # not ticked, so ignored
    assert plan.areas(one) == {plan.mug: (200, 85.5), plan.shirt: (300, 400)}
    assert plan.areas(two) == {plan.mug: (90, 90)}

    plan.save(one, [plan.mug, plan.shirt], [(plan.mug, "210", "90"), (plan.shirt, "", "")])
    assert plan.areas(one) == {plan.mug: (210, 90)}
    plan.save(one, [plan.mug])  # a form without area fields leaves them alone
    assert plan.areas(one) == {plan.mug: (210, 90)}


def test_unticking_goods_drops_their_area(plan):
    one = plan.items[0]
    plan.save(one, [plan.mug], [(plan.mug, "200", "85")])
    plan.save(one, [plan.shirt], [(plan.mug, "200", "85")])
    assert plan.areas(one) == {}
    plan.save(one, [plan.mug])
    assert plan.areas(one) == {}


def test_bad_sizes_save_nothing(plan):
    one = plan.items[0]
    plan.save(one, [plan.mug], [(plan.mug, "200", "85")])
    r = plan.save(one, [plan.mug, plan.shirt], [(plan.mug, "300", ""), (plan.shirt, "1", "1")])
    assert "Not saved" in r.text and "for: Area mug." in r.text
    assert "Not saved" in plan.save(one, [plan.mug], [(plan.mug, "300", "-1")]).text
    assert plan.areas(one) == {plan.mug: (200, 85)}
    r = plan.client.post(f"/drops/{plan.drop}/items/{one}", data={"goods": plan.mug, "area_goods": plan.mug})
    assert r.status_code == 400


def test_autosave_keeps_the_stored_size_while_one_is_half_typed(plan):
    one = plan.items[0]
    plan.save(one, [plan.mug], [(plan.mug, "200", "85")])
    r = plan.save(one, [plan.mug, plan.shirt], [(plan.mug, "300", ""), (plan.shirt, "1", "2")], headers=HX)
    assert r.status_code == 200 and unquote(r.headers["x-save-note"]).endswith("for: Area mug.")
    assert plan.areas(one) == {plan.mug: (200, 85), plan.shirt: (1, 2)}
    r = plan.save(one, [plan.mug], [(plan.mug, "300", "90")], headers=HX)
    assert "x-save-note" not in r.headers and plan.areas(one) == {plan.mug: (300, 90)}


@pytest.mark.parametrize("size", [("nan", "1"), ("inf", "1"), ("0", "1"), ("1", "x"), ("1", "10001")])
def test_parse_area_refuses(size):
    with pytest.raises(ValueError, match=r".+"):
        parse_area(*size)


def test_export_offers_the_images_own_areas(plan):
    plan.save(plan.items[0], [plan.mug], [(plan.mug, "200", "85")])
    plan.save(plan.items[1], [plan.mug])
    page = plan.client.get(f"/images/{plan.images[0]}/apply").text
    assert re.search(r'data-w="200.0" data-h="85.0">Area mug, Area drop \(200 × 85 mm\)', page)
    assert "goods-select" not in plan.client.get(f"/images/{plan.images[1]}/apply").text


@pytest.mark.parametrize(
    "path", ["/admin/goods/{mug}/delete", "/drops/{drop}/items/{item}/remove", "/drops/{drop}/delete"]
)
def test_areas_go_with_their_goods_image_or_drop(plan, path):
    one = plan.items[0]
    plan.save(one, [plan.mug], [(plan.mug, "200", "85")])
    r = plan.client.post(path.format(mug=plan.mug, drop=plan.drop, item=one))
    assert r.status_code == 200 and plan.areas(one) == {}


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
    assert "drop_image_print_areas" in inspect(engine).get_table_names()
    with app_db.session_factory()() as s:
        s.add(GoodsType(name="Cap"))
        s.commit()
        assert {g.name for g in s.query(GoodsType)} == {"Mug", "Cap"}
    with engine.connect() as c:
        assert c.exec_driver_sql("SELECT print_width_mm FROM goods_types WHERE id = 1").scalar() == 200
