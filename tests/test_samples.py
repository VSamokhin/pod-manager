"""Photos of printed samples per image, goods and drop (SOA-149)."""

import io
import re

import pytest
from PIL import Image as PILImage

from app import config, samples
from app.db import Drop, DropImage, GoodsType, SamplePhoto, session_factory
from app.main import app

from .client import TestClient
from .conftest import png_bytes
from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}


def _jpeg(size: tuple[int, int] = (80, 40), orientation: int = 1) -> bytes:
    im = PILImage.new("RGB", size, (120, 60, 30))
    exif = PILImage.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def _goods(name: str) -> int:
    with session_factory()() as s:
        g = s.query(GoodsType).filter_by(name=name).first() or GoodsType(name=name)
        s.add(g)
        s.commit()
        return g.id


def _files() -> set[str]:
    return {p.name for p in config.SAMPLES_DIR.iterdir()}


class Setup:
    """An image in a drop with one kind of goods chosen."""

    def __init__(self, client: TestClient, name: str) -> None:
        self.c = client
        self.image = _upload(client, f"{name}.png")
        self.drop = _new_drop(client, f"Drop {name}")
        self.mug = _goods("Sample mug")
        client.post(f"/drops/{self.drop}/add", data={"ids": [str(self.image)]})
        with session_factory()() as s:
            self.item = s.query(DropImage).filter_by(drop_id=self.drop, image_id=self.image).one().id
        self.choose(self.mug)

    def choose(self, *goods: int):
        return self.c.post(
            f"/drops/{self.drop}/items/{self.item}", data={"goods": [str(g) for g in goods], "position": "1"}
        )

    def add(self, *files: tuple[str, bytes], goods: int | None = None, headers: dict | None = HX):
        return self.c.post(
            f"/drops/{self.drop}/items/{self.item}/samples",
            data={"goods_id": str(goods or self.mug)},
            files=[("files", (n, d, "image/jpeg")) for n, d in files],
            headers=headers,
        )

    def photos(self) -> list[int]:
        with session_factory()() as s:
            return [p.id for p in s.query(SamplePhoto).filter_by(drop_image_id=self.item).order_by(SamplePhoto.id)]


@pytest.fixture
def item(admin_client, request):
    return Setup(admin_client, request.node.name)


def test_add_show_and_delete(admin_client, item):
    before = _files()
    r = item.add(("front.jpg", _jpeg()), ("back.png", png_bytes()))
    assert r.status_code == 200
    a, b = item.photos()
    assert f'id="samples-{item.item}-{item.mug}"' in r.text and f"/samples/{a}/thumb" in r.text
    assert "<html" not in r.text  # only the group is swapped

    # On the drop page, the image page and the library panel, the last two leading to the drop.
    link = f'href="/drops/{item.drop}#item-{item.item}"'
    assert f"/samples/{b}/thumb" in admin_client.get(f"/drops/{item.drop}").text
    for url in (f"/images/{item.image}", f"/images/{item.image}/panel", f"/images/{item.image}/samples?view=panel"):
        page = admin_client.get(url).text
        assert f"/samples/{a}/thumb" in page and link in page and "Sample mug" in page
    assert "2 sample photos" in admin_client.get("/images").text

    assert admin_client.get(f"/samples/{a}/original").content == _jpeg()
    assert admin_client.get(f"/samples/{b}/original").headers["content-type"] == "image/png"
    assert admin_client.get(f"/samples/{a}/other").status_code == 404

    r = admin_client.post(f"/samples/{a}/delete", headers=HX)
    assert f"/samples/{a}/" not in r.text and f"/samples/{b}/thumb" in r.text
    assert admin_client.get(f"/samples/{a}/thumb").status_code == 404
    admin_client.post(f"/samples/{b}/delete")
    assert _files() == before


def test_thumbnail_is_upright(admin_client, item):
    item.add(("phone.jpg", _jpeg((80, 40), orientation=6)))
    thumb = PILImage.open(io.BytesIO(admin_client.get(f"/samples/{item.photos()[0]}/thumb").content))
    assert thumb.size == (40, 80)


