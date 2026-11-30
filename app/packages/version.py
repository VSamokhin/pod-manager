"""Semantic-version precedence, including numeric prerelease identifiers."""

import re

from .expr import PackageError

PATTERN = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


def precedence(version):
    match = PATTERN.fullmatch(version)
    if not match:
        raise PackageError("$.version: invalid semantic version")
    pre = match[4]
    parts = []
    for item in pre.split(".") if pre else []:
        if item.isdecimal() and len(item) > 1 and item.startswith("0"):
            raise PackageError("$.version: invalid prerelease number")
        parts.append((0, int(item)) if item.isdecimal() else (1, item))
    return (int(match[1]), int(match[2]), int(match[3]), pre is None, tuple(parts))
