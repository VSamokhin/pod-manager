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

    # The whole card opens the inspector, not only its picture and title (SOA-146).
    assert re.search(rf'id="tile-{a}"[^>]*@click="tileClick\({a}, \$event\)"', full.text)


def test_star_toggle_from_card_and_inspector(admin_client):
    a = _upload(admin_client, "delta_star.png")
    r = admin_client.post(f"/images/{a}/star", data={"interesting": "1"}, headers=HX)
    assert r.status_code == 200 and f'id="tile-{a}"' in r.text and 'aria-pressed="true"' in r.text
    assert json.loads(r.headers["HX-Trigger"]) == {"image-changed": a}
    assert _image(a).interesting is True

    r = admin_client.post(f"/images/{a}/star", data={"interesting": "0", "view": "panel"}, headers=HX)
    assert 'id="insp-title"' in r.text and "Mark as interesting" in r.text and "Open full page" in r.text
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


def _bulk(client, **data):
    r = client.post("/images/bulk", data=data)
    m = re.search(r'name="token" value="([^"]+)"', r.text)
    return r, (m.group(1) if m else "")


def test_bulk_changes_can_be_undone(admin_client):
    a = _upload(admin_client, "zeta_undo.png")
    b = _upload(admin_client, "eta_undo.png")
    _bulk(admin_client, action="interesting", ids=[a])
    r, token = _bulk(admin_client, action="not_interesting", ids=[a, b])
    assert 'action="/images/undo"' in r.text and token
    admin_client.post("/images/undo", data={"token": token})
    assert _image(a).interesting is True and _image(b).interesting is False

    _bulk(admin_client, action="successful", ids=[a])
    _, token = _bulk(admin_client, action="unsuccessful", ids=[a, b])
    # b is rated again before Undo: its newer value is kept.
    admin_client.post(f"/images/{b}/outcome", data={"outcome": "successful"}, headers=HX)
    r = admin_client.post("/images/undo", data={"token": token})
    assert "1 changed since then" in r.text
    assert _image(a).outcome == "successful" and _image(b).outcome == "successful"

    admin_client.post("/admin/tags", data={"names": "undo-tag", "color": "#336699"})
    tag_id = int(re.search(r'<option value="(\d+)">undo-tag<', admin_client.get("/images").text).group(1))
    before_a, before_b = _image_tag_ids(a), _image_tag_ids(b)
    _, token = _bulk(admin_client, action="add_tag", ids=[a, b], tag_id=str(tag_id))
    assert _image_tag_ids(a) == before_a | {tag_id}
    admin_client.post("/images/undo", data={"token": token})
    assert _image_tag_ids(a) == before_a and _image_tag_ids(b) == before_b

    drop = _new_drop(admin_client, "Undo drop")
    r, token = _bulk(admin_client, action="add_to_drop", ids=[a], drop_id=str(drop))
    assert 'id="item-' in r.text and token
    r = admin_client.post("/images/undo", data={"token": token}, headers={"referer": f"http://testserver/drops/{drop}"})
    assert r.url.path == f"/drops/{drop}" and "Undone." in r.text and 'id="item-' not in r.text

    # A stale toast (old token) or a second Undo does nothing.
    _, old = _bulk(admin_client, action="interesting", ids=[b])
    _, new = _bulk(admin_client, action="not_interesting", ids=[b])
    assert "can no longer be undone" in admin_client.post("/images/undo", data={"token": old}).text
    admin_client.post("/images/undo", data={"token": new})
    assert "can no longer be undone" in admin_client.post("/images/undo", data={"token": new}).text
    # A post from another site never gets this far (see test_csrf.py); redirects stay on local pages anyway.
    odd = {"referer": "http://testserver//evil.example/x"}
    r = admin_client.post("/images/undo", headers=odd, follow_redirects=False)
    assert r.headers["location"] == "/images"
    admin_client.get("/images")  # show (and so clear) that request's message


def _image_tag_ids(image_id: int) -> set[int]:
    with session_factory()() as s:
        img = s.get(Image, image_id)
        assert img is not None
        return {t.id for t in img.tags}
