"""Exercise the installed archive contract, rendered output and application lifecycle."""

import base64
import io
import json
import re

import cairosvg
import numpy as np
import pytest
from defusedxml.ElementTree import fromstring
from PIL import Image, ImageDraw

from app import config, db, imaging
from app.packages import PackageError, compose, store
from app.packages.expr import expression
from app.packages.geometry import base_mask, sdf, smooth_union
from app.packages.lifecycle import BUNDLES, CLASSIC, install, seed_packages, uninstall
from app.packages.schema import validate
from app.packages.svgsafe import sanitize
from tests import legacy_render

ROOT = BUNDLES.parents[1]
ARCHIVES = sorted(BUNDLES.glob("*.podtpl"))


def picture(kind="alpha"):
    im = Image.new("RGBA", (200, 140), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((23, 21, 180, 118), fill="#c56b48")
    if kind == "jpeg":
        im = im.convert("RGB")
    buf = io.BytesIO()
    im.save(buf, "JPEG" if kind == "jpeg" else "PNG")
    mime = "image/jpeg" if kind == "jpeg" else "image/png"
    data = buf.getvalue()
    if kind == "svg":
        data = (
            b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="140">'
            b'<ellipse cx="100" cy="70" rx="76" ry="51" fill="#c56b48"/></svg>'
        )
        mime = "image/svg+xml"
        im = Image.open(io.BytesIO(cairosvg.svg2png(bytestring=data))).convert("RGBA")
    return im, "data:" + mime + ";base64," + base64.b64encode(data).decode()


def manifest(archive):
    return store.unpack(archive.read_bytes())[0]


@pytest.mark.parametrize("archive", ARCHIVES, ids=lambda p: p.stem)
@pytest.mark.parametrize("kind", ["alpha", "jpeg", "svg"])
def test_archives_render(archive, kind):
    m = manifest(archive)
    folder = ROOT / "packages" / m["id"]
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    assert store.zip_bytes(files) == archive.read_bytes()
    img, href = picture(kind)
    for preset in m["presets"]:
        args = {"href": href, "assets": folder, "title": "Field notes"}
        result = compose(m, img, preset["values"], **args)
        parsed = fromstring(result.svg)
        assert parsed.tag.endswith("svg")
        png = Image.open(io.BytesIO(cairosvg.svg2png(bytestring=result.svg.encode()))).convert("RGBA")
        assert png.getchannel("A").getbbox()
        assert cairosvg.svg2pdf(bytestring=result.svg.encode()).startswith(b"%PDF")


@pytest.mark.parametrize(
    ("source", "answer"),
    [
        ("clamp(-2,0,4)", 0),
        ("round(abs(-2.4))", 2),
        ("3**2//4%2", 0),
        ("max(1,$x) if 0<$x<=3 and not False else 4", 3),
        ("1 or 0", True),
        ("min(8, 4)/2+4*2-1", 9),
    ],
)
def test_expression(source, answer):
    assert expression(source, {"x": 3}) == answer


@pytest.mark.parametrize("source", ["x[0]", "x.y", "open(1)", "(lambda x:x)(1)", "2**9", "1/0", "z", "!", "1" * 201])
def test_bad_expr(source):
    with pytest.raises(PackageError):
        expression(source, {})


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("id", "../x"),
        ("format", "x"),
        ("license", "GPL"),
        ("category", "other"),
        ("works_on", ["unknown"]),
        ("version", "01.0.0"),
        ("layers", []),
        ("params", [{}] * 61),
        ("shapes", {"a": {"op": "offset", "of": "a", "by": 0}}),
        ("shapes", {"x": {"op": "unknown"}}),
        ("layers", [{"type": "fill", "shape": "silhouette", "paint": "url(https://example.invalid)"}]),
        ("layers", [{"type": "image", "when": "$unknown"}]),
    ],
)
def test_bad_manifest(field, bad):
    m = manifest(ARCHIVES[0])
    m[field] = bad
    with pytest.raises(PackageError):
        validate(m)