def test_unusable_files_are_named_and_the_rest_is_kept(item, monkeypatch):
    r = item.add(("notes.jpg", b"not a photo"), ("ok.jpg", _jpeg()))
    assert "notes.jpg: not a readable JPG, PNG or WebP photo." in r.text and len(item.photos()) == 1
    r = item.add(("evil.jpg", b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>"))
    assert "evil.jpg: not a readable" in r.text
    monkeypatch.setattr(config, "MAX_UPLOAD_MB", 0)
    assert "big.jpg: larger than 0 MB." in item.add(("big.jpg", _jpeg())).text
    assert len(item.photos()) == 1


def test_only_for_chosen_goods(admin_client, item):
    shirt = _goods("Sample shirt")
    r = item.add(("a.jpg", _jpeg()), goods=shirt)
    assert item.photos() == [] and "Sample shirt is no longer chosen" in r.text  # says why, even with no group left
    r = item.add(("a.jpg", _jpeg()), goods=shirt, headers=None)
    assert "Sample shirt is no longer chosen" in r.text
    assert item.add(("a.jpg", _jpeg()), goods=999999).status_code == 404
    assert (
        admin_client.post(
            f"/drops/0/items/{item.item}/samples",
            data={"goods_id": "1"},
            files=[("files", ("a.jpg", _jpeg(), "image/jpeg"))],
        ).status_code
        == 404
    )

    # Saving the row brings the photo group along; goods taken off again keep their photos, without the add tile.
    assert f'id="samples-{item.item}-{shirt}"' in item.choose(item.mug, shirt).text
    item.add(("a.jpg", _jpeg()), goods=shirt)
    page = item.choose(item.mug).text
    assert "no longer chosen for this drop" in page and f'id="sample-file-{item.item}-{shirt}"' not in page
    # Once the last photo of such goods is gone, so is its group.
    assert admin_client.post(f"/samples/{item.photos()[0]}/delete", headers=HX).text == ""
    assert "Choose the goods and save first" in item.choose().text


def test_last_photo_of_unchosen_goods_leaves_the_hint(admin_client, item):
    item.add(("a.jpg", _jpeg()))
    item.choose()
    assert (
        "Choose the goods and save first" in admin_client.post(f"/samples/{item.photos()[0]}/delete", headers=HX).text
    )


def test_a_replacement_never_gets_the_url_of_a_deleted_photo(admin_client, item):
    assert "1 photo added" in item.add(("bad.jpg", _jpeg())).text
    old = item.photos()[0]
    admin_client.post(f"/samples/{old}/delete", headers=HX)
    item.add(("good.jpg", _jpeg()))
    assert item.photos() != [old]


def test_photos_count_as_work_in_the_dialogs(admin_client, item):
    item.add(("a.jpg", _jpeg()))
    item.choose()  # no goods or notes left, only the photo
    listed = {"listed": [str(item.drop)]}
    page = admin_client.get(f"/images/{item.image}").text
    assert re.search(rf'id="drops-{item.image}-opt-{item.drop}"[^>]*data-keep="1"', page, re.S)
    admin_client.post(f"/images/{item.image}/drops", data=listed, headers=HX)
    assert len(item.photos()) == 1
    admin_client.post(f"/images/{item.image}/drops", data={**listed, "confirmed": [str(item.drop)]}, headers=HX)
    assert item.photos() == []


@pytest.mark.parametrize("what", ["item", "drop", "image"])
def test_files_go_with_their_owner(admin_client, item, what):
    before = _files()
    item.add(("a.jpg", _jpeg()))
    assert len(_files() - before) == 2
    url = {
        "item": f"/drops/{item.drop}/items/{item.item}/remove",
        "drop": f"/drops/{item.drop}/delete",
        "image": f"/images/{item.image}/delete",
    }[what]
    assert admin_client.post(url).status_code == 200
    assert _files() == before and item.photos() == []


def test_files_stay_when_the_delete_is_rolled_back(item):
    item.add(("a.jpg", _jpeg()))
    files = _files()
    with session_factory()() as s:
        s.delete(s.get(Drop, item.drop))
        s.flush()
        s.rollback()
        s.commit()
    assert _files() == files


def test_deleted_goods_type_keeps_the_photos(admin_client, item):
    cap = _goods("Sample cap")
    item.choose(cap)
    item.add(("a.jpg", _jpeg()), goods=cap)
    admin_client.post(f"/admin/goods/{cap}/delete")
    for url in (f"/drops/{item.drop}", f"/images/{item.image}", f"/images/{item.image}/panel"):
        page = admin_client.get(url).text
        assert "Deleted goods type" in page and f"/samples/{item.photos()[0]}/thumb" in page


def test_without_javascript_and_logged_out(item):
    r = item.add(("a.jpg", _jpeg()), headers={"referer": f"http://testserver/images/{item.image}"})
    assert r.url.path == f"/images/{item.image}" and "Added 1 sample photo." in r.text
    with TestClient(app) as anonymous:
        assert anonymous.get(f"/samples/{item.photos()[0]}/original").url.path == "/login"


def test_unknown_image_has_no_samples(admin_client):
    assert admin_client.get("/images/999999/samples").status_code == 404


def test_groups_list_chosen_goods_first():
    mug, cap = GoodsType(name="Mug"), GoodsType(name="Cap")
    link = DropImage(goods=[mug], samples=[SamplePhoto(goods=cap)])
    assert [g.name for g, _ in samples.groups(link)] == ["Mug", "Cap"]
