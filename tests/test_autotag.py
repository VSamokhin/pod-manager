"""Image type detection (SOA-132): photo or artwork, digital or analog, colour or black & white."""

import io
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image as PILImage
from PIL import ImageDraw, PngImagePlugin
from sqlalchemy import select

from app import autotag
from app import db as dbmod
from app.db import AppMeta, Image, Tag

TYPE_TAGS = {"artwork", "photo", "digital", "analog", "color", "black & white", "transparent"}


def _photo(mode: str = "RGB", size: tuple[int, int] = (320, 240)) -> PILImage.Image:
    """A noisy colour gradient, i.e. something photographic."""
    y, x = np.mgrid[0 : size[1], 0 : size[0]]
    rgb = np.stack([x / size[0] * 255, y / size[1] * 255, 255 - x / size[0] * 255], -1)
    rgb += np.random.default_rng(0).normal(0, 6, rgb.shape)
    return PILImage.fromarray(np.clip(rgb, 0, 255).astype(np.uint8)).convert(mode)


def _save(im: PILImage.Image, fmt: str, **kw: object) -> bytes:
    buf = io.BytesIO()
    im.save(buf, fmt, **kw)
    return buf.getvalue()


def _exif(**tags: object) -> PILImage.Exif:
    exif = PILImage.Exif()
    for key, value in tags.items():
        exif[getattr(autotag, key.upper())] = value
    return exif


def _upload_tags(client: TestClient, name: str, data: bytes) -> set[str]:
    r = client.post("/images/upload", files=[("files", (name, data, "application/octet-stream"))])
    assert r.status_code == 200
    img = int(re.findall(r'name="ids" value="(\d+)"', r.text)[0])
    html = client.get(f"/images/{img}").text
    ticked = r'name="tag_ids" value="\d+" checked>.*?<span class="tagdrop-name">([^<]+)<'
    return {t.replace("&amp;", "&") for t in re.findall(ticked, html, re.S)} & TYPE_TAGS


def _flat_art() -> PILImage.Image:
    im = PILImage.new("RGB", (300, 300), (250, 220, 40))
    ImageDraw.Draw(im).ellipse((50, 50, 250, 250), fill=(30, 90, 200))
    return im


def _xmp(tool: str) -> str:
    return f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:Description xmp:CreatorTool="{tool}"/></x:xmpmeta>'


@pytest.mark.parametrize(
    ("name", "make", "expected"),
    [
        (
            "camera.jpg",
            lambda: _save(_photo(), "JPEG", exif=_exif(make="Canon", model="EOS R6")),
            {"photo", "digital", "color"},
        ),
        (
            "film-bw.jpg",
            lambda: _save(_photo("L"), "JPEG", exif=_exif(software="EPSON Scan 2")),
            {"photo", "analog", "black & white"},
        ),
        (
            "negative-lab.tif",  # DSLR film scan inverted with Negative Lab Pro: analog wins over the camera
            lambda: _save(_photo(), "TIFF", exif=_exif(make="Sony", software="Negative Lab Pro v2.4")),
            {"photo", "analog", "color"},
        ),
        ("stripped.jpg", lambda: _save(_photo(), "JPEG"), {"photo", "color"}),
        ("flat.png", lambda: _save(_flat_art(), "PNG"), {"artwork", "color"}),
        (
            "painted.jpg",  # a JPEG, but made in Procreate
            lambda: _save(_photo(), "JPEG", xmp=_xmp("Procreate").encode()),
            {"artwork", "color"},
        ),
        ("unknown.webp", lambda: _save(_photo(), "WEBP"), {"color"}),
        (
            "logo.svg",
            lambda: b'<svg xmlns="http://www.w3.org/2000/svg" width="90" height="60"><path d="M0 0H60V40Z"/></svg>',
            {"artwork", "black & white"},
        ),
    ],
)
def test_type_tags_on_upload(admin_client, name, make, expected):
    assert _upload_tags(admin_client, name, make()) == expected


def test_ai_and_xmp_signals(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a cat, masterpiece, Steps: 30")
    (tmp_path / "sd.png").write_bytes(_save(_photo(), "PNG", pnginfo=info))
    assert autotag.read_file_info(tmp_path / "sd.png").art_tool
    info = PngImagePlugin.PngInfo()
    info.add_itxt(
        "XML:com.adobe.xmp",
        "<x><Iptc4xmpExt:DigitalSourceType>http://cv.iptc.org/newscodes/"
        "digitalsourcetype/trainedAlgorithmicMedia</Iptc4xmpExt:DigitalSourceType></x>",
    )
    (tmp_path / "gen.png").write_bytes(_save(_photo(), "PNG", pnginfo=info))
    assert autotag.read_file_info(tmp_path / "gen.png").art_tool
    (tmp_path / "broken.jpg").write_bytes(b"not an image")
    assert autotag.read_file_info(tmp_path / "broken.jpg") == autotag.FileInfo()
    assert autotag.detect_raster_type(autotag.FileInfo(format="WEBP"), transparent=True) == ("artwork", None)


def test_tone_of_toned_and_tinted_images():
    base = np.asarray(_photo("L"), dtype=np.float64)
    sepia = np.stack([base + 20, base * 0.88 + 10, base * 0.7], -1)
    assert autotag.tone_of_pixels(PILImage.fromarray(np.clip(sepia, 0, 255).astype(np.uint8))) == "bw"
    tinted = np.stack([base, base, base], -1)
    tinted[:120, :, 2] += 30  # a muted blue sky over a grey street is still a colour photo
    assert autotag.tone_of_pixels(PILImage.fromarray(np.clip(tinted, 0, 255).astype(np.uint8))) == "color"
    assert autotag.tone_of_pixels(PILImage.new("RGBA", (50, 50))) is None  # fully transparent
    gray_icc = b"\0" * 16 + b"GRAY" + b"\0" * 108
    assert autotag.read_file_info(io.BytesIO(_save(_photo(), "JPEG", icc_profile=gray_icc))).gray_profile  # type: ignore[arg-type]


def test_upgrade_from_first_rule_set(admin_client):
    """Databases seeded with version 1 (vector→artwork, raster→photo) move to the type rules once."""
    data = _save(_flat_art(), "PNG")
    r = admin_client.post("/images/upload", files=[("files", ("old-art.png", data, "image/png"))])
    art_id = int(re.findall(r'name="ids" value="(\d+)"', r.text)[0])
    with dbmod.session_factory()() as s:
        tags = {t.name: t for t in s.scalars(select(Tag)).all()}
        for t in tags.values():
            t.auto_rule = None
        tags["artwork"].auto_rule, tags["photo"].auto_rule = "vector", "raster"
        img = s.get(Image, art_id)
        assert img is not None
        img.tags = [tags["photo"]]  # what version 1 gave every raster file
        s.delete(s.get(AppMeta, autotag.VERSION_KEY))
        s.commit()

        autotag.seed_once(s)
        s.commit()
        rules = {t.name: t.auto_rule for t in s.scalars(select(Tag)).all()}
        assert rules["artwork"] == "artwork" and rules["photo"] == "photo" and rules["black & white"] == "bw"
        s.refresh(img)
        assert {t.name for t in img.tags} == {"artwork", "color"}
        assert s.get(AppMeta, autotag.VERSION_KEY).value == str(autotag.VERSION)  # type: ignore[union-attr]
        autotag.seed_once(s)  # once only