def test_import_validation(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    m, files = store.unpack(ARCHIVES[0].read_bytes())
    for name in ("../a", "/b", "script.js", "assets/x.png"):
        with pytest.raises(PackageError):
            store.import_zip(store.zip_bytes({**files, name: b""}))
    for patch in ({"template.json": b"\xff"}, {"preview.png": b"no"}, {"template.json": b"x" * 262145}):
        with pytest.raises(PackageError):
            store.import_zip(store.zip_bytes(files | patch))
    for data in (b"", b"x" * (10 * 1024**2 + 1), store.zip_bytes({})):
        with pytest.raises(PackageError):
            store.import_zip(data)
    assert not store.root().exists()
    store.import_zip(ARCHIVES[0].read_bytes())
    assert store.list_packages() == [m]
    with pytest.raises(PackageError, match="Replace"):
        store.import_zip(ARCHIVES[0].read_bytes())
    assert store.unpack(store.download(m["id"]))[0] == m
    store.remove(m["id"])
    with pytest.raises(PackageError):
        store.load(m["id"])


def test_svg_allowlist():
    raw = (
        b'<svg onload="bad"><script>x</script><style>x</style><foreignObject/><use href="data:,a"/>'
        b'<rect fill="url(foo)"/><g><path d="M0 0Z" fill="currentColor"/></g><use href="#x"/><title>Art</title></svg>'
    )
    clean = sanitize(raw)
    for token in (b"onload", b"script", b"style", b"data:", b"foreignObject", b"url(foo)"):
        assert token not in clean
    assert b"currentColor" in clean and b"#x" in clean
    for raw in (b"<", b"<html/>", b"x" * 1048577):
        with pytest.raises(PackageError):
            sanitize(raw)


def test_distance_and_sources():
    y, x = np.ogrid[-130:131, -130:131]
    mask = x**2 + y**2 <= 100**2
    field = sdf(mask)
    for r in (-20, 20):
        assert np.sum(field <= r) == pytest.approx(np.pi * (100 + r) ** 2, rel=0.02)
    assert np.all(smooth_union(field, field + 2, 3) <= field)
    im, _ = picture()
    rgb = np.asarray(im)
    assert base_mask(rgb, "alpha", []).sum() < im.width * im.height
    assert base_mask(rgb, "rect", []).all()
    warnings = []
    assert base_mask(np.zeros_like(rgb), "remove_bg", warnings).all() and warnings
    assert 0 < base_mask(rgb, "remove_bg", []).sum() < im.width * im.height


def test_package_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite://")
    db.Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_packages(session)
        original = session.scalar(select(db.Template).where(db.Template.package_id == CLASSIC))
        original.name = "My saved preset"
        session.commit()
        data = store.download(CLASSIC)
        m, files = store.unpack(data)
        dropped = session.scalar(select(db.Template).where(db.Template.name == m["presets"][1]["name"]))
        session.delete(dropped)
        session.commit()
        m["version"] = "2.0.0"
        m["presets"].append({"name": "Brand new preset", "values": {"padding": 9}})
        files["template.json"] = json.dumps(m).encode()
        install(session, store.zip_bytes(files), "uploaded")
        seed_packages(session)
        assert session.get(db.TemplatePackage, CLASSIC).version == "2.0.0"
        assert original.name == "My saved preset"
        names = set(session.scalars(select(db.Template.name).where(db.Template.package_id == CLASSIC)))
        assert "Brand new preset" in names  # new in this version: added
        assert dropped.name not in names  # deleted by the user: stays deleted
        with pytest.raises(PackageError, match="My saved preset"):
            uninstall(session, CLASSIC)  # the user's own template blocks removal
        assert session.get(db.TemplatePackage, CLASSIC)
        session.delete(original)
        session.commit()
        uninstall(session, CLASSIC)
        assert not session.scalars(select(db.Template).where(db.Template.package_id == CLASSIC)).all()
        seed_packages(session)
        assert session.get(db.TemplatePackage, CLASSIC) is None
        install(session, data, "uploaded")
        assert session.get(db.TemplatePackage, CLASSIC)


@pytest.mark.parametrize("preset", manifest(next(BUNDLES.glob("pod.classic*")))["presets"], ids=lambda p: p["name"])
def test_classic_migration_output(preset, tmp_path, monkeypatch):
    from types import SimpleNamespace

    img, href = picture()
    monkeypatch.setattr(config, "PREVIEWS_DIR", tmp_path)
    img.save(imaging.preview_path(98), "WEBP", lossless=True)
    record = SimpleNamespace(id=98, stored_filename="sample.png", width=img.width, height=img.height)
    before, w, h = legacy_render.compose_svg(record, preset["values"], href=href, title="Field notes")
    after = compose(
        manifest(next(BUNDLES.glob("pod.classic*"))), record, preset["values"], href=href, title="Field notes"
    )
    assert (after.width, after.height) == pytest.approx((w, h))

    def pixels(svg):
        return np.asarray(Image.open(io.BytesIO(cairosvg.svg2png(bytestring=svg.encode()))).convert("RGBA")).astype(int)

    assert np.mean(np.max(abs(pixels(before) - pixels(after.svg)), axis=2) > 8) < 0.01


def test_admin_package_routes(admin_client):
    m, files = store.unpack(ARCHIVES[0].read_bytes())
    m.update(id="sample.frame.test", name="Imported frame")
    files["template.json"] = json.dumps(m).encode()
    data = store.zip_bytes(files)
    upload = {"package": ("test.podtpl", data, "application/zip")}
    assert "Installed Imported frame" in admin_client.post("/admin/packages/import", files=upload).text
    assert "Package not imported" in admin_client.post("/admin/packages/import", files=upload).text
    page = admin_client.get("/admin/templates").text
    assert "/admin/templates/new?package=sample.frame.test" in page
    assert "Shape source" in admin_client.get("/admin/templates/new?package=pod.shape.torn-paper").text
    base = "/admin/packages/" + m["id"]
    assert store.unpack(admin_client.get(base + "/download").content)[0] == m
    assert admin_client.get(base + "/preview").headers["content-type"] == "image/png"
    assert admin_client.post(base + "/remove").status_code == 400
    assert admin_client.post(base + "/remove", data={"confirm": m["id"]}).status_code == 200
    assert admin_client.get(base + "/download").status_code == 404
    assert admin_client.get(base + "/preview").status_code == 404
    assert "Choose a .podtpl" in admin_client.post("/admin/packages/import").text
    assert "Bundled packages restored" in admin_client.post("/admin/packages/restore").text


def test_assets_and_shape_operations(tmp_path):
    m = manifest(ARCHIVES[0])
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/mark.svg").write_bytes(
        b'<svg viewBox="0 0 10 10"><path fill="currentColor" d="M0 0L10 0L5 10Z"/></svg>'
    )
    m["shapes"] = {
        "disc": {"op": "ellipse", "cx": 50, "cy": 50, "rx": 35, "ry": 32},
        "opened": {"op": "close", "of": "disc", "radius": 2},
        "whole": {"op": "fill_holes", "of": "opened"},
        "edge": {"op": "subtract", "of": ["image_rect", "whole"]},
    }
    asset = {"type": "asset", "src": "assets/mark.svg", "size": 6, "shape": "disc", "color": "#345678"}
    m["layers"] = [
        dict(asset, placement=s, **({"slice": [2, 2, 2, 2]} if s == "nine_slice" else {}))
        for s in ("corners", "edges", "anchor", "along", "nine_slice")
    ]
    m["layers"] += [
        {"type": "pattern", "shape": "edge", "src": "assets/mark.svg", "tile": 4, "angle": 20},
        {"type": "fill", "shape": "whole", "paint": {"radial": {"stops": [["#000000", 0], ["#ffffff", 1]]}}},
    ]
    img, href = picture()
    assert cairosvg.svg2png(bytestring=compose(validate(m), img, {}, href=href, assets=tmp_path).svg.encode())


