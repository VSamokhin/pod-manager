"""The managed tag list: admin CRUD, picking tags on images, bulk tagging, filters and the legacy migration."""

import re

from app import db as dbmod
from app import tags
from app.db import Image, Tag
from app.main import app
from tests.client import TestClient

from .conftest import login, png_bytes


def _upload(client: TestClient, name: str, tag_text: str = "") -> tuple[int, str]:
    r = client.post("/images/upload", files=[("files", (name, png_bytes(), "image/png"))], data={"tags": tag_text})
    assert r.status_code == 200
    return int(re.findall(r'name="ids" value="(\d+)"', r.text)[0]), r.text


def _tag_id(client: TestClient, name: str) -> int:
    page = client.get("/admin/tags").text
    m = re.search(
        rf'action="/admin/tags/(\d+)" class="row wrap"[^>]*>(?:<input type="hidden" name="csrf_token"[^>]*>)?\s*'
        rf'<label>.*?Name .*?<input name="name" value="{re.escape(name)}"',
        page,
    )
    assert m, f"tag {name} not listed"
    return int(m.group(1))


def _tags_on(html: str) -> set[str]:
    """Tags ticked in the image page's tag editor."""
    assert 'class="tagdrop"' in html, "no tag editor"
    ticked = r'name="tag_ids" value="\d+" checked>.*?<span class="tagdrop-name">([^<]+)<'
    return set(re.findall(ticked, html, re.S))


def test_name_parsing():
    assert tags.clean_name("  Retro   look  ") == "Retro look"
    assert tags.split_names("cats, Cats,\nsummer ,, ") == ["cats", "summer"]
    assert len(tags.clean_name("x" * 100)) == tags.MAX_LEN


def test_admin_manages_tag_list(admin_client):
    r = admin_client.post("/admin/tags", data={"names": "Cats\nSummer, retro", "color": "#ff0000"})
    assert "Added 3 tag(s)" in r.text
    r = admin_client.post("/admin/tags", data={"names": "cats, Winter"})
    assert "Added 1 tag(s)" in r.text and "Already on the list: cats" in r.text
    cats, winter = _tag_id(admin_client, "Cats"), _tag_id(admin_client, "Winter")
    assert "Tag saved" in admin_client.post(f"/admin/tags/{winter}", data={"name": "Wintertime", "color": "#00f"}).text
    r = admin_client.post(f"/admin/tags/{winter}", data={"name": "CATS"})
    assert "already exists" in r.text
    assert "needs a name" in admin_client.post(f"/admin/tags/{winter}", data={"name": " , "}).text
    assert admin_client.post("/admin/tags/9999", data={"name": "x"}).status_code == 404
    assert admin_client.post("/admin/tags/9999/delete").status_code == 404
    assert "Tag deleted." in admin_client.post(f"/admin/tags/{winter}/delete").text
    assert "Wintertime" not in admin_client.get("/admin/tags").text
    assert cats
    assert "Tags" in admin_client.get("/admin").text


def test_images_only_take_listed_tags(admin_client):
    admin_client.post("/admin/tags", data={"names": "space, neon"})
    img, text = _upload(admin_client, "tagged.png", "Space, made-up")
    assert "Uploaded 1 file(s)" in text and "Not on the tag list, so not added: made-up" in text

    detail = admin_client.get(f"/images/{img}").text
    assert {"space"} <= _tags_on(detail) and '<span class="tagdrop-name">neon<' in detail

    r = admin_client.post(f"/images/{img}", data={"title": "T", "tags": "neon, NEON, bogus", "outcome": "unknown"})
    assert "Saved." in r.text and "not added: bogus" in r.text
    assert _tags_on(r.text) == {"neon"}  # editing replaces the tags, automatic ones included

    listing = admin_client.get("/images?tag=NEON").text
    assert f'name="ids" value="{img}"' in listing and 'class="badge tag"' in listing
    assert f'name="ids" value="{img}"' not in admin_client.get("/images?tag=space").text
    assert f'name="ids" value="{img}"' in admin_client.get("/images?q=neo").text


