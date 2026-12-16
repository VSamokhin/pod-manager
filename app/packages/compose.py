"""Compose package layers in source pixels for both preview and print."""

import base64
import io
import math
from dataclasses import dataclass
from xml.etree import ElementTree as ET  # nosec B405 - serialization only; parsing uses defusedxml

import numpy as np
from defusedxml.ElementTree import fromstring
from PIL import Image
from scipy import ndimage

from .. import imaging
from . import cache
from .expr import PackageError, expression, value
from .geometry import Graph
from .layout import frame, rect_path
from .print_checks import warnings_for
from .schema import resolve_values
from .store import directory
from .svgsafe import sanitize


def element(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items() if v is not None})


@dataclass
class ComposeResult:
    svg: str
    width: float
    height: float
    warnings: list[str]


def color(rgb):
    return "#" + "".join(f"{int(channel):02x}" for channel in rgb[:3])


class Drawing:
    def __init__(self, graph, env, href, assets):
        self.g, self.env, self.href, self.assets = graph, env, href, assets
        self.root = ET.Element(
            "svg", {"xmlns": "http://www.w3.org/2000/svg", "xmlns:xlink": "http://www.w3.org/1999/xlink"}
        )
        self.defs = element(self.root, "defs")
        self.body = element(self.root, "g")
        self.bounds = [0.0, 0.0, env["W"], env["H"]]
        self.frame = self.text_bounds = (0.0, 0.0, env["W"], env["H"])
        self.serial = 0
        self.deferred = []

    def ident(self):
        self.serial += 1
        return f"p{self.serial}"

    def paint(self, s):
        p = value(s, self.env)
        if isinstance(p, str):
            return p
        if "sample" in p:
            pixels = self.g.pixels
            sample = pixels[pixels[:, :, 3] > 24, :3][::32].astype(float)
            if not len(sample):
                return "#555555"
            centers = sample[np.linspace(0, len(sample) - 1, 4, dtype=int)].copy()
            for _ in range(5):
                labels = ((sample[:, None] - centers) ** 2).sum(2).argmin(1)
                for i in range(4):
                    if np.any(labels == i):
                        centers[i] = sample[labels == i].mean(0)
            return color(centers[np.ptp(centers, axis=1).argmax()])
        kind = "linear" if "linear" in p else "radial"
        style = p[kind]
        name = self.ident()
        grad = element(self.defs, kind + "Gradient", id=name)
        if kind == "linear":
            grad.set("gradientTransform", f"rotate({value(style.get('angle', 0), self.env)} .5 .5)")
        for col, pos in style["stops"]:
            element(grad, "stop", offset=pos, stop_color=value(col, self.env))
        return f"url(#{name})"

    def include(self, field, margin=0):
        rows, cols = np.where(field <= 0)
        if len(cols):
            g = self.g
            rect = (
                (cols.min() - g.pad) / g.scale - margin,
                (rows.min() - g.pad) / g.scale - margin,
                (cols.max() + 1 - g.pad) / g.scale + margin,
                (rows.max() + 1 - g.pad) / g.scale + margin,
            )
            self.bounds = [fn(v, b) for fn, v, b in zip((min, min, max, max), rect, self.bounds, strict=True)]

    def image(self, parent, clip=None):
        attrs = {"xlink:href": self.href}
        element(
            parent,
            "image",
            x=0,
            y=0,
            width=self.env["W"],
            height=self.env["H"],
            preserveAspectRatio="none",
            clip_path=f"url(#{clip})" if clip else None,
            **attrs,
        )

    def clip(self, name):
        ident = self.ident()
        node = element(self.defs, "clipPath", id=ident)
        spec = self.g.shapes.get(name, {})
        if spec.get("op") == "rect":
            args = {
                k: value(v, self.env) * self.env["u"] for k, v in spec.items() if k in ("x", "y", "w", "h", "radius")
            }
            element(node, "rect", x=args["x"], y=args["y"], width=args["w"], height=args["h"], rx=args.get("radius", 0))
        else:
            element(node, "path", d=self.g.path(name))
        return ident

    def layer(self, spec, bleed, cut):
        p = {k: value(v, self.env) for k, v in spec.items()}
        kind = p["type"]
        g, u = self.g, self.env["u"]
        name = p.get("shape")
        group = element(self.body, "g", opacity=p.get("opacity"))
        if name == "canvas" or (kind == "text" and isinstance(p.get("anchor"), str)):
            self.deferred.append((group, p))
            return
        if name:
            field = g.get(name)
            self.include(field)
        if kind == "image":
            self.image(group, self.clip(p["clip"]) if p.get("clip") else None)
        elif kind == "fill":
            d = g.path(name)
            if bleed and cut and np.any((np.abs(field) <= 2) & (np.abs(g.get(cut)) <= 2)):
                grown = field - bleed * g.scale
                self.include(grown)
                d = " ".join(g.trace(grown))
            element(group, "path", d=d, fill=self.paint(p["paint"]))
            self.sample_edges(p, name, group)
        elif kind == "stroke":
            width = p["width"] * u
            align = p.get("align", "center")
            shift = {"center": 0, "inside": -0.5, "outside": 0.5}[align] * width * g.scale
            d = " ".join(g.trace(field - shift)) if shift else g.path(name)
            self.include(field, max(0, shift / g.scale + width / 2))
            element(group, "path", d=d, fill="none", stroke=self.paint(p["paint"]), stroke_width=width)
        elif kind == "cut":
            for i, d in enumerate("M" + part for part in g.path(name).split("M") if part):
                element(
                    group,
                    "path",
                    d=d,
                    id="CutContour" if i == 0 else f"CutContour-{i + 1}",
                    fill="none",
                    stroke="#ff00ff",
                    stroke_width=self.env["physical_scale"] * 25.4 / 72 * 0.25,
                )
        elif kind == "shadow":
            # Rasterise the soft alpha only. CairoSVG does not implement Gaussian blur filters.
            alpha = np.uint8(255 * ndimage.gaussian_filter((field <= 0).astype(np.float32), p["blur"] * g.unit))
            bitmap = Image.new("RGBA", (g.mask.shape[1], g.mask.shape[0]), p["color"])
            bitmap.putalpha(Image.fromarray(alpha))
            buffer = io.BytesIO()
            bitmap.save(buffer, "PNG")
            href = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
            element(
                group,
                "image",
                x=-g.pad / g.scale + p["dx"] * u,
                y=-g.pad / g.scale + p["dy"] * u,
                width=bitmap.width / g.scale,
                height=bitmap.height / g.scale,
                **{"xlink:href": href},
            )
            self.include(field, (max(abs(p["dx"]), abs(p["dy"])) + 3 * p["blur"]) * u)
        elif kind == "text":
            self.text(group, p)
        elif kind == "halftone":
            self.halftone(group, p)
        elif kind in ("asset", "pattern"):
            self.asset(group, p)

    def sample_edges(self, p, name, group):
        g = self.g
        if isinstance(p["paint"], dict) and p["paint"].get("sample") == "edge":
            anchors = g.anchors.get(p["paint"]["at"].split(".")[0], [])
            if anchors:
                group.set("clip-path", f"url(#{self.clip(name)})")
                ordered = sorted(anchors)
                for i, (x, y) in enumerate(ordered):
                    # A small window just above the anchor, so one stray pixel cannot set the drip's colour.
                    reach = max(4, round(g.h * 0.03))
                    side = max(2, round(g.w * 0.01))
                    window = g.pixels[max(0, y - reach) : max(1, y), max(0, x - side) : x + side + 1]
                    patch = window[..., :3].reshape(-1, 3)
                    if window.ndim == 3 and window.shape[2] == 4:
                        patch = patch[window[..., 3].reshape(-1) > 128]
                    if patch.size:
                        lo = (ordered[i - 1][0] + x) / 2 if i else -g.pad
                        hi = (ordered[i + 1][0] + x) / 2 if i + 1 < len(ordered) else g.w + g.pad
                        element(
                            group,
                            "rect",
                            x=lo / g.scale,
                            y=-g.pad / g.scale,
                            width=(hi - lo) / g.scale,
                            height=(g.h + 2 * g.pad) / g.scale,
                            fill=color(np.median(patch, axis=0)),
                        )

    def finish(self):
        for group, p in self.deferred:
            if p["type"] == "text":
                self.text(group, p)
                continue
            left, top, right, bottom = self.frame
            width = p.get("width", 0) * self.env["u"]
            r = p.get("radius", 0) * self.env["u"]
            inset = width / 2 if p.get("align") == "inside" else 0
            x, y, w, h = left + inset, top + inset, right - left - 2 * inset, bottom - top - 2 * inset
            if p["type"] == "cut":
                element(
                    group,
                    "path",
                    id="CutContour",
                    d=rect_path(x, y, w, h, r),
                    fill="none",
                    stroke="#ff00ff",
                    stroke_width=self.env["physical_scale"] * 25.4 / 72 * 0.25,
                )
            elif p["type"] == "stroke":
                element(
                    group,
                    "rect",
                    x=x,
                    y=y,
                    width=w,
                    height=h,
                    rx=max(0, r - inset),
                    fill="none",
                    stroke=self.paint(p["paint"]),
                    stroke_width=width,
                )
            else:
                element(group, "rect", x=x, y=y, width=w, height=h, rx=r, fill=self.paint(p["paint"]))

    def text(self, group, p):
        text = p["text"].replace("{title}", self.env["title"]).strip()
        if not text:
            return
        w, h, u = self.env["W"], self.env["H"], self.env["u"]
        anchor = p.get("anchor", "bottom")
        size = min(p["size"] * u, w * 0.82 / max(1, len(text)) / 0.9)
        align = p.get("align", "middle")
        x = {"start": w * 0.09, "middle": w / 2, "end": w * 0.91}[align]
        y = {
            "top": size * 1.4,
            "bottom": h + size * 1.35,
            "overlay-top": size * 1.5,
            "overlay-bottom": h - size * 0.8,
        }.get(anchor if isinstance(anchor, str) else "", h / 2)
        if isinstance(anchor, dict):
            x = value(anchor["x"], self.env) * u
            y = value(anchor["y"], self.env) * u
            self.bounds[3] = max(self.bounds[3], y + size * 0.35)
        elif anchor in ("top", "bottom"):
            left, top, right, bottom = self.text_bounds
            x = {"start": left, "middle": (left + right) / 2, "end": right}[align]
            y = (top if anchor == "top" else bottom) + size * 0.35
        else:
            x = {"start": size * 0.5, "middle": w / 2, "end": w - size * 0.5}[align]
            y = size * 1.3 if anchor == "overlay-top" else h - size * 0.7
        element(
            group,
            "text",
            x=x,
            y=y,
            font_family=p["font"],
            font_size=size,
            font_weight=p.get("weight", "normal"),
            fill=p["color"],
            text_anchor=align,
        ).text = text

    def halftone(self, group, p):
        g = self.g
        field = g.get(p["shape"])
        pitch = max(1.0, p["pitch"] * g.unit)
        diagonal = np.hypot(*field.shape)
        limit = diagonal / math.sqrt(25000)
        if pitch < limit:
            pitch = limit
            g.warnings.append("Dot pitch increased to fit the halftone limit")
        band = max(0.01, p["band"] * g.unit)
        # Thin shapes such as lettering would dissolve completely: keep the band within reach of their strokes.
        depth = -field[field < 0]
        if depth.size:
            band = min(band, max(0.01, float(np.median(depth))))
        image_ink = p["ink"] == "image"
        ident = self.ident()
        core = " ".join(g.trace(field + band))
        if image_ink:
            dest = element(self.defs, "clipPath", id=ident)
            element(dest, "path", d=core)
        else:
            # Solid ink: the image stays inside the core and only the dissolving edge turns into ink dots.
            element(element(self.defs, "clipPath", id=ident), "path", d=core)
            self.image(group, ident)
            dest = element(group, "g", fill=self.paint(p["ink"]))
        axis = np.arange(-diagonal / 2, diagonal / 2, pitch)
        x, y = np.meshgrid(axis, axis)
        a = np.deg2rad(p["angle"])
        cols = np.rint(x * np.cos(a) - y * np.sin(a) + field.shape[1] / 2).astype(int)
        rows = np.rint(x * np.sin(a) + y * np.cos(a) + field.shape[0] / 2).astype(int)
        ok = (cols >= 0) & (cols < field.shape[1]) & (rows >= 0) & (rows < field.shape[0])
        cols, rows = cols[ok], rows[ok]
        d = field[rows, cols]
        spill = p.get("spill", 0) * g.unit
        radii = 0.575 * pitch * np.clip((spill - d) / (band + spill), 0, 1) ** p["gamma"]
        ok = (d > -band) & (d < spill) & (radii >= p["min_dot"] * g.unit)
        if self.env["px_per_mm"] and np.any(2 * radii[ok] / g.scale < 0.3 * self.env["px_per_mm"]):
            g.warnings.append("Halftone dots are smaller than 0.3 mm")
        for col, row, r in zip(cols[ok], rows[ok], radii[ok], strict=True):
            element(
                dest,
                "circle",
                cx=f"{(col - g.pad) / g.scale:.2f}",
                cy=f"{(row - g.pad) / g.scale:.2f}",
                r=f"{r / g.scale:.2f}",
            )
        if image_ink:
            self.image(group, ident)

    def asset(self, group, p):
        svg = sanitize((self.assets / p["src"]).read_bytes())
        ident = self.ident()
        symbol = fromstring(svg)
        symbol.tag = "symbol"
        symbol.set("id", ident)
        self.defs.append(symbol)
        size = p.get("size", p.get("tile", 5)) * self.env["u"]
        w, h = self.env["W"], self.env["H"]
        if size <= 0 or (p.get("placement") == "edges" and 2 * (w + h) / size > 25000):
            raise PackageError("decoration size outside supported range")

        def place(parent, x, y, angle):
            element(
                parent,
                "use",
                width=size,
                height=size,
                color=p.get("color", "#000000"),
                transform=f"translate({x} {y}) rotate({angle} {size / 2} {size / 2})",
                **{"xlink:href": "#" + ident},
            )

        if p["type"] == "pattern":
            tile = self.ident()
            node = element(
                self.defs,
                "pattern",
                id=tile,
                width=size,
                height=size,
                patternUnits="userSpaceOnUse",
                patternTransform=f"rotate({p.get('angle', 0)})",
            )
            place(node, 0, 0, 0)
            element(group, "path", d=self.g.path(p["shape"]), fill=f"url(#{tile})")
        elif p["placement"] == "corners":
            for i, (x, y) in enumerate([(0, 0), (w - size, 0), (w - size, h - size), (0, h - size)]):
                place(group, x, y, i * 90)
        elif p["placement"] == "anchor":
            place(group, w * p.get("x", 50) / 100 - size / 2, h * p.get("y", 50) / 100 - size / 2, p.get("rotate", 0))
        elif p["placement"] == "nine_slice":
            self.nine_slice(group, symbol, ident, p, w, h, size)
        elif p["placement"] == "edges":
            for x in np.linspace(0, w - size, max(1, round(w / size))):
                place(group, x, 0, 0)
                place(group, x, h - size, 180)
            for y in np.linspace(0, h - size, max(1, round(h / size))):
                place(group, 0, y, 270)
                place(group, w - size, y, 90)
        else:
            from .. import outline

            for poly in outline.trace(self.g.get(p["shape"]) <= 0):
                coords = (poly - self.g.pad) / self.g.scale
                distance = 0.0
                for a, b in zip(coords, np.roll(coords, -1, axis=0), strict=True):
                    distance += np.linalg.norm(b - a)
                    if distance >= size:
                        place(group, a[0], a[1], np.rad2deg(np.arctan2(*(b - a)[::-1])))
                        distance %= size

    def nine_slice(self, group, symbol, ident, p, w, h, size):
        x, y, vw, vh = map(float, symbol.get("viewBox", "0 0 100 100").split())
        top, right, bottom, left = p["slice"]
        sx, sy = [x, x + left, x + vw - right, x + vw], [y, y + top, y + vh - bottom, y + vh]
        factor = min(size / max(1, top, right, bottom, left), w / max(1, left + right), h / max(1, top + bottom))
        dx, dy = [0, left * factor, w - right * factor, w], [0, top * factor, h - bottom * factor, h]
        for row in range(3):
            for col in range(3):
                sw, sh = sx[col + 1] - sx[col], sy[row + 1] - sy[row]
                if min(sw, sh) <= 0:
                    continue
                patch = element(
                    group,
                    "svg",
                    x=dx[col],
                    y=dy[row],
                    width=dx[col + 1] - dx[col],
                    height=dy[row + 1] - dy[row],
                    viewBox=f"{sx[col]} {sy[row]} {sw} {sh}",
                    preserveAspectRatio="none",
                    overflow="hidden",
                )
                element(patch, "use", x=x, y=y, width=vw, height=vh, **{"xlink:href": "#" + ident})


