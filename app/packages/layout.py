"""Resolve the physical canvas and title anchors from measured artwork bounds."""

from .expr import expression, value


def frame(drawing, layout, env):
    unit = env["u"]
    padding = value(layout.get("padding", 0), env) * unit
    extra = value(layout.get("padding_bottom_extra", 0), env) * unit
    margin = value(layout.get("content_margin", 0), env) * unit
    left, top, right, bottom = drawing.bounds
    if layout.get("fit") != "shapes" or left > right:
        # By default the canvas always holds the whole source image; "shapes" trims it to the artwork.
        left, top = min(left, -margin), min(top, -margin)
        right, bottom = max(right, env["W"] + margin), max(bottom, env["H"] + margin)
    band = layout.get("title_band", {})
    enabled = band and ("when" not in band or expression(band["when"], env))
    band_size = value(band.get("size", 0), env) * unit if enabled else 0
    band_top = band_size if value(band.get("position", "bottom"), env) == "top" else 0
    drawing.frame = (
        left - padding,
        top - padding - band_top,
        right + padding,
        bottom + padding + extra + band_size - band_top,
    )
    drawing.text_bounds = (left, top - band_top / 2, right, bottom + extra / 2 + (band_size - band_top) / 2)
    return drawing.frame


def rect_path(x, y, w, h, r):
    r = max(0, min(w / 2, h / 2, r))
    return (
        f"M{x + r:.2f},{y:.2f}h{w - 2 * r:.2f}q{r:.2f},0 {r:.2f},{r:.2f}v{h - 2 * r:.2f}"
        f"q0,{r:.2f} {-r:.2f},{r:.2f}h{2 * r - w:.2f}q{-r:.2f},0 {-r:.2f},{-r:.2f}v{2 * r - h:.2f}"
        f"q0,{-r:.2f} {r:.2f},{-r:.2f}Z"
    )
