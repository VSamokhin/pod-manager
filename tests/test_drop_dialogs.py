"""Pick dialogs for drop membership (SOA-147): an image's drops, and a drop's images."""

import re
from urllib.parse import unquote

from app.db import Drop, DropImage, GoodsType, session_factory

from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}


def _drops_of(image_id: int) -> set[str]:
    with session_factory()() as s:
        return {d.drop.name for d in s.query(DropImage).filter_by(image_id=image_id)}


def _images_in(drop_id: int) -> set[int]:
    with session_factory()() as s:
        return {d.image_id for d in s.query(DropImage).filter_by(drop_id=drop_id)}


def _give_goods(drop_id: int, image_id: int) -> None:
    with session_factory()() as s:
        item = s.query(DropImage).filter_by(drop_id=drop_id, image_id=image_id).one()
        goods = s.query(GoodsType).first() or GoodsType(name="Mug")
        item.goods = [goods]
        s.commit()


def test_image_drop_dialog_adds_and_removes_at_once(admin_client):
    img = _upload(admin_client, "dlg_drops.png")
    a, b = _new_drop(admin_client, "Dialog A"), _new_drop(admin_client, "Dialog B")

    panel = admin_client.get(f"/images/{img}/panel", headers=HX).text
    assert f'id="drops-{img}"' in panel and "Add to drop" in panel and f'id="drops-{img}-opt-{a}"' in panel
    assert "Not in any drop yet" in panel and "Edit drops" not in panel

    listed = [str(a), str(b)]
    r = admin_client.post(
        f"/images/{img}/drops", data={"drop_ids": [str(a), str(b)], "listed": listed, "view": "panel"}, headers=HX
    )
    assert r.status_code == 200 and r.headers["hx-trigger"] == "drops-changed"
    assert ">Dialog A</a>" in r.text and ">Dialog B</a>" in r.text
    assert re.search(rf'id="tile-{img}"[^>]*hx-swap-oob="true"', r.text) and "2 drops" in r.text
    assert _drops_of(img) == {"Dialog A", "Dialog B"} and "x-pick-note" not in r.headers
    assert "Edit drops" in admin_client.get(f"/images/{img}/panel", headers=HX).text

    # Unticking removes it; a drop the dialog did not list (made meanwhile) is left alone.
    c = _new_drop(admin_client, "Made meanwhile")
    admin_client.post(f"/drops/{c}/add", data={"ids": [str(img)]})
    r = admin_client.post(f"/images/{img}/drops", data={"drop_ids": [str(b)], "listed": listed}, headers=HX)
    assert "tile-" not in r.text
    assert _drops_of(img) == {"Dialog B", "Made meanwhile"}

    # Without JS the form posts and comes back with a message.
    r = admin_client.post(
        f"/images/{img}/drops",
        data={"drop_ids": [str(a), str(b), str(c)], "listed": [*listed, str(c)]},
        headers={"referer": f"http://testserver/images/{img}"},
    )
    assert r.status_code == 200 and "Drops saved." in r.text
    assert _drops_of(img) == {"Dialog A", "Dialog B", "Made meanwhile"}


def test_drop_with_goods_is_only_left_once_confirmed(admin_client):
    img = _upload(admin_client, "dlg_keep.png")
    a = _new_drop(admin_client, "Keep A")
    admin_client.post(f"/images/{img}/drops", data={"drop_ids": [str(a)], "listed": [str(a)]}, headers=HX)
    _give_goods(a, img)

    page = admin_client.get(f"/images/{img}").text
    assert re.search(rf'id="drops-{img}-opt-{a}"[^>]*data-keep="1"', page, re.S)
    r = admin_client.post(f"/images/{img}/drops", data={"listed": [str(a)]}, headers=HX)
    # Not confirmed: kept, and its row goes back to ticked in the open dialog.
    assert _drops_of(img) == {"Keep A"}
    assert unquote(r.headers["x-pick-note"]).startswith("Kept in “Keep A”")
    assert re.search(rf'id="drops-{img}-opt-{a}" hx-swap-oob="true"', r.text) and f'value="{a}" checked' in r.text
    admin_client.post(f"/images/{img}/drops", data={"listed": [str(a)], "confirmed": [str(a)]}, headers=HX)
    assert _drops_of(img) == set()


def test_new_drop_from_the_image_dialog(admin_client):
    img = _upload(admin_client, "dlg_new.png")
    assert admin_client.post(f"/images/{img}/drops", data={"q": "   ", "create": "1"}, headers=HX).status_code == 422
    r = admin_client.post(f"/images/{img}/drops", data={"q": "  Winter   Sale ", "create": "1"}, headers=HX)
    assert r.status_code == 200 and f'hx-swap-oob="afterbegin:#drops-{img}-list"' in r.text
    assert _drops_of(img) == {"Winter Sale"}
    with session_factory()() as s:
        drop = s.query(Drop).filter_by(name="Winter Sale").one()
        assert drop.state_id is not None  # starts in the default state like drops made on the Drops page
        made = drop.id
    # The same name in another case picks the existing drop instead of making a second one.
    other = _upload(admin_client, "dlg_new2.png")
    r = admin_client.post(f"/images/{other}/drops", data={"q": "winter sale", "create": "1"}, headers=HX)
    assert f'id="drops-{other}-opt-{made}" hx-swap-oob="true"' in r.text and "afterbegin" not in r.text
    with session_factory()() as s:
        assert s.query(Drop).filter(Drop.name.ilike("winter sale")).count() == 1
    assert _images_in(made) == {img, other}


