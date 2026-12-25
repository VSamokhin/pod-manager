"""Raster distance fields in working pixels, traced back into source-image coordinates."""

from concurrent.futures import ThreadPoolExecutor
from functools import cached_property

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

from .. import imaging, outline
from .expr import PackageError, value

WORKING_PX = 1200  # longest side of the picture the shapes are computed on
DRAFT_PX = 600  # the same for a draft shown while a setting is being changed
OUTLINES_KEPT = 64  # traced outlines remembered per graph

# Distance transforms are most of the work and release the GIL, so the two halves of a field run side by side.
_halves = ThreadPoolExecutor(2, thread_name_prefix="sdf")


def sdf(mask):
    if not mask.any():
        return np.full(mask.shape, float(np.hypot(*mask.shape)), np.float32)
    outside = _halves.submit(ndimage.distance_transform_edt, ~mask)
    inside = ndimage.distance_transform_edt(mask)
    return (outside.result() - inside).astype(np.float32)


def smooth_union(a, b, k):
    return np.minimum(a, b) - np.maximum(k - np.abs(a - b), 0) ** 2 / (4 * max(k, 1e-6))


def close(field, r):
    return sdf(sdf(field <= r) <= -r) if r >= 1 else field


def noise(shape, scale, octaves, rng, grid=None):
    """Smooth random field. `grid` is the (shape, scale) the random numbers are laid out for, by default its own."""
    h, w = shape
    (gh, gw), scale = grid or (shape, scale)
    result = np.zeros(shape, np.float32)
    for i in range(min(6, max(1, int(octaves)))):
        pitch = max(2, scale / (2**i))
        grid = rng.uniform(-1, 1, (max(2, round(gh / pitch)), max(2, round(gw / pitch)))).astype(np.float32)
        result += np.asarray(Image.fromarray(grid).resize((w, h), Image.Resampling.BICUBIC)) / (2**i)
    return result / max(1e-6, float(np.max(np.abs(result))))


