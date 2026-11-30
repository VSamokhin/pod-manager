"""Rebuild vector decorations from local geometry and paint attributes."""

import re
from xml.etree import ElementTree as ET  # nosec B405 - serialization only; parsing uses defusedxml

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from .expr import PackageError

TAGS = {
    "svg",
    "g",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "defs",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "mask",
    "use",
    "symbol",
    "title",
    "desc",
}
ATTRS = {
    "id",
    "viewBox",
    "x",
    "y",
    "width",
    "height",
    "rx",
    "ry",
    "r",
    "cx",
    "cy",
    "x1",
    "x2",
    "y1",
    "y2",
    "fx",
    "fy",
    "d",
    "points",
    "transform",
    "fill",
    "stroke",
    "fill-rule",
    "stroke-width",
    "stroke-linecap",
    "stroke-linejoin",
    "opacity",
    "fill-opacity",
    "stroke-opacity",
    "gradientUnits",
    "gradientTransform",
    "offset",
    "stop-color",
    "stop-opacity",
    "clip-path",
    "mask",
    "href",
    "preserveAspectRatio",
}
LOCAL = re.compile(r"url\(#[A-Za-z_][\w.-]*\)")


def sanitize(data):
    if len(data) > 1024 * 1024:
        raise PackageError("asset exceeds 1 MiB")
    try:
        root = fromstring(data)

        def clean(node):
            tag = node.tag.rsplit("}", 1)[-1]
            if tag not in TAGS:
                return None
            out = ET.Element(tag)
            for key, val in node.attrib.items():
                attr = key.rsplit("}", 1)[-1]
                if attr not in ATTRS or (attr == "href" and not re.fullmatch(r"#[\w.-]+", val)):
                    continue
                if attr in {"fill", "stroke", "stop-color", "clip-path", "mask"} and not (
                    re.fullmatch(r"#[a-fA-F0-9]{3,8}|[a-zA-Z]+", val) or LOCAL.fullmatch(val)
                ):
                    continue
                if attr == "href":
                    out.set("{http://www.w3.org/1999/xlink}href", val)
                else:
                    out.set(attr, val)
            if tag in {"title", "desc"}:
                out.text = node.text
            for child in node:
                kept = clean(child)
                if kept is not None:
                    out.append(kept)
            return out

        result = clean(root)
        if result is None or result.tag != "svg":
            raise PackageError("asset root must be svg")
        result.set("xmlns", "http://www.w3.org/2000/svg")
        return ET.tostring(result)
    except (ET.ParseError, DefusedXmlException, RecursionError) as error:
        raise PackageError("invalid SVG asset") from error
