"""Render gallery images with the same compositor as the application."""

import base64
import io
import sys
from pathlib import Path

import cairosvg
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.packages.compose import compose  # noqa: E402
from app.packages.schema import read_manifest  # noqa: E402


def sample():
    w, h = 480, 330
    y, x = np.mgrid[:h, :w]
    rng = np.random.default_rng(312)
    light = np.clip(1 - y / h, 0, 1)
    rgb = np.stack((210 + 25 * light, 158 + 42 * light, 126 + 43 * light), axis=2)
    for level, shade in [(105, [160, 135, 135]), (140, [122, 121, 132]), (171, [73, 103, 108]), (198, [49, 79, 82])]:
        ridge = level + 19 * np.sin(x / 52 + level) + 13 * np.cos(x / 27 + level) + 5 * np.sin(x / 9 + level)
        rgb[y > ridge] = shade
    lake = y > 221
    rgb[lake] = np.array([112, 152, 151]) + np.sin(y[lake, None] * 1.2 + x[lake, None] / 50) * 3
    rgb += rng.normal(0, 1.6, (h, w, 1))
    image = Image.fromarray(np.uint8(np.clip(rgb, 0, 255)))
    draw = ImageDraw.Draw(image)
    draw.ellipse((330, 40, 364, 74), fill="#fff1c8")
    return image


def render(folder, image, title, values=None):
    manifest = read_manifest((folder / "template.json").read_bytes())
    buf = io.BytesIO()
    image.save(buf, "PNG")
    href = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    result = compose(manifest, image, values or {}, href=href, title=title, layers="print", assets=folder)
    data = cairosvg.svg2png(bytestring=result.svg.encode(), output_width=600)
    with Image.open(io.BytesIO(data)) as out:
        out.thumbnail((600, 600))
        return out.copy()


if __name__ == "__main__":
    for path in sorted((ROOT / "packages").glob("*/template.json")):
        render(path.parent, sample(), "Alpine foothills").save(path.parent / "preview.png")