def lab(rgb):
    rgb = rgb.astype(float) / 255
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    xyz = linear @ np.array(
        [[0.4124564, 0.2126729, 0.0193339], [0.3575761, 0.7151522, 0.1191920], [0.1804375, 0.0721750, 0.9503041]]
    )
    t = xyz / [0.95047, 1, 1.08883]
    f = np.where(t > (6 / 29) ** 3, np.cbrt(t), t / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def base_mask(pixels, source, warnings):
    alpha = pixels[:, :, 3] > 24
    if source == "remove_bg":
        colors = lab(pixels[:, :, :3])
        r = max(1, round(min(alpha.shape) * 0.02))
        ring = np.ones_like(alpha)
        ring[r:-r, r:-r] = False
        similar = np.linalg.norm(colors - np.median(colors[ring], axis=0), axis=2) < 12
        border = np.ones_like(alpha)
        border[1:-1, 1:-1] = False
        alpha = ~ndimage.binary_propagation(border & similar, mask=similar)
        if not 0.05 <= alpha.mean() <= 0.98:
            warnings.append("Background removal was inconclusive; using the image rectangle")
            return np.ones_like(alpha)
    elif source == "rect" or (source == "auto" and np.mean(pixels[:, :, 3] < 255) < 0.005):
        return np.ones_like(alpha)
    labels, _ = ndimage.label(alpha)
    keep = np.bincount(labels.ravel()) >= alpha.size * 0.0015
    keep[0] = False
    return ndimage.binary_fill_holes(keep[labels])


class Graph:
    def __init__(self, image, env, shapes, source, warnings, draft=False):
        self.env, self.shapes, self.source, self.warnings = env, shapes, source, warnings
        self.fields = {}
        self.anchors = {}
        self.paths = {}
        self.outlines = {}
        self.checks = {}
        self.original = image
        image = image.convert("RGBA")
        image.thumbnail((WORKING_PX, WORKING_PX), Image.Resampling.BOX)
        growth = self.growth(shapes)
        self.noise_grid = None
        self.draft = draft
        if draft:
            # Random edges must look the same in the draft: lay their noise out as the full-size graph does.
            unit = min(image.size) / 100
            pad = self.padding(growth, unit)
            self.noise_grid = ((image.height + 2 * pad, image.width + 2 * pad), unit)
            image.thumbnail((DRAFT_PX, DRAFT_PX), Image.Resampling.BOX)
        self.pixels = np.asarray(image)
        self.h, self.w = self.pixels.shape[:2]
        self.scale = self.w / env["W"]
        self.unit = min(self.h, self.w) / 100
        self.pad = self.padding(growth, self.unit)
        if (self.h + 2 * self.pad) * (self.w + 2 * self.pad) > min(10_000_000, 40_000_000 // max(1, len(shapes))):
            raise PackageError("shape growth exceeds working canvas limit")
        self.mask = np.pad(base_mask(self.pixels, source, warnings), self.pad)

    @staticmethod
    def padding(growth, unit):
        return max(4, int(np.ceil(growth * unit)) + 4)

    def growth(self, shapes):
        def reach(s):
            if isinstance(s, str):
                return cache.get(s, 0) if s not in shapes or s in cache else reach(shapes[s])
            op = s["op"]
            of = s.get("of", [])
            base = max((reach(a) for a in (of if isinstance(of, list) else [of])), default=0)
            keys = {
                "drips": ["length_max", "width_max", "width_max", "width_max"],
                "satellites": ["distance_max", "radius_max"],
                "offset": ["by"],
                "round": ["radius"],
                "close": ["radius"],
                "merge_islands": ["max_radius"],
                "displace": ["amplitude"],
                "band": ["outer"],
                "smooth_union": ["k"],
                "blur": ["radius"],
            }
            return base + sum(max(0, float(value(s.get(k, 0), self.env))) for k in keys.get(op, []))

        cache = {}
        for name, s in shapes.items():
            cache[name] = reach(s)
        return max(cache.values(), default=0)

    @cached_property
    def grid(self):
        y, x = np.ogrid[: self.mask.shape[0], : self.mask.shape[1]]
        return x - self.pad + 0.5, y - self.pad + 0.5

    def get(self, name):
        if isinstance(name, dict):
            return self.operation(name)
        if name not in self.fields:
            if name == "silhouette":
                field = sdf(self.mask)
            elif name in ("image_rect", "canvas"):
                field = sdf(np.pad(np.ones((self.h, self.w), bool), self.pad))
            else:
                field = self.operation(self.shapes[name], name)
            self.fields[name] = field
        return self.fields[name]

    def operation(self, s, name=None):
        p = {k: value(v, self.env) for k, v in s.items()}
        op = p["op"]
        if self.draft and op in ("drips", "satellites"):
            return self.from_full_size(s, name)

        def length(k, default=0):
            return p.get(k, default) * self.unit

        x, y = self.grid
        if op in ("rect", "ellipse"):
            return self.primitive(op, length)
        of = p["of"]
        if isinstance(of, list):
            fields = [self.get(a) for a in of]
            return self.combine(op, fields, length("k"))
        # Drips only need to know what is inside, which the mask tells without measuring distances.
        a = np.where(self.mask, -1, 1) if op == "drips" and of == "silhouette" else self.get(of)
        if op == "offset":
            return a - length("by")
        if op == "band":
            return np.maximum(a - length("outer"), length("inner") - a)
        if op == "fill_holes":
            return sdf(ndimage.binary_fill_holes(a <= 0))
        if op == "blur":
            return sdf(
                np.asarray(Image.fromarray(np.uint8(a <= 0) * 255).filter(ImageFilter.GaussianBlur(length("radius"))))
                >= 128
            )
        if op == "close":
            return close(a, length("radius"))
        if op == "round":
            r = length("radius")
            if r < 1 or not np.any(a <= -r):
                return a
            return close(sdf(sdf(a <= -r) <= r), r)
        if op == "merge_islands":
            return self.merge(a, length("max_radius"))
        rng = np.random.default_rng(int(p.get("seed", 1)))
        if op == "displace":
            sides = p.get("sides", "all")
            d = {
                "top": abs(y),
                "bottom": abs(self.h - y),
                "top_bottom": np.minimum(abs(y), abs(self.h - y)),
                "left_right": np.minimum(abs(x), abs(self.w - x)),
            }.get(sides, 0)
            weight = np.clip(1 - d / max(1, self.unit * 25), 0, 1)
            grid = self.noise_grid and (self.noise_grid[0], p.get("scale", 3) * self.noise_grid[1])
            return a + weight * length("amplitude") * noise(a.shape, length("scale", 3), p.get("octaves", 3), rng, grid)
        if op == "satellites":
            return self.satellites(a, p, length, rng)
        return self.drips(a, p, length, rng, name)

    @cached_property
    def full_size(self):
        return Graph(self.original, self.env, self.shapes, self.source, [])

    def from_full_size(self, s, name):
        """Drips and satellites pick their places among the pixels, so a draft shrinks the full-size ones."""
        full = self.full_size
        field = full.get(name) if name else full.operation(s)
        ratio = full.w / self.w
        rows, cols = (
            np.clip((np.arange(n) + 0.5 - self.pad) * ratio + full.pad - 0.5, 0, limit - 1).round().astype(int)
            for n, limit in zip(self.mask.shape, field.shape, strict=True)
        )
        if name in full.anchors:
            self.anchors[name] = [(int(x / ratio), int(y / ratio)) for x, y in full.anchors[name]]
        return field[np.ix_(rows, cols)] / np.float32(ratio)

    def combine(self, op, fields, blend):
        if op == "smooth_union":
            return smooth_union(fields[0], fields[1], blend)
        if op == "subtract":
            return np.maximum(fields[0], -np.minimum.reduce(fields[1:]))
        return (np.minimum if op == "union" else np.maximum).reduce(fields)

    def primitive(self, op, length):
        x, y = self.grid
        if op == "rect":
            w, h = length("w"), length("h")
            r = min(length("radius"), w / 2, h / 2)
            dx, dy = np.abs(x - length("x") - w / 2) - w / 2 + r, np.abs(y - length("y") - h / 2) - h / 2 + r
            return np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r
        if op == "ellipse":
            return sdf(
                ((x - length("cx")) / max(0.01, length("rx"))) ** 2
                + ((y - length("cy")) / max(0.01, length("ry"))) ** 2
                <= 1
            )
        return None

    def merge(self, a, max_radius):
        field = a
        for r in np.arange(self.unit, max_radius + self.unit, self.unit):
            if ndimage.label(field <= 0)[1] <= 1:
                break
            field = close(a, r)
        if ndimage.label(field <= 0)[1] > 1:
            self.warnings.append("Pieces will be cut separately")
        return field

    def satellites(self, a, p, length, rng):
        x, y = self.grid
        result = np.zeros_like(a, dtype=bool)
        edge = np.argwhere((a <= 0) & ~ndimage.binary_erosion(a <= 0))
        if edge.size:
            gy, gx = np.gradient(a)
            for row, col in edge[rng.integers(len(edge), size=max(0, min(24, int(p["count"]))))]:
                d = rng.uniform(length("distance_min"), length("distance_max"))
                radius = rng.uniform(length("radius_min"), length("radius_max"))
                # Only the few pixels around the dot, not the whole canvas.
                cx, cy = col + gx[row, col] * d, row + gy[row, col] * d
                cols = slice(max(0, int(cx - radius) - 2), max(0, int(cx + radius) + 3))
                rows = slice(max(0, int(cy - radius) - 2), max(0, int(cy + radius) + 3))
                result[rows, cols] |= (x[:, cols] + self.pad - cx) ** 2 + (y[rows] + self.pad - cy) ** 2 <= radius**2
        return sdf(result)

    def drips(self, a, p, length, rng, name):
        x, y = self.grid
        result = np.zeros_like(a, dtype=bool)
        mask = a <= 0
        bottom = mask.shape[0] - 1 - np.argmax(mask[::-1], axis=0)
        cols = np.flatnonzero(mask.any(axis=0))
        anchors: list[int] = []
        if len(cols):
            # Drips hang only from the outer lower edge: columns whose lowest point is in the bottom part of
            # the shape. Otherwise lettering or a logo with gaps would drip from the inside of upper parts.
            rows = np.flatnonzero(mask.any(axis=1))
            lowest = bottom[cols].max()
            cols = cols[bottom[cols] >= lowest - 0.3 * (rows[-1] - rows[0] + 1)]
            span = np.ptp(cols) * p.get("spread", 80) / 200
            delta = max(1, round(self.w * 0.01))
            for col in rng.permutation(cols):
                if len(anchors) >= max(0, min(40, int(p["count"]))):
                    break
                if abs(col - (cols[0] + cols[-1]) / 2) > span or any(
                    abs(col - c) < 1.6 * length("width_max") for c in anchors
                ):
                    continue
                if abs(bottom[min(len(bottom) - 1, col + delta)] - bottom[max(0, col - delta)]) > 1.2 * delta:
                    continue
                anchors.append(col)
                w = rng.uniform(length("width_min"), length("width_max"))
                stem_length = length("length_min") + (length("length_max") - length("length_min")) * rng.random() ** 1.8
                # Only the columns the drip can touch, not the whole canvas.
                reach = int(w * max(0.375, p.get("bulb", 1) / 2)) + 2
                near = slice(max(0, col - reach), col + reach + 1)
                dx, dy = x[:, near] + self.pad - col, y + self.pad - bottom[col]
                part = result[:, near]
                part |= (abs(dx) <= w * 0.375) & (dy >= -w) & (dy <= stem_length)
                part |= dx**2 + (dy - stem_length) ** 2 <= (w * p.get("bulb", 1) / 2) ** 2
                if p.get("drops") and rng.random() < 0.35:
                    part |= dx**2 + (dy - stem_length - 1.5 * w) ** 2 <= (w * 0.3) ** 2
        self.anchors[name] = [(int(c - self.pad), int(bottom[c] - self.pad)) for c in anchors]
        return sdf(result)

    def trace(self, field, sharp=False):
        def fmt(p):
            return f"{(p[0] - self.pad) / self.scale:.2f},{(p[1] - self.pad) / self.scale:.2f}"

        return [
            (outline.polygon_path if sharp else outline.smooth_path)(poly, fmt) for poly in self.contours(field, sharp)
        ]

    def outline(self, name, grow=0.0):
        """Path of a shape grown by `grow` working pixels, remembered for the next render of the same geometry."""
        key = (name, float(grow))
        d = self.outlines.get(key)
        if d is None:
            d = " ".join(self.trace(self.get(name) - grow))
            # Graphs are shared between requests: a slider must not pile up outlines without end.
            if len(self.outlines) >= OUTLINES_KEPT:
                self.outlines.clear()
            self.outlines[key] = d
        return d

    def contours(self, field, sharp=False):
        """Outlines of `field <= 0` at sub-pixel precision.

        The pixel-edge loops of the mask are a staircase; once scaled up to the full image size the steps show
        as rough, jagged edges. Every vertex is therefore moved onto the zero level of a lightly smoothed distance
        field (a few Newton steps along its gradient) before the outline is simplified and fitted with curves.
        Torn edges keep their detail through a smaller smoothing radius.
        """
        smooth = ndimage.gaussian_filter(field.astype(np.float32), 0.6 if sharp else 1.6)
        gy, gx = np.gradient(smooth)
        polys = []
        for loop in outline.trace(field <= 0, tolerance=0.3, max_step=2):
            # Loop vertices are pixel corners; field samples sit at pixel centres.
            pts = loop.copy()
            for _ in range(4):
                at = [pts[:, 1] - 0.5, pts[:, 0] - 0.5]
                d = ndimage.map_coordinates(smooth, at, order=1, mode="nearest")
                vx = ndimage.map_coordinates(gx, at, order=1, mode="nearest")
                vy = ndimage.map_coordinates(gy, at, order=1, mode="nearest")
                norm = np.maximum(vx * vx + vy * vy, 0.05)
                step = np.clip(d / norm, -0.75, 0.75)
                pts[:, 0] -= step * vx
                pts[:, 1] -= step * vy
            simple = outline._simplify_closed(pts, 0.12 if sharp else 0.3)
            if len(simple) >= 3:
                polys.append(outline._densify(simple, 12))
        return polys

    def path(self, name):
        spec = self.shapes.get(name, {})
        if (
            name not in self.paths
            and spec.get("trace") == "classic"
            and spec["op"] == "offset"
            and spec["of"] == "silhouette"
        ):
            self.paths[name] = imaging.trace_contour(
                self.original,
                int(self.env["W"]),
                round(value(spec["by"], self.env) * self.env["u"], 1),
                mask_max=imaging.MASK_MAX // 2 if self.draft else imaging.MASK_MAX,
            )
        if name not in self.paths:
            self.paths[name] = " ".join(self.trace(self.get(name), self.shapes.get(name, {}).get("sharp", False)))
        return self.paths[name]