def compose(pkg, img, values, *, href, title="", px_per_mm=None, layers="both", bleed_mm=0.0, assets=None):
    if isinstance(img, Image.Image):
        image = img
    else:
        image = cache.preview(img.id, img.stored_filename, imaging.preview_path(img.id).stat().st_mtime_ns)
    w, h = img.width, img.height
    u = min(w, h) / 100
    physical = px_per_mm or 300 / 25.4
    env = resolve_values(pkg, values)
    for p in pkg["params"]:
        if p.get("unit") == "mm":
            env[p["key"]] *= physical / u
    env.update(
        W=w,
        H=h,
        u=u,
        title=title,
        has_alpha=np.mean(np.asarray(image.convert("RGBA"))[:, :, 3] < 255) >= 0.005,
        px_per_mm=px_per_mm,
        physical_scale=physical,
    )
    warnings: list[str] = []
    source = values.get("shape_source", "auto")
    graph = (
        Graph(image, env, pkg["shapes"], source, warnings)
        if isinstance(img, Image.Image)
        else cache.for_record(img, pkg, env, source, warnings)
    )
    drawing = Drawing(graph, env, href, assets)
    if pkg.get("layout", {}).get("fit") == "shapes":
        drawing.bounds = [np.inf, np.inf, -np.inf, -np.inf]
    visible = [layer for layer in pkg["layers"] if not layer.get("when") or expression(layer["when"], env)]
    cut = next((layer["shape"] for layer in visible if layer["type"] == "cut"), None)
    for layer in visible:
        # Measure all visible artwork so the print and cut exports register.
        n = len(drawing.body)
        if layer.get("src") and drawing.assets is None:
            drawing.assets = directory(pkg["id"])
        drawing.layer(layer, physical * bleed_mm, cut)
        if (layers == "print" and layer["type"] == "cut") or (layers == "cut" and layer["type"] != "cut"):
            del drawing.body[n:]
    if ("alpha" if env["has_alpha"] else "opaque") not in pkg["works_on"]:
        warnings.append("This package was designed for " + ", ".join(pkg["works_on"]) + " images")
    if cut:
        warnings.extend(warnings_for(graph, cut, px_per_mm, pkg["print"]["min_feature_mm"]))
    if layers == "cut":
        drawing.defs.clear()
    layout = pkg.get("layout", {})
    x, y, right, bottom = frame(drawing, layout, env)
    drawing.finish()
    width, height = right - x, bottom - y
    drawing.root.attrib.update(width=f"{width:.2f}", height=f"{height:.2f}", viewBox=f"0 0 {width:.2f} {height:.2f}")
    drawing.body.set("transform", f"translate({-x:.2f} {-y:.2f})")
    bg = layout.get("background")
    if bg and layers != "cut" and ("when" not in bg or expression(bg["when"], env)):
        rect = ET.Element(
            "rect",
            {
                "width": str(width),
                "height": str(height),
                "rx": str(value(bg.get("radius", 0), env) * u),
                "fill": drawing.paint(bg["paint"]),
            },
        )
        drawing.root.insert(1, rect)
    return ComposeResult(ET.tostring(drawing.root, encoding="unicode"), width, height, list(dict.fromkeys(warnings)))