def test_print_and_cut_registration():
    m = manifest(next(BUNDLES.glob("pod.sticker*")))
    im, href = picture("jpeg")
    values = {"shadow": False}

    def compose_at(bleed, layers):
        return compose(m, im, values, href=href, title="", px_per_mm=2, bleed_mm=bleed, layers=layers)

    print_only = compose_at(2, "print")
    cut_only = compose_at(2, "cut")
    assert print_only.width == cut_only.width
    assert print_only.height == cut_only.height
    assert 'id="CutContour"' not in print_only.svg
    assert "#ff00ff" not in print_only.svg
    assert "CutContour" in cut_only.svg and "<image" not in cut_only.svg
    assert print_only.width - compose_at(0, "print").width == pytest.approx(8, abs=1)


@pytest.mark.slow
@pytest.mark.parametrize("archive", ARCHIVES, ids=lambda p: p.stem)
def test_preview_budget(archive):
    from time import perf_counter

    m = manifest(archive)
    img = picture("jpeg")[0].resize((1600, 1000))
    start = perf_counter()
    result = compose(m, img, {}, href="preview.webp", title="Field notes")
    assert perf_counter() - start < 0.4
    assert len(result.svg.encode()) < 3_000_000


def test_migrate_existing_database(tmp_path, monkeypatch):
    import sqlite3

    from sqlalchemy import select

    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE templates (id INTEGER PRIMARY KEY, name TEXT UNIQUE, "
        "description TEXT, params_json TEXT, created_at DATETIME)"
    )
    conn.execute(
        "INSERT INTO templates VALUES (17, 'My frame', '', ?, CURRENT_TIMESTAMP)", (json.dumps({"padding": 8}),)
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "engine", None)
    monkeypatch.setattr(db, "SessionLocal", None)
    engine = db.init_engine("sqlite:///" + str(path))
    with db.session_factory()() as session:
        seed_packages(session)
        seed_packages(session)
        row = session.scalar(select(db.Template).where(db.Template.id == 17))
        assert row.package_id == CLASSIC and row.params == {"padding": 8}
    engine.dispose()


