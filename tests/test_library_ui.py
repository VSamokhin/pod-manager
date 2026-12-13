"""Library interactions added for htmx and Alpine: partial results, quick curation, the inspector and Undo."""

import json
import re

from app.db import Image, session_factory

from .test_workflows import _new_drop, _upload

HX = {"HX-Request": "true"}


def _image(image_id: int) -> Image:
    with session_factory()() as s:
        img = s.get(Image, image_id)
        assert img is not None
        s.expunge(img)
        return img


def test_filters_return_only_the_results_fragment(admin_client):
    a = _upload(admin_client, "gamma_lib.png")
    full = admin_client.get("/images?q=gamma_lib")
    assert "<html" in full.text and 'id="filters"' in full.text and "Your artwork" in full.text
    part = admin_client.get("/images?q=gamma lib", headers={**HX, "HX-Target": "results"})
    assert "<html" not in part.text
    assert 'id="results"' in part.text and f'id="tile-{a}"' in part.text and 'id="filters"' not in part.text
    # An htmx request for another target, or a boosted one, still gets the full page.
    assert "<html" in admin_client.get("/images", headers={**HX, "HX-Target": "other"}).text


def test_star_toggle_from_card_and_inspector(admin_client):
    a = _upload(admin_client, "delta_star.png")
    r = admin_client.post(f"/images/{a}/star", data={"interesting": "1"}, headers=HX)
    assert r.status_code == 200 and f'id="tile-{a}"' in r.text and 'aria-pressed="true"' in r.text
    assert json.loads(r.headers["HX-Trigger"]) == {"image-changed": a}
    assert _image(a).interesting is True

    r = admin_client.post(f"/images/{a}/star", data={"interesting": "0", "view": "panel"}, headers=HX)
    assert 'id="insp-title"' in r.text and "Mark interesting" in r.text
    assert re.search(rf'id="tile-{a}"[^>]*hx-swap-oob="true"', r.text)
    assert _image(a).interesting is False

    # Without JS the same form posts and comes back to the page it came from.
    back = {"referer": "/images?flag=interesting"}
    r = admin_client.post(f"/images/{a}/star", data={"interesting": "1"}, headers=back)
    assert r.url.path == "/images" and "delta star" in r.text


def test_inspector_panel_and_outcome(admin_client):
    a = _upload(admin_client, "epsilon_panel.png")
    r = admin_client.get(f"/images/{a}/panel")
    assert "<html" not in r.text and "How it sold" in r.text and "Print sizes" in r.text
    r = admin_client.post(f"/images/{a}/outcome", data={"outcome": "successful"}, headers=HX)
    assert re.search(r'value="successful" checked', r.text) and "Sold well" in r.text
    assert _image(a).outcome == "successful"
    admin_client.post(f"/images/{a}/outcome", data={"outcome": "bogus"}, headers=HX)
    assert _image(a).outcome == "unknown"
    assert admin_client.get("/images/99999/panel").status_code == 404


def test_bulk_changes_can_be_undone(admin_client):
    a = _upload(admin_client, "zeta_undo.png")
    b = _upload(admin_client, "eta_undo.png")
    admin_client.post("/images/bulk", data={"action": "interesting", "ids": [a]})
    r = admin_client.post("/images/bulk", data={"action": "not_interesting", "ids": [a, b]})
    assert 'action="/images/undo"' in r.text
    admin_client.post("/images/undo")
    assert _image(a).interesting is True and _image(b).interesting is False

    admin_client.post("/images/bulk", data={"action": "successful", "ids": [a]})
    admin_client.post("/images/bulk", data={"action": "unsuccessful", "ids": [a, b]})
    admin_client.post("/images/undo")
    assert _image(a).outcome == "successful" and _image(b).outcome == "unknown"

    admin_client.post("/admin/tags", data={"names": "undo-tag", "color": "#336699"})
    tag_id = int(re.search(r'<option value="(\d+)">undo-tag<', admin_client.get("/images").text).group(1))
    before_a, before_b = _image_tag_ids(a), _image_tag_ids(b)
    admin_client.post("/images/bulk", data={"action": "add_tag", "ids": [a, b], "tag_id": str(tag_id)})
    assert _image_tag_ids(a) == before_a | {tag_id}
    admin_client.post("/images/undo")
    assert _image_tag_ids(a) == before_a and _image_tag_ids(b) == before_b

    drop = _new_drop(admin_client, "Undo drop")
    r = admin_client.post("/images/bulk", data={"action": "add_to_drop", "ids": [a], "drop_id": str(drop)})
    assert 'id="item-' in r.text and 'action="/images/undo"' in r.text
    r = admin_client.post("/images/undo", headers={"referer": f"/drops/{drop}"})
    assert "Undone." in r.text and 'id="item-' not in r.text

    # Only one level, and nothing is left to undo afterwards.
    assert "Nothing to undo" in admin_client.post("/images/undo").text


def _image_tag_ids(image_id: int) -> set[int]:
    with session_factory()() as s:
        img = s.get(Image, image_id)
        assert img is not None
        return {t.id for t in img.tags}
