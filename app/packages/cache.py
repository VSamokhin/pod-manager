"""Cache immutable geometry for repeated preview/export of the same stored image."""

import copy
import json
from functools import lru_cache

from PIL import Image

from .. import imaging
from .expr import REF
from .geometry import Graph


@lru_cache(maxsize=4)
def preview(image_id, filename, modified):
    with Image.open(imaging.preview_path(image_id)) as src:
        return src.convert("RGBA")


def _build(draft, image_id, filename, modified, package_id, version, specs, values, source):
    graph = Graph(preview(image_id, filename, modified), dict(values), json.loads(specs), source, [], draft)
    for name in graph.shapes:
        graph.get(name)
    return graph


@lru_cache(maxsize=2)
def geometry(*key):
    return _build(False, *key)


@lru_cache(maxsize=2)  # apart from the full-size ones, so a drag does not push those out
def draft_geometry(*key):
    return _build(True, *key)


def for_record(img, pkg, env, source, warnings, draft=False):
    modified = imaging.preview_path(img.id).stat().st_mtime_ns
    specs = json.dumps(pkg["shapes"], sort_keys=True)
    keys = set(REF.findall(specs)) | {"W", "H", "u"}
    values = tuple(sorted((key, env[key]) for key in keys))
    build = draft_geometry if draft else geometry
    cached = build(img.id, img.stored_filename, modified, pkg["id"], pkg["version"], specs, values, source)
    graph = copy.copy(cached)
    warnings.extend(graph.warnings)
    graph.warnings = warnings
    # The traced outlines stay shared with the cached graph: they depend only on what the cache key holds.
    return graph
