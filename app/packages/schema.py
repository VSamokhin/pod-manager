"""Manifest validation shared by package builds, imports and rendering."""

import ast
import json
import math
import re

from ..config import FONTS
from .expr import FUNCS, REF, PackageError, parse
from .fields import check_layer, check_shape, paint
from .version import precedence

_PART = re.compile(r"[a-z0-9-]+")


def valid_id(ident):
    """Package ids are 2 to 5 dot-separated parts of a-z, 0-9 and '-', the first without '-'."""
    if not isinstance(ident, str) or len(ident) > 120:
        return False
    parts = ident.split(".")
    return 2 <= len(parts) <= 5 and all(_PART.fullmatch(x) for x in parts) and "-" not in parts[0]


COLOR = re.compile(r"#[A-Fa-f0-9]{6}")
LICENSES = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0", "ISC", "CC0-1.0", "CC-BY-4.0"}
SOURCES = {"image_rect", "silhouette", "canvas"}
OPS = {
    "rect",
    "ellipse",
    "offset",
    "round",
    "close",
    "merge_islands",
    "fill_holes",
    "union",
    "intersect",
    "subtract",
    "smooth_union",
    "blur",
    "displace",
    "drips",
    "satellites",
    "band",
}
LAYERS = {"fill", "stroke", "shadow", "image", "halftone", "asset", "pattern", "text", "cut"}


def coerce(p, raw):
    kind = p["type"]
    if kind in ("number", "int", "seed"):
        num = float(raw)
        if not math.isfinite(num):
            raise ValueError
        num = max(p.get("min", -1e6), min(p.get("max", 1e6), num))
        return num if kind == "number" else int(num)
    if kind == "bool":
        return raw in (True, 1, "on", "true", "1", "yes")
    if kind == "choice" and raw not in [v["value"] for v in p["options"]]:
        raise ValueError
    if kind == "font" and raw not in FONTS:
        raise ValueError
    if kind == "color" and not COLOR.fullmatch(str(raw)):
        raise ValueError
    return str(raw)[: p.get("max_length", 200)]


def resolve_values(pkg, values):
    result = {}
    for p in pkg["params"]:
        try:
            result[p["key"]] = coerce(p, values.get(p["key"], p["default"]))
        except TypeError, ValueError:
            result[p["key"]] = p["default"]
    return result


def require(ok, path):
    if not ok:
        raise PackageError(f"{path}: invalid or unsupported value")


def validate(manifest):
    try:
        _validate(manifest)
    except (TypeError, KeyError, AttributeError, IndexError, OverflowError) as error:
        raise PackageError(f"template.json: invalid field {error}") from error
    return manifest


def _validate(m):
    require(m["format"] == "pod-template/1" and valid_id(m["id"]), "$.id/format")
    precedence(m["version"])
    require(m["license"] in LICENSES, "$.license")
    require(m["category"] in ("border", "frame", "shape", "sticker", "text", "effect"), "$.category")
    require(m["works_on"] and set(m["works_on"]) <= {"alpha", "opaque"}, "$.works_on")
    require(isinstance(m["name"], str) and m["name"].strip(), "$.name")
    params, shapes, layers = m["params"], m["shapes"], m["layers"]
    require(isinstance(params, list) and len(params) <= 60, "$.params")
    require(isinstance(shapes, dict) and len(shapes) <= 40, "$.shapes")
    require(isinstance(layers, list) and 0 < len(layers) <= 30, "$.layers")
    names, by_key = parameter_names(params)
    require(isinstance(m["presets"], list), "$.presets")
    for field in ("author", "description"):
        require(isinstance(m[field], str), "$." + field)
    require(isinstance(m["tags"], list) and all(isinstance(t, str) for t in m["tags"]), "$.tags")
    require(type(m["print"]["cut"]) is bool and 0 <= m["print"]["default_bleed_mm"] <= 20, "$.print")
    require(0 <= m["print"]["min_feature_mm"] <= 100, "$.print.min_feature_mm")
    shape_graph(shapes, by_key)
    for i, layer in enumerate(layers):
        path = f"$.layers[{i}]"
        require(layer["type"] in LAYERS, path + ".type")
        check_layer(layer, by_key, path)
        for field in ("shape", "clip"):
            if layer.get(field):
                require(layer[field] in SOURCES | shapes.keys(), path + "." + field)
        if layer["type"] in ("asset", "pattern"):
            require(re.fullmatch(r"assets/[\w.-]+\.svg", layer["src"]), path + ".src")

    for field in ("shapes", "layers", "layout"):
        references(m.get(field, {}), "$." + field, names)
    if "background" in m.get("layout", {}):
        paint(m["layout"]["background"]["paint"], by_key, "$.layout.background.paint")
    for preset in m.get("presets", []):
        require(isinstance(preset["name"], str) and preset["name"].strip(), "$.presets.name")
        vals = preset["values"]
        require(vals.keys() <= names and all(resolve_values(m, vals).get(k) == v for k, v in vals.items()), "$.presets")


