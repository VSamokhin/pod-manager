"""Tags derived from the file itself: what kind of image it is, plus transparency and orientation.

Each rule is mapped to at most one tag from the managed list (Tag.auto_rule). Admins can point a rule at any tag
or switch it off by leaving it unassigned; deleting the tag switches the rule off too.

Image types (SOA-132) are told apart by cheap checks only, never by analysing the full image:

* photo or artwork, digital or analog: the original's metadata (EXIF camera make/model and exposure data,
  scanner or film-scan software, art and AI tools in EXIF/XMP/PNG text), then transparency and the file format.
* colour or black & white: the colour mode and ICC profile of the original, else a look at the stored
  thumbnail (at most 400 px) for colour saturation, which also catches toned prints such as sepia.

A rule only fires when its signal is there, so an image can end up with none of the type tags.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import numpy as np
from PIL import Image as PILImage
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import imaging
from .db import AppMeta, Image, Tag
from .tags import DEFAULT_COLOR, find

# key -> (description shown to admins, tag name created on first start or None to leave the rule off)
RULES: dict[str, tuple[str, str | None]] = {
    "artwork": ("Artworks: SVGs, and raster files made in art or AI tools, transparent or flat-colour", "artwork"),
    "photo": ("Photos: camera or scanner metadata, or a JPEG/TIFF with no sign of artwork", "photo"),
    "digital": ("Digital photos (camera metadata)", "digital"),
    "analog": ("Analog photos: film and print scans (scanner or film-scan software)", "analog"),
    "color": ("In colour", "color"),
    "bw": ("Black & white, or toned monochrome such as sepia", "black & white"),
    "transparent": ("Raster files with a transparent background", "transparent"),
    "vector": ("Vector files (SVG)", None),
    "raster": ("Raster files (JPG, PNG, …)", None),
    "landscape": ("Wider than tall", None),
    "portrait": ("Taller than wide", None),
    "square": ("Square (within 5 %)", None),
}
SEEDED_KEY = "auto_tags_seeded"
# Version of the default rule set. 1: vector→artwork, raster→photo, transparent. 2: image types (SOA-132).
VERSION_KEY = "auto_tags_version"
VERSION = 2

# Matched against camera make/model, software and XMP creator tool, lower-cased.
SCANNER_HINTS = (
    "scan",  # Epson Scan, VueScan, CanoScan, Nikon Scan, DiMAGE Scan, ScanGear, Adobe Scan …
    "silverfast",
    "perfection",  # Epson Perfection flatbeds
    "opticfilm",
    "plustek",
    "reflecta",
    "pacific image",
    "noritsu",
    "frontier",
    "sp-3000",
    "sp-500",
    "flextight",
    "imacon",
    "pakon",
    "negative lab pro",
    "filmlab",
    "smartconvert",
    "negmaster",
)
ART_HINTS = (
    "illustrator",
    "inkscape",
    "procreate",
    "krita",
    "affinity designer",
    "clip studio",
    "painttool sai",
    "paint tool sai",
    "medibang",
    "coreldraw",
    "corel painter",
    "rebelle",
    "ibis paint",
    "ibispaint",
    "vectornator",
    "linearity",
    "canva",
    "figma",
    "midjourney",
    "dall-e",
    "dall·e",
    "stable diffusion",
    "comfyui",
    "firefly",
    "novelai",
    "ideogram",
    "leonardo.ai",
)
# IPTC digital source types for generated media; written into XMP by most AI image tools.
AI_SOURCE_TYPES = ("trainedalgorithmicmedia", "compositesynthetic", "algorithmicmedia")
AI_PNG_KEYS = ("parameters", "prompt", "workflow")  # Automatic1111 / ComfyUI text chunks

GRAY_MODES = {"1", "L", "LA", "I", "I;16", "I;16B", "I;16L", "I;16N", "F"}
PHOTO_FORMATS = {"JPEG", "MPO", "TIFF"}
ART_FORMATS = {"PNG", "GIF", "BMP"}
EXIF_IFD = 0x8769
CAMERA_EXIF_TAGS = (0x829A, 0x829D, 0x8827, 0x920A, 0xA434)  # exposure time, f-number, ISO, focal length, lens
MAKE, MODEL, SOFTWARE, HOST = 0x010F, 0x0110, 0x0131, 0x013C


@dataclass(frozen=True)
class FileInfo:
    """What the original's header says, read without decoding the pixels."""

    format: str = ""
    mode: str = ""
    gray_profile: bool = False
    camera: bool = False  # camera make/model or exposure data
    scanner: bool = False  # scanner, film-scan lab or film-inversion software
    art_tool: bool = False  # drawing, design or AI tool, or IPTC "generated" source type
    palette: bool = False


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "ignore")
    return value if isinstance(value, str) else ""