def test_drop_page_image_picker(admin_client):
    a, b, c = (_upload(admin_client, f"pick_{n}.png") for n in "abc")
    drop = _new_drop(admin_client, "Picker drop")
    page = admin_client.get(f"/drops/{drop}").text
    assert f'id="drop-{drop}-images"' in page and "Find by title, file or tag" in page
    assert f'id="drop-{drop}-images-opt-{a}"' in page and 'id="drop-items"' in page

    listed = [str(a), str(b), str(c)]
    r = admin_client.post(f"/drops/{drop}/images", data={"image_ids": [str(a), str(b)], "listed": listed}, headers=HX)
    assert r.status_code == 200 and r.headers["hx-trigger"] == "drop-items-changed"
    # New rows go to the end of the list, the summary and count are refreshed out of band.
    assert 'hx-swap-oob="beforeend:#drop-items"' in r.text and r.text.count("data-item data-image") == 2
    assert 'id="drop-summary" hx-swap-oob="true"' in r.text and ">2 images</span>" in r.text
    assert _images_in(drop) == {a, b}

    with session_factory()() as s:
        item_b = s.query(DropImage).filter_by(drop_id=drop, image_id=b).one().id
    r = admin_client.post(f"/drops/{drop}/images", data={"image_ids": [str(a)], "listed": listed}, headers=HX)
    assert f'<div id="item-{item_b}" hx-swap-oob="delete"></div>' in r.text and "beforeend" not in r.text
    assert _images_in(drop) == {a}

    # An image with goods stays until the removal is confirmed.
    _give_goods(drop, a)
    r = admin_client.post(f"/drops/{drop}/images", data={"listed": listed}, headers=HX)
    assert _images_in(drop) == {a} and f'id="drop-{drop}-images-opt-{a}" hx-swap-oob="true"' in r.text
    assert "goods, notes or sample photos would be lost" in unquote(r.headers["x-pick-note"])
    admin_client.post(f"/drops/{drop}/images", data={"listed": listed, "confirmed": [str(a)]}, headers=HX)
    assert _images_in(drop) == set()

    # Without JS the picker form posts and reloads the drop page.
    r = admin_client.post(f"/drops/{drop}/images", data={"image_ids": [str(c)], "listed": listed})
    assert r.url.path == f"/drops/{drop}" and "Added 1, removed 0 image(s)." in r.text
    assert admin_client.post("/drops/99999/images", data={}, headers=HX).status_code == 404


def test_bulk_bar_adds_to_a_picked_or_new_drop(admin_client):
    a, b = _upload(admin_client, "bulk_new_a.png"), _upload(admin_client, "bulk_new_b.png")
    page = admin_client.get("/images").text
    assert 'value="add_to_new_drop"' in page and 'name="new_drop" form="bulk"' in page

    # "New drop" in the bar's dialog creates the drop and adds the selection in one submit.
    r = admin_client.post(
        "/images/bulk", data={"action": "add_to_new_drop", "new_drop": " Bulk  Fresh ", "ids": [a, b]}
    )
    assert "Created the drop “Bulk Fresh” and added 2 images." in r.text
    with session_factory()() as s:
        made = s.query(Drop).filter_by(name="Bulk Fresh").one().id
    assert r.url.path == f"/drops/{made}" and _images_in(made) == {a, b}

    # A drop row in the dialog is a submit button carrying only its drop id.
    other = _new_drop(admin_client, "Bulk Picked")
    r = admin_client.post("/images/bulk", data={"to_drop": str(other), "ids": [a]})
    assert r.url.path == f"/drops/{other}" and _images_in(other) == {a}

    # A blank new name is refused with a message instead of silently doing nothing.
    r = admin_client.post("/images/bulk", data={"action": "add_to_new_drop", "new_drop": "  ", "ids": [a]})
    assert "Type a name for the new drop." in r.text


def test_test_print_state_is_added_once_to_existing_installs():
    from app.auth import TEST_PRINT_KEY, seed
    from app.db import AppMeta, DropState

    def names(s):
        return [st.name for st in s.query(DropState).order_by(DropState.sort_order)]

    with session_factory()() as s:
        # A fresh install has it, between Future and Released (other tests add states of their own).
        order = names(s)
        assert order.index("Future") < order.index("Test print") < order.index("Released")
        # An install seeded before the state existed gets it on the next start.
        s.query(DropState).filter_by(name="Test print").delete()
        s.query(AppMeta).filter_by(key=TEST_PRINT_KEY).delete()
        s.commit()
        seed(s)
        assert "Test print" in names(s)
        # Deleted by an admin afterwards, it does not come back.
        s.query(DropState).filter_by(name="Test print").delete()
        s.commit()
        seed(s)
        assert "Test print" not in names(s)
        s.add(DropState(name="Test print", color="#d97706", sort_order=15))
        s.commit()