def test_bulk_tagging_and_merge_on_delete(admin_client):
    admin_client.post("/admin/tags", data={"names": "bulk-a, bulk-b"})
    a, b = _tag_id(admin_client, "bulk-a"), _tag_id(admin_client, "bulk-b")
    one, _ = _upload(admin_client, "one.png")
    two, _ = _upload(admin_client, "two.png", "bulk-b")

    r = admin_client.post("/images/bulk", data={"action": "add_tag", "tag_id": str(a), "ids": [one, two]})
    assert "Updated 2 images" in r.text
    assert "Choose a tag" in admin_client.post("/images/bulk", data={"action": "add_tag", "ids": [one]}).text
    admin_client.post("/images/bulk", data={"action": "add_tag", "tag_id": str(a), "ids": [one]})  # no duplicate
    usage = admin_client.get("/admin/tags").text
    assert re.search(r"/images\?tag=bulk-a\">2 images<", usage)

    admin_client.post("/images/bulk", data={"action": "remove_tag", "tag_id": str(a), "ids": [two]})
    admin_client.post("/images/bulk", data={"action": "remove_tag", "tag_id": str(a), "ids": [two]})  # already gone
    on_two = _tags_on(admin_client.get(f"/images/{two}").text)
    assert "bulk-b" in on_two and "bulk-a" not in on_two

    # Deleting bulk-b and merging it into bulk-a moves image two over.
    r = admin_client.post(f"/admin/tags/{b}/delete", data={"move_to": str(a)})
    assert "Its images now have “bulk-a”" in r.text
    admin_client.post("/images/bulk", data={"action": "add_tag", "tag_id": str(a), "ids": [two]})
    assert {"bulk-a"} <= _tags_on(admin_client.get(f"/images/{two}").text)


def test_merge_keeps_single_link_and_renders_inherit_tags(admin_client):
    admin_client.post("/admin/tags", data={"names": "keep, drop-me"})
    keep, gone = _tag_id(admin_client, "keep"), _tag_id(admin_client, "drop-me")
    img, _ = _upload(admin_client, "both.png", "keep, drop-me")
    admin_client.post(f"/admin/tags/{gone}/delete", data={"move_to": str(keep)})
    assert {"keep"} <= _tags_on(admin_client.get(f"/images/{img}").text)

    r = admin_client.post(f"/images/{img}/export", data={"format": "png", "action": "save"})
    assert "Saved as a new image" in r.text and {"keep"} <= _tags_on(r.text)


def test_non_admin_picks_but_cannot_manage():
    with TestClient(app) as admin:
        login(admin)
        admin.post(
            "/admin/users", data={"username": "dave", "password": "dave-pass-12", "role": "user", "is_active": "1"}
        )
        admin.post("/admin/tags", data={"names": "user-ok"})
    with TestClient(app) as c:
        login(c, "dave", "dave-pass-12")
        assert c.get("/admin/tags").status_code == 403
        assert c.post("/admin/tags", data={"names": "sneaky"}).status_code == 403
        img, text = _upload(c, "dave.png", "user-ok, sneaky")
        assert "not added: sneaky" in text
        assert {"user-ok"} <= _tags_on(c.get(f"/images/{img}").text)
        page = c.get(f"/images/{img}").text
        assert "/admin/tags" not in page and "Find a tag" in page and "Find or create a tag" not in page
        assert c.post(f"/images/{img}/tags", data={"q": "sneaky", "create": "1"}).status_code == 403
        assert c.post(f"/images/{img}/tags", data={"tag_ids": []}, follow_redirects=True).status_code == 200
        assert _tags_on(c.get(f"/images/{img}").text) == set()
    with TestClient(app) as admin:
        login(admin)
        assert "sneaky" not in admin.get("/admin/tags").text