def _xmp_tools(xmp: str) -> list[str]:
    """CreatorTool and history softwareAgent values from an XMP packet (attribute or element form)."""
    return re.findall(r'(?:CreatorTool|softwareAgent)(?:="|>)([^"<]{1,200})', xmp)


def read_file_info(path: Path) -> FileInfo:
    try:
        with PILImage.open(path) as im:
            exif = im.getexif()
            details = exif.get_ifd(EXIF_IFD)
            xmp = _text(im.info.get("xmp")) or _text(im.info.get("XML:com.adobe.xmp"))
            icc = im.info.get("icc_profile")
            png_keys = {k.lower() for k in im.info if isinstance(k, str)}
            fmt, mode = im.format or "", im.mode
    except Exception:  # noqa: BLE001 - unreadable or exotic header: no metadata signal
        return FileInfo()
    make, model = _text(exif.get(MAKE)).strip(), _text(exif.get(MODEL)).strip()
    tools = " | ".join([make, model, _text(exif.get(SOFTWARE)), _text(exif.get(HOST)), *_xmp_tools(xmp)]).lower()
    scanner = any(h in tools for h in SCANNER_HINTS)
    art = (
        any(h in tools for h in ART_HINTS)
        or any(t in xmp.lower() for t in AI_SOURCE_TYPES)
        or bool(png_keys & set(AI_PNG_KEYS))
    )
    camera = bool(make or model) or any(t in details for t in CAMERA_EXIF_TAGS)
    gray_profile = isinstance(icc, bytes) and icc[16:20] == b"GRAY"
    return FileInfo(fmt, mode, gray_profile, camera, scanner, art, palette=mode in ("P", "PA", "1"))


def has_transparency(image_id: int) -> bool:
    """True when the stored preview has pixels that are not (almost) fully opaque."""
    path = imaging.preview_path(image_id)
    if not path.exists():
        return False
    with PILImage.open(path) as im:
        if "A" not in im.getbands():
            return False
        lo, _hi = cast(tuple[int, int], im.getchannel("A").getextrema())
        return lo < 250


def tone_of_pixels(im: PILImage.Image) -> str | None:
    """'bw' or 'color' from a small image; None when there is next to nothing opaque to look at.

    Black & white means hardly any pixel has colour (the 98th percentile of chroma, max - min of R/G/B, is low),
    or the image is tinted in one hue only and stays weakly saturated: sepia, selenium, cyanotype, or a
    B&W negative scanned in RGB with a colour cast.
    """
    rgba = np.asarray(im.convert("RGBA"), dtype=np.int16).reshape(-1, 4)
    px = rgba[rgba[:, 3] >= 128][:, :3]
    if len(px) < 64:
        return None
    chroma = px.max(axis=1) - px.min(axis=1)
    if np.percentile(chroma, 98) <= 24:
        return "bw"
    # Toned prints: nearly every mid-tone pixel carries the same moderate tint.
    luma = px.mean(axis=1)
    mid = (luma > 24) & (luma < 232)
    tinted = px[mid & (chroma > 8)].astype(np.float64)
    if len(tinted) >= 0.8 * max(int(mid.sum()), 1) and np.percentile(chroma, 95) <= 96:
        r, g, b = tinted[:, 0], tinted[:, 1], tinted[:, 2]
        angle = np.arctan2(np.sqrt(3) * (g - b), 2 * r - g - b)  # hue angle
        if np.hypot(np.cos(angle).mean(), np.sin(angle).mean()) >= 0.97:  # all one hue
            return "bw"
    return "color"


def detect_tone(img: Image, info: FileInfo | None) -> str | None:
    if info is not None and (info.mode in GRAY_MODES or info.gray_profile):
        return "bw"
    for path in (imaging.thumb_path(img.id), imaging.preview_path(img.id)):
        if path.exists():
            try:
                with PILImage.open(path) as im:
                    return tone_of_pixels(im)
            except Exception:  # noqa: BLE001 - a damaged thumbnail is no reason to fail an upload
                return None
    return None


