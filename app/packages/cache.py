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


@lru_cache(maxsize=2)
def geometry(image_id, filename, modified, package_id, version, specs, values, source):
    graph = Graph(preview(image_id, filename, modified), dict(values), json.loads(specs), source, [])
    for name in graph.shapes:
        graph.get(name)
    return graph


def for_record(img, pkg, env, source, warnings):
    modified = imaging.preview_path(img.id).stat().st_mtime_ns
    specs = json.dumps(pkg["shapes"], sort_keys=True)
    keys = set(REF.findall(specs)) | {"W", "H", "u"}
    values = tuple(sorted((key, env[key]) for key in keys))
    cached = geometry(img.id, img.stored_filename, modified, pkg["id"], pkg["version"], specs, values, source)
    graph = copy.copy(cached)
    warnings.extend(graph.warnings)
    graph.warnings = warnings
    graph.paths = graph.paths.copy()
    return graph