def test_legacy_free_form_tags_are_migrated():
    with dbmod.session_factory()() as s:
        s.add(Tag(name="Legacy"))
        s.commit()
        img = Image(original_filename="old.png", stored_filename="old.png", legacy_tags="legacy, Brand New , brand new")
        s.add(img)
        s.commit()
        assert tags.migrate_legacy_tags(s) == 1
        assert tags.migrate_legacy_tags(s) == 0  # idempotent
        s.refresh(img)
        assert img.legacy_tags == ""
        assert img.tag_list == ["Brand New", "Legacy"]
        assert img.tags_text == "Brand New, Legacy"
        assert tags.find(s, "brand  new") is not None


def test_automatic_tags_on_upload_and_rule_management(admin_client):
    page = admin_client.get("/admin/tags").text
    assert "Auto: Artworks" in page and "Apply automatic tags" in page
    photo, artwork = _tag_id(admin_client, "photo"), _tag_id(admin_client, "artwork")

    img, _ = _upload(admin_client, "cutout.png")  # RGBA with a transparent background, 300 x 200
    assert {"artwork", "transparent", "color"} <= _tags_on(admin_client.get(f"/images/{img}").text)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"><rect width="100" height="100"/></svg>'
    r = admin_client.post("/images/upload", files=[("files", ("logo.svg", svg, "image/svg+xml"))])
    vec = int(re.findall(r'name="ids" value="(\d+)"', r.text)[0])
    assert "artwork" in _tags_on(admin_client.get(f"/images/{vec}").text)

    # Point the orientation rule at a new tag, then move the "vector" rule from artwork to it.
    admin_client.post("/admin/tags", data={"names": "wide"})
    wide = _tag_id(admin_client, "wide")
    admin_client.post(f"/admin/tags/{wide}", data={"name": "wide", "color": "#123456", "auto_rule": "landscape"})
    r = admin_client.post("/admin/tags/auto-apply")
    assert "Automatic tags applied" in r.text
    assert "wide" in _tags_on(admin_client.get(f"/images/{img}").text)
    admin_client.post(f"/admin/tags/{wide}", data={"name": "wide", "auto_rule": "vector"})
    page = admin_client.get("/admin/tags").text
    row = re.search(rf'action="/admin/tags/{artwork}".*?</form>', page, re.S).group(0)
    assert 'value="vector" selected' not in row
    admin_client.post(f"/admin/tags/{photo}", data={"name": "photo", "auto_rule": "nonsense"})
    row = re.search(rf'action="/admin/tags/{photo}".*?</form>', admin_client.get("/admin/tags").text, re.S).group(0)
    assert " selected" not in row


def test_autotag_rules_and_seed_is_one_off(tmp_path):
    from app import autotag

    img = Image(kind="raster", width=100, height=100, has_preview=False)
    assert autotag.matching_rules(img) == {"raster", "square"}
    img = Image(kind="other", width=None, height=None)
    assert autotag.matching_rules(img) == set()
    img = Image(kind="vector", width=50, height=100, parent_id=1)
    assert autotag.matching_rules(img) == set()  # renders inherit tags instead
    assert autotag.has_transparency(987654) is False
    with dbmod.session_factory()() as s:
        before = len(tags.all_tags(s))
        autotag.seed_once(s)  # already seeded at app start: no-op
        assert len(tags.all_tags(s)) == before


def test_print_size_hints():
    from app import printfit

    hints = printfit.suggest(6000, 4000, "raster")
    assert [h.label for h in hints] == ["90 × 60 cm", "A2 (59.4 × 42 cm)"]
    assert hints[0].quality == "good" and hints[1].quality == "excellent"
    assert "best fit" in hints[0].role
    assert [h.size for h in printfit.suggest(4032, 3024, "raster")][-1] == "40 × 30 cm"
    assert printfit.suggest(3000, 3000, "raster")[0].label == "50 × 50 cm"
    small = printfit.suggest(400, 300, "raster")
    assert len(small) == 1 and small[0].quality == "soft"
    vec = printfit.suggest(800, 600, "vector")
    assert len(vec) == 3 and {h.quality for h in vec} == {"sharp at any size"}
    assert printfit.suggest(None, None, "raster") == []
    assert printfit.suggest(100, 100, "other") == []
    assert printfit.suggest(1000, 4000, "raster")[0].crop > 0.5  # panorama: nothing fits, least crop shown


