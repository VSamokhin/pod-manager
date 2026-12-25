"""Compose an image with a vector template into a self-contained SVG, and export it."""

import io
import struct
import zlib
from typing import Any

import cairosvg
from cairosvg.surface import PNGSurface
from PIL import Image as PILImage

from . import imaging
from .packages import compose, resolve_values
from .packages.lifecycle import BUNDLES, CLASSIC
from .packages.store import unpack


def _classic():
    package, _ = unpack(next(BUNDLES.glob(f"{CLASSIC}-*.podtpl")).read_bytes())
    return package


# Existing integrations can still inspect the legacy defaults.
DEFAULT_PARAMS = resolve_values(_classic(), {})


def _color(v: str, fallback: str) -> str:
    v = (v or "").strip()
    if v.startswith("#") and len(v) in (4, 7) and all(c in "0123456789abcdefABCDEF" for c in v[1:]):
        return v
    return fallback


def normalize(params: dict | None) -> dict:
    return resolve_values(_classic(), params or {})


def compose_svg(img: Any, params: dict, *, href: str, title: str = "") -> tuple[str, float, float]:
    """Compatibility API for callers that supply classic-frame preset values."""
    source = img
    if not imaging.preview_path(img.id).is_file():
        source = PILImage.new("RGB", (img.width, img.height))
    result = compose(_classic(), source, params, href=href, title=title)
    return result.svg, result.width, result.height


def with_physical_size(svg: str, w: float, h: float, width_mm: float | None, dpi: int) -> tuple[str, float, float]:
    """Set width/height in mm on the root element. Default size = source px at `dpi`."""
    wmm = width_mm if width_mm and width_mm > 0 else w / dpi * 25.4
    hmm = wmm * h / w
    head = f'width="{w:.2f}" height="{h:.2f}"'
    return svg.replace(head, f'width="{wmm:.3f}mm" height="{hmm:.3f}mm"', 1), wmm, hmm


def with_dpi(png: bytes, dpi: int) -> bytes:
    """Put a pHYs chunk (pixels per metre) right after IHDR, replacing any existing one.

    Re-saving with Pillow would do the same but recompresses the whole image, which takes far
    longer than drawing it.
    """
    if png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("Not a PNG")
    ppm = round(dpi / 0.0254)
    body = b"pHYs" + struct.pack(">IIB", ppm, ppm, 1)
    chunk = struct.pack(">I", 9) + body + struct.pack(">I", zlib.crc32(body))
    out, pos = [png[:33], chunk], 33  # signature (8) + IHDR (4 + 4 + 13 + 4)
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        end = pos + 12 + length
        if png[pos + 4 : pos + 8] != b"pHYs":
            out.append(png[pos:end])
        pos = end
    return b"".join(out)


def raster(svg: str, width: int, height: int) -> bytes:
    """PNG of the SVG at the given pixel size, drawn by Cairo like every download."""
    return cairosvg.svg2png(bytestring=svg.encode(), output_width=width, output_height=height, unsafe=False)


class _PixelSurface(PNGSurface):
    """Draws like CairoSVG's PNG output but hands over the pixels, so the caller picks the compression."""

    def finish(self) -> None:
        self.cairo.flush()
        size = (self.cairo.get_width(), self.cairo.get_height())
        # Cairo keeps premultiplied BGRA in native byte order: little-endian on x86-64 and ARM64.
        pixels = PILImage.frombuffer(
            "RGBA", size, bytes(self.cairo.get_data()), "raw", "BGRa", self.cairo.get_stride(), 1
        )
        self.output(pixels)
        self.cairo.finish()


def screen(svg: str, width: int, height: int, *, draft: bool = False) -> tuple[bytes, str]:
    """The same drawing as `raster` for showing in the browser, compressed for speed instead of size."""
    out: list[PILImage.Image] = []
    _PixelSurface.convert(
        bytestring=svg.encode(), output_width=width, output_height=height, unsafe=False, write_to=out.append
    )
    buf = io.BytesIO()
    if draft:
        out[0].save(buf, "WEBP", quality=85, method=0)
        return buf.getvalue(), "image/webp"
    out[0].save(buf, "PNG", compress_level=1)
    return buf.getvalue(), "image/png"


def export(svg: str, w: float, h: float, fmt: str, width_mm: float | None, dpi: int) -> tuple[bytes, str]:
    dpi = max(36, min(1200, int(dpi or 300)))
    sized, wmm, hmm = with_physical_size(svg, w, h, width_mm, dpi)
    if fmt == "svg":
        return sized.encode(), "image/svg+xml"
    if fmt == "pdf":
        return cairosvg.svg2pdf(bytestring=sized.encode(), unsafe=False), "application/pdf"
    if fmt == "png":
        px_w = round(wmm / 25.4 * dpi)
        px_h = round(hmm / 25.4 * dpi)
        png = raster(svg, px_w, px_h)
        # Embed DPI metadata so print shops read the intended physical size.
        return with_dpi(png, dpi), "image/png"
    raise ValueError("Unknown format")