def dependencies(spec, shapes, path):
    require(spec["op"] in OPS, path + ".op")
    deps = set()
    of = spec.get("of", [])
    for item in of if isinstance(of, list) else [of]:
        if isinstance(item, dict):
            deps.update(dependencies(item, shapes, path + ".of"))
        else:
            require(item in SOURCES | shapes.keys(), path + ".of")
            if item in shapes:
                deps.add(item)
    return deps


def read_manifest(data):
    if len(data) > 256 * 1024:
        raise PackageError("template.json exceeds 256 KiB")
    try:
        return validate(json.loads(data.decode("utf-8")))
    except (ValueError, RecursionError) as error:
        raise PackageError(f"template.json: {error}") from error


def parameter_names(params):
    names = {"W", "H", "u", "title", "has_alpha", "px_per_mm"}
    for i, p in enumerate(params):
        path = f"$.params[{i}]"
        key = p["key"]
        require(re.fullmatch(r"[a-z][a-z0-9_]{0,40}", key) and key not in names, path + ".key")
        names.add(key)
        require(p["type"] in ("number", "int", "seed", "bool", "choice", "text", "font", "color"), path + ".type")
        require(p.get("max_length", 200) <= 200 and p.get("max_length", 200) >= 0, path + ".max_length")
        try:
            require(coerce(p, p["default"]) == p["default"], path + ".default")
        except ValueError as e:
            raise PackageError(path + ".default") from e
    by_key = {p["key"]: p for p in params}
    for i, p in enumerate(params):
        if "show_if" in p:
            require(p["show_if"]["key"] in by_key, f"$.params[{i}].show_if.key")
    return names, by_key


def shape_graph(shapes, by_key):
    edges = {}
    for k, s in shapes.items():
        require(k not in SOURCES, "$.shapes." + k)
        edges[k] = dependencies(s, shapes, "$.shapes." + k)
        check_shape(s, by_key, "$.shapes." + k)
    done = set()

    def visit(k, stack):
        require(k not in stack, "$.shapes." + k + " (cycle)")
        if k not in done:
            for dep in edges[k]:
                visit(dep, stack | {k})
            done.add(k)

    for k in shapes:
        visit(k, set())


def references(obj, path, names, key=""):
    if isinstance(obj, dict):
        for field, child in obj.items():
            if not field.startswith("_"):
                references(child, path + "." + field, names, field)
    elif isinstance(obj, list):
        for i, child in enumerate(obj):
            references(child, f"{path}[{i}]", names)
    elif isinstance(obj, str):
        if key in ("expr", "when"):
            tree = parse(obj)
            require(all(n.id in names | FUNCS.keys() for n in ast.walk(tree) if isinstance(n, ast.Name)), path)
        elif REF.fullmatch(obj):
            require(obj[1:] in names, path)