def test_print_sizes_on_image_page(admin_client):
    img, _ = _upload(admin_client, "tiny.png")
    page = admin_client.get(f"/images/{img}").text
    assert "Print sizes" in page and "Too few pixels" in page


HX = {"HX-Request": "true"}


def test_tag_dialog_saves_ticks_at_once(admin_client):
    admin_client.post("/admin/tags", data={"names": "dlg-a, dlg-b, dlg-c"})
    a, b = _tag_id(admin_client, "dlg-a"), _tag_id(admin_client, "dlg-b")
    img, _ = _upload(admin_client, "dialog.png", "dlg-c")

    # The library side panel carries the editor; a tick there answers with the chips and the grid card.
    panel = admin_client.get(f"/images/{img}/panel", headers=HX).text
    assert f'id="tags-{img}"' in panel and "Edit tags" in panel and "Find or create a tag" in panel
    assert f'id="tags-{img}-opt-{a}"' in panel
    r = admin_client.post(f"/images/{img}/tags", data={"tag_ids": [str(a), str(b)], "view": "panel"}, headers=HX)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert ">dlg-a</a>" in r.text and ">dlg-b</a>" in r.text and ">dlg-c</a>" not in r.text
    assert f'id="tile-{img}"' in r.text and 'hx-swap-oob="true"' in r.text
    assert _tags_on(admin_client.get(f"/images/{img}").text) == {"dlg-a", "dlg-b"}

    # On the image page there is no grid card to update; unticking everything clears the tags.
    r = admin_client.post(f"/images/{img}/tags", data={"view": "page"}, headers=HX)
    assert "No tags yet" in r.text and "tile-" not in r.text
    assert _tags_on(admin_client.get(f"/images/{img}").text) == set()

    # Without JS the form posts normally and comes back to the page with a message.
    r = admin_client.post(
        f"/images/{img}/tags", data={"tag_ids": [str(b)]}, headers={"referer": f"http://testserver/images/{img}"}
    )
    assert r.status_code == 200 and "Tags saved." in r.text and _tags_on(r.text) == {"dlg-b"}

    # Saving title and notes leaves the tags alone now that they have their own dialog.
    admin_client.post(f"/images/{img}", data={"title": "Kept", "notes": "n", "outcome": "unknown"})
    assert _tags_on(admin_client.get(f"/images/{img}").text) == {"dlg-b"}


def test_admin_creates_a_tag_from_the_dialog(admin_client):
    img, _ = _upload(admin_client, "create.png")
    # Nothing is written for a name that cleans up to nothing (e.g. only commas).
    blank = admin_client.post(f"/images/{img}/tags", data={"q": " , ,", "create": "1"}, headers=HX)
    assert blank.status_code == 422

    new = {"q": "  Fresh   Idea ", "create": "1", "view": "panel"}
    r = admin_client.post(f"/images/{img}/tags", data=new, headers=HX)
    assert r.status_code == 200 and r.headers["hx-trigger"] == "tags-changed"
    # Chips, the new row appended to the open list (form stays mounted), and the grid card.
    assert ">Fresh Idea</a>" in r.text and f'hx-swap-oob="beforeend:#tags-{img}-list"' in r.text
    assert f'id="tile-{img}"' in r.text
    assert _tags_on(admin_client.get(f"/images/{img}").text) == {"Fresh Idea"}
    with dbmod.session_factory()() as s:
        tag = tags.find(s, "fresh idea")
        assert tag is not None and tag.color in tags.PALETTE
    # Creating a name that exists (any case) reuses the tag, keeps the other ticks and re-ticks its row.
    keep = _tag_id(admin_client, "Fresh Idea")
    admin_client.post("/admin/tags", data={"names": "other-one"})
    other = _tag_id(admin_client, "other-one")
    again = {"tag_ids": [str(other)], "q": "FRESH IDEA", "create": "1"}
    r = admin_client.post(f"/images/{img}/tags", data=again, headers=HX)
    assert f'id="tags-{img}-opt-{keep}" hx-swap-oob="true"' in r.text and "beforeend" not in r.text
    assert _tags_on(admin_client.get(f"/images/{img}").text) == {"Fresh Idea", "other-one"}
    assert admin_client.get("/admin/tags").text.count('value="Fresh Idea"') == 1


