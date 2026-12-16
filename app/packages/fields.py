"""Validate the operation and paint vocabulary before installing artwork."""

import re

from .expr import REF, PackageError

SHAPE_FIELDS = {
    "rect": "x y w h radius",
    "ellipse": "cx cy rx ry",
    "offset": "of by",
    "round": "of radius",
    "close": "of radius",
    "merge_islands": "of max_radius",
    "fill_holes": "of",
    "union": "of",
    "intersect": "of",
    "subtract": "of",
    "smooth_union": "of k",
    "blur": "of radius",
    "displace": "of amplitude scale octaves seed sides",
    "drips": "of count spread width_min width_max length_min length_max bulb drops seed",
    "satellites": "of count radius_min radius_max distance_min distance_max seed",
    "band": "of inner outer",
}
LAYER_FIELDS = {
    "fill": "shape paint",
    "stroke": "shape width paint",
    "shadow": "shape dx dy blur color",
    "image": "",
    "halftone": "shape band pitch angle gamma min_dot spill ink",
    "asset": "src placement size",
    "pattern": "shape src tile",
    "text": "text font size color",
    "cut": "shape",
}


def fields(obj, names, path):
    for name in names.split():
        if name not in obj:
            raise PackageError(f"{path}.{name}: required")


def checked_color(val, params, path):
    if isinstance(val, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", val):
        return
    if isinstance(val, str) and REF.fullmatch(val) and params.get(val[1:], {}).get("type") == "color":
        return
    raise PackageError(f"{path}: expected a colour")


def paint(val, params, path):
    if isinstance(val, str):
        checked_color(val, params, path)
        return
    if not isinstance(val, dict):
        raise PackageError(f"{path}: invalid paint")
    if val.get("sample") in ("edge", "dominant"):
        if val["sample"] == "edge":
            fields(val, "at", path)
        return
    if set(val) not in ({"linear"}, {"radial"}):
        raise PackageError(f"{path}: unknown paint")
    gradient = next(iter(val.values()))
    stops = gradient["stops"]
    if not 2 <= len(stops) <= 64:
        raise PackageError(f"{path}: expected 2 to 64 gradient stops")
    for col, pos in stops:
        checked_color(col, params, path)
        if not isinstance(pos, (int, float)) or not 0 <= pos <= 1:
            raise PackageError(f"{path}: invalid gradient stop")


def check_layer(layer, params, path):
    numeric_fields(layer, params, path)
    fields(layer, LAYER_FIELDS[layer["type"]], path)
    if "paint" in layer:
        paint(layer["paint"], params, path + ".paint")
    if "color" in layer:
        checked_color(layer["color"], params, path + ".color")
    if "ink" in layer and layer["ink"] != "image":
        paint(layer["ink"], params, path + ".ink")
    if layer["type"] == "asset":
        placement = layer["placement"]
        if placement not in ("along", "corners", "edges", "anchor", "nine_slice"):
            raise PackageError(f"{path}.placement: invalid placement")
        if placement == "along":
            fields(layer, "shape", path)
        if placement == "nine_slice":
            fields(layer, "slice", path)
            if len(layer["slice"]) != 4 or not all(isinstance(x, (int, float)) and x >= 0 for x in layer["slice"]):
                raise PackageError(f"{path}.slice: expected four non-negative lengths")


def check_shape(shape, params, path):
    numeric_fields(shape, params, path)
    op = shape["op"]
    fields(shape, SHAPE_FIELDS[op], path)
    if op in ("union", "intersect", "subtract", "smooth_union") and (
        not isinstance(shape["of"], list) or len(shape["of"]) < 2 or (op == "smooth_union" and len(shape["of"]) != 2)
    ):
        raise PackageError(f"{path}.of: invalid number of operands")
    if op in ("drips", "satellites"):
        count = shape["count"]
        if isinstance(count, str) and REF.fullmatch(count):
            count = params.get(count[1:], {}).get("max")
        if isinstance(count, dict) and "expr" in count:
            count = 0  # an expression is clamped to the operation limit when the shape is built
        if type(count) is not int or not 0 <= count <= (40 if op == "drips" else 24):
            raise PackageError(f"{path}.count: count exceeds operation limit")
    source = shape.get("of", [])
    for child in source if isinstance(source, list) else [source]:
        if isinstance(child, dict):
            check_shape(child, params, path + ".of")


def numeric_fields(obj, params, path):
    """Check literal and referenced field types without executing package content."""
    numeric = {
        "x",
        "y",
        "w",
        "h",
        "radius",
        "cx",
        "cy",
        "rx",
        "ry",
        "by",
        "max_radius",
        "k",
        "amplitude",
        "scale",
        "octaves",
        "count",
        "spread",
        "width_min",
        "width_max",
        "length_min",
        "length_max",
        "bulb",
        "radius_min",
        "radius_max",
        "distance_min",
        "distance_max",
        "inner",
        "outer",
        "band",
        "pitch",
        "angle",
        "gamma",
        "min_dot",
        "spill",
        "tile",
        "size",
        "rotate",
        "width",
        "dx",
        "dy",
        "blur",
        "opacity",
        "seed",
    }
    for key in numeric & obj.keys():
        val = obj[key]
        if type(val) in (float, int) and -1_000_000 <= val <= 1_000_000:
            continue
        if (
            isinstance(val, str)
            and REF.fullmatch(val)
            and params.get(val[1:], {}).get("type") in ("number", "int", "seed")
        ):
            continue
        if isinstance(val, dict) and set(val) == {"expr"} and isinstance(val["expr"], str):
            continue
        raise PackageError(f"{path}.{key}: expected a finite number or numeric expression")
