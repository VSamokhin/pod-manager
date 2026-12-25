"""Measure printer features on a mask in calibrated working pixels."""

import numpy as np
from scipy import ndimage

from .. import outline


def warnings_for(graph, cut, px_per_mm, minimum):
    """Warnings about a cut line, remembered with the geometry: a new colour does not need a new check."""
    key = (cut, px_per_mm, minimum)
    if key not in graph.checks:
        graph.checks[key] = _measure(graph, cut, px_per_mm, minimum)
    return graph.checks[key]


def _measure(graph, cut, px_per_mm, minimum):
    field = graph.get(cut)
    mask = field <= 0
    _, count = ndimage.label(mask)
    warnings = ["Pieces will be cut separately"] if count > 1 else []
    if not px_per_mm or not mask.any():
        return warnings
    unit = px_per_mm * graph.scale
    distance = ndimage.distance_transform_edt(mask)
    # A local maximum across the thinner axis estimates the local medial diameter.
    radius = max(1, round(unit / 2))
    ridge = (distance == ndimage.maximum_filter(distance, size=2 * radius + 1)) & mask
    if np.any(ridge & (2 * distance < minimum * unit)):
        warnings.append("A cut feature is narrower than the minimum print size")
    if count > 1 and ndimage.label(ndimage.distance_transform_edt(~mask) <= unit / 2)[1] < count:
        warnings.append("Gap between cut pieces is below 1 mm")
    if np.any(graph.mask & (np.abs(field) < unit)):
        warnings.append("Image content is within 1 mm of the cut line")
    for poly in outline.trace(mask, max_step=8):
        a, b = poly - np.roll(poly, 2, axis=0), np.roll(poly, -2, axis=0) - poly
        cross = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])
        radius_px = (
            np.linalg.norm(a, axis=1)
            * np.linalg.norm(b, axis=1)
            * np.linalg.norm(a + b, axis=1)
            / (2 * np.maximum(cross, 1e-8))
        )
        if np.any((cross > 1e-4) & (radius_px < unit)):
            warnings.append("A cut radius is below 1 mm")
            break
    return warnings