def test_admin_renames_and_deletes_tags_from_the_dialog(admin_client):
    admin_client.post("/admin/tags", data={"names": "typo-tga, spare-tag, shared-tag, taken-name"})
    typo, spare, shared = (_tag_id(admin_client, n) for n in ("typo-tga", "spare-tag", "shared-tag"))
    img, _ = _upload(admin_client, "inline.png", "typo-tga, shared-tag")
    other, _ = _upload(admin_client, "inline-2.png", "shared-tag")

    # Rows carry rename and delete tools; a tag used on other images links to the tags page instead.
    page = admin_client.get(f"/images/{img}").text
    assert 'aria-label="Rename tag typo-tga"' in page and 'aria-label="Delete tag spare-tag"' in page
    assert f'href="/admin/tags#tag-{shared}"' in page and "used on 1 other image" in page and "1 more" in page
    assert f'id="tag-{typo}"' in admin_client.get("/admin/tags").text

    url = f"/images/{img}/tags"
    r = admin_client.post(f"{url}/{typo}/rename", data={"name": " Typo,  Tag ", "view": "panel"}, headers=HX)
    assert r.status_code == 200 and ">Typo Tag</a>" in r.text and f'id="tile-{img}"' in r.text
    assert {"Typo Tag", "shared-tag"} <= _tags_on(admin_client.get(f"/images/{img}").text)
    clash = admin_client.post(f"{url}/{typo}/rename", data={"name": "TAKEN-NAME"}, headers=HX)
    assert clash.status_code == 409 and "already exists" in clash.text
    assert admin_client.post(f"{url}/{typo}/rename", data={"name": ","}, headers=HX).status_code == 409
    assert admin_client.post(f"{url}/9999/rename", data={"name": "x"}, headers=HX).status_code == 404

    # Unused tags and tags only on this image go at once; shared ones are refused.
    assert admin_client.post(f"{url}/{spare}/delete", headers=HX).status_code == 200
    r = admin_client.post(f"{url}/{typo}/delete", data={"view": "page"}, headers=HX)
    assert r.status_code == 200 and "Typo Tag" not in r.text and "tile-" not in r.text
    busy = admin_client.post(f"{url}/{shared}/delete", headers=HX)
    assert busy.status_code == 409 and "Used on 1 other image" in busy.text
    listing = admin_client.get("/admin/tags").text
    assert "Typo Tag" not in listing and "spare-tag" not in listing and "shared-tag" in listing
    assert "shared-tag" in _tags_on(admin_client.get(f"/images/{other}").text)


def test_non_admin_cannot_rename_or_delete_tags():
    with TestClient(app) as admin:
        login(admin)
        admin.post(
            "/admin/users", data={"username": "erin", "password": "erin-pass-12", "role": "user", "is_active": "1"}
        )
        admin.post("/admin/tags", data={"names": "erin-tag"})
        tid = _tag_id(admin, "erin-tag")
    with TestClient(app) as c:
        login(c, "erin", "erin-pass-12")
        img, _ = _upload(c, "erin.png", "erin-tag")
        assert "Rename tag" not in c.get(f"/images/{img}").text
        assert c.post(f"/images/{img}/tags/{tid}/rename", data={"name": "x"}, headers=HX).status_code == 403
        assert c.post(f"/images/{img}/tags/{tid}/delete", headers=HX).status_code == 403