def detect_raster_type(info: FileInfo, transparent: bool) -> tuple[str | None, str | None]:
    """(photo | artwork | None, digital | analog | None) for a raster original, strongest signal first."""
    if info.scanner:
        return "photo", "analog"
    if info.art_tool:
        return "artwork", None
    if info.camera:
        return "photo", "digital"
    if transparent or info.palette or info.format in ART_FORMATS:
        return "artwork", None
    if info.format in PHOTO_FORMATS:
        return "photo", None
    return None, None


def matching_rules(img: Image) -> set[str]:
    if img.parent_id is not None:  # template renders inherit the original's tags instead
        return set()
    found: set[str] = set()
    info: FileInfo | None = None
    if img.kind == "vector":
        found |= {"vector", "artwork"}
    elif img.kind == "raster":
        found.add("raster")
        transparent = bool(img.has_preview and has_transparency(img.id))
        if transparent:
            found.add("transparent")
        info = read_file_info(imaging.original_path(img.stored_filename)) if img.stored_filename else FileInfo()
        medium, capture = detect_raster_type(info, transparent)
        found |= {r for r in (medium, capture) if r}
    if img.kind in ("vector", "raster") and img.has_preview and (tone := detect_tone(img, info)):
        found.add(tone)
    if img.width and img.height:
        ratio = img.width / img.height
        found.add("square" if abs(ratio - 1) <= 0.05 else "landscape" if ratio > 1 else "portrait")
    return found


def rule_tags(db: Session) -> dict[str, Tag]:
    return {t.auto_rule: t for t in db.scalars(select(Tag).where(Tag.auto_rule.is_not(None))).all() if t.auto_rule}


def apply(db: Session, img: Image, mapping: dict[str, Tag] | None = None) -> int:
    """Add the tags of all matching rules to the image. Returns how many were added."""
    mapping = rule_tags(db) if mapping is None else mapping
    added = 0
    for rule in sorted(matching_rules(img)):
        tag = mapping.get(rule)
        if tag is not None and tag not in img.tags:
            img.tags.append(tag)
            added += 1
    return added


def apply_all(db: Session) -> int:
    mapping = rule_tags(db)
    added = sum(apply(db, img, mapping) for img in db.scalars(select(Image)).all()) if mapping else 0
    db.commit()
    return added


def assign(db: Session, tag: Tag, rule: str) -> None:
    """Point `rule` at `tag` (moving it away from any other tag); an empty or unknown rule clears the tag's rule."""
    if rule not in RULES:
        tag.auto_rule = None
        return
    for other in db.scalars(select(Tag).where(Tag.auto_rule == rule, Tag.id != tag.id)).all():
        other.auto_rule = None
    tag.auto_rule = rule


def _seed_default_tags(db: Session) -> None:
    """Create the default tag of every rule that no tag holds yet (an existing tag of that name is reused)."""
    taken = set(rule_tags(db))
    for rule, (_label, name) in RULES.items():
        if name is None or rule in taken:
            continue
        tag = find(db, name)
        if tag is None:
            tag = Tag(name=name, color=DEFAULT_COLOR)
            db.add(tag)
        if tag.auto_rule is None:
            tag.auto_rule = rule
    db.flush()


def _upgrade_from_v1(db: Session) -> None:
    """Version 1 tagged every SVG "artwork" and every raster file "photo". Move those default tags onto the
    new type rules, and take "photo" off raster images that are now recognised as artworks. Tags an admin
    renamed or re-pointed are left alone."""
    mapping = rule_tags(db)
    artwork, photo = mapping.get("vector"), mapping.get("raster")
    if artwork is not None and artwork.name.casefold() == "artwork" and "artwork" not in mapping:
        artwork.auto_rule = "artwork"
    if photo is None or photo.name.casefold() != "photo" or "photo" in mapping:
        return
    photo.auto_rule = "photo"
    db.flush()
    for img in db.scalars(select(Image).where(Image.kind == "raster", Image.tags.contains(photo))).all():
        if "artwork" in matching_rules(img):
            img.tags.remove(photo)


def seed_once(db: Session) -> None:
    """Create the default rule tags and tag the existing images, once per version of the default rule set."""
    version = db.get(AppMeta, VERSION_KEY)
    if version is not None and int(version.value or 0) >= VERSION:
        return
    if db.get(AppMeta, SEEDED_KEY) is None:
        db.add(AppMeta(key=SEEDED_KEY, value="1"))
    elif version is None:  # seeded by version 1
        _upgrade_from_v1(db)
    _seed_default_tags(db)
    if version is None:
        db.add(AppMeta(key=VERSION_KEY, value=str(VERSION)))
    else:
        version.value = str(VERSION)
    db.flush()
    apply_all(db)