def _bundle(ident):
    return manifest(next(BUNDLES.glob(ident + "-*.podtpl")))


def test_drips_hang_only_from_the_lower_edge():
    im = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    draw.rectangle((20, 20, 280, 60), fill="#3b2314")  # upper line, wider than the lower one
    draw.rectangle((100, 120, 200, 170), fill="#d9622b")
    m = _bundle("pod.shape.melting-drip")
    result = compose(m, im, {"drip_count": 12}, href="x", title="")
    colours = set(re.findall(r'<rect [^>]*fill="(#[0-9a-f]{6})"', result.svg))
    assert colours == {"#d9622b"}  # every drip comes from the lower shape, none from the upper line


def test_solid_halftone_keeps_the_image():
    img, href = picture("jpeg")
    m = _bundle("pod.effect.halftone-dissolve")
    svg = compose(m, img, {"ink": "solid"}, href=href, title="").svg
    assert "<image" in svg and "<circle" in svg


def test_liquid_blob_without_splash_is_one_piece():
    img, href = picture("jpeg")
    m = _bundle("pod.shape.liquid-blob")
    for values in ({"splash": False}, {}):
        result = compose(m, img, values, href=href, title="", layers="both")
        assert "Pieces will be cut separately" not in result.warnings


def test_photo_crop_trims_the_canvas():
    img, href = picture("jpeg")
    m = _bundle("pod.frame.photo-with-location")
    sizes = [compose(m, img, {"crop": c}, href=href, title="").width for c in (0, 5, 15)]
    assert sizes[0] > sizes[1] > sizes[2]
    assert sizes[2] < img.width
