"""The live preview reuses work between renders, offers quick drafts and drops overtaken requests."""

import base64
import io
import os
import re
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app import imaging, render
from app.packages import compose, geometry, print_checks
from app.routes import images as routes
from tests.conftest import png_bytes

APP_JS = (Path(__file__).parents[1] / "app/static/app.js").read_text()


@pytest.fixture(scope="module")
def image_id(admin_client):
    admin_client.post("/images/upload", files={"files": ("speed.png", png_bytes(size=(900, 700)), "image/png")})
    page = admin_client.get("/images").text
    return max(int(i) for i in re.findall(r"/images/(\d+)", page))


def preview(client, image_id, package, **fields):
    r = client.post("/api/preview", data={"image_id": str(image_id), "package_id": package, **fields})
    assert r.status_code == 200, r.text
    return r


def picture(response):
    mime, data = re.search(r'href="data:(image/\w+);base64,([^"]+)"', response.text).groups()
    return mime, Image.open(io.BytesIO(base64.b64decode(data)))


def test_new_colour_reuses_shapes_outlines_and_checks(admin_client, image_id, monkeypatch):
    package = "pod.sticker.die-cut-pro"
    preview(admin_client, image_id, package, rim_color="#112233", cutline="on")

    def again(*args, **kwargs):
        raise AssertionError("computed a second time")

    monkeypatch.setattr(geometry.Graph, "trace", again)
    monkeypatch.setattr(geometry, "sdf", again)
    monkeypatch.setattr(print_checks, "_measure", again)
    preview(admin_client, image_id, package, rim_color="#445566", cutline="on")


def test_composed_once_unless_a_print_width_needs_measuring(admin_client, image_id, monkeypatch):
    calls = []
    monkeypatch.setattr(routes, "compose", lambda *a, **k: calls.append(1) or compose(*a, **k))
    preview(admin_client, image_id, "pod.classic.frame")
    assert len(calls) == 1
    preview(admin_client, image_id, "pod.classic.frame", format="png", width_mm="100")
    assert len(calls) == 3


def test_draft_is_smaller_and_looks_like_the_full_preview(admin_client, image_id):
    for shape in ("torn-paper", "melting-drip", "liquid-blob"):
        package = "pod.shape." + shape
        full = preview(admin_client, image_id, package)
        draft = preview(admin_client, image_id, package, draft="1")
        mime, big = picture(full)
        assert mime == "image/png"
        mime, small = picture(draft)
        assert mime == "image/webp" and max(small.size) <= routes.DRAFT_PX
        size = (200, 150)
        a, b = (np.asarray(im.convert("RGBa").resize(size), dtype=float) for im in (big, small))
        assert np.abs(a - b).mean() < 3, package  # same random edges and drips, not other ones


def test_draft_graph_is_half_size():
    im = Image.new("RGBA", (1600, 1200))
    ImageDraw.Draw(im).ellipse((200, 200, 1400, 1000), fill="red")
    env = {"W": 1600, "H": 1200, "u": 12}
    assert geometry.Graph(im, env, {}, "auto", [], draft=True).w == geometry.DRAFT_PX
    assert geometry.Graph(im, env, {}, "auto", []).w == geometry.WORKING_PX


def test_screen_draws_the_same_pixels_as_the_download():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40">'
        '<rect width="40" height="30" fill="#c56b48" opacity="0.5"/><circle cx="40" cy="20" r="15" fill="#123456"/>'
        "</svg>"
    )
    download = Image.open(io.BytesIO(render.raster(svg, 60, 40))).convert("RGBA")
    data, mime = render.screen(svg, 60, 40)
    assert mime == "image/png"
    shown = Image.open(io.BytesIO(data)).convert("RGBA")
    assert np.abs(np.asarray(download).astype(int) - np.asarray(shown)).max() <= 1


def test_preview_picture_is_encoded_once_per_file(tmp_path, monkeypatch):
    monkeypatch.setattr(imaging, "preview_path", lambda _id: tmp_path / "p.webp")
    Image.new("RGB", (8, 8), "red").save(tmp_path / "p.webp")
    first = imaging.preview_data_uri(987654)
    assert first.startswith("data:image/png;base64,") and imaging.preview_data_uri(987654) is first
    Image.new("RGB", (8, 8), "blue").save(tmp_path / "p.webp")
    os.utime(tmp_path / "p.webp", ns=(1, 1))
    assert imaging.preview_data_uri(987654) != first


def test_outlines_do_not_pile_up():
    graph = geometry.Graph(Image.new("RGB", (60, 40)), {"W": 60, "H": 40, "u": 0.4}, {}, "auto", [])
    for i in range(geometry.OUTLINES_KEPT + 5):
        graph.outline("image_rect", -i / 100)
    assert len(graph.outlines) <= geometry.OUTLINES_KEPT


def test_overtaken_request_is_not_drawn(monkeypatch):
    monkeypatch.setattr(render, "screen", lambda *a, **k: pytest.fail("drawn for nobody"))
    gone = threading.Event()
    gone.set()
    assert routes._preview_work({}, None, {}, {}, gone).status_code == 499
    gone.clear()

    class Result:
        svg, width, height, warnings = "", 10, 10, []

    monkeypatch.setattr(imaging, "preview_data_uri", lambda _id: "")
    monkeypatch.setattr(routes, "_layout", lambda *a: gone.set() or Result())
    img = type("Img", (), {"id": 1})()
    assert routes._preview_work({}, img, {}, {}, gone).status_code == 499


def test_page_sends_drafts_and_aborts():
    block = APP_JS[APP_JS.index("window.PodPreview") : APP_JS.index("// ---------- zoom viewer")]
    assert "AbortController" in block and 'fd.set("draft", "1")' in block
