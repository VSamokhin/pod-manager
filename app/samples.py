"""Photos of printed samples: one image of a drop on one kind of goods."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from PIL import Image as PILImage
from PIL import ImageOps
from sqlalchemy import event
from sqlalchemy.orm import Session, object_session

from . import config
from .db import DropImage, GoodsType, SamplePhoto, User

# What every browser can show, by Pillow's format name. The content decides, not the file name.
FORMATS = {"JPEG": (".jpg", "image/jpeg"), "PNG": (".png", "image/png"), "WEBP": (".webp", "image/webp")}


class SampleError(ValueError):
    """A photo that cannot be used; the message is shown to the person."""


def original_path(stored: str) -> Path:
    return config.SAMPLES_DIR / stored


def thumb_path(stored: str) -> Path:
    return config.SAMPLES_DIR / f"{Path(stored).stem}-thumb.webp"


def add(db: Session, item: DropImage, goods: GoodsType, upload: Any, filename: str, user: User) -> SamplePhoto:
    """Store a photo and its thumbnail. `upload` is a binary file object."""
    name = filename[:255]
    try:
        with PILImage.open(upload, formats=list(FORMATS)) as im:
            ext, mime = FORMATS[im.format or ""]
            thumb = ImageOps.exif_transpose(im)
            thumb.thumbnail((config.THUMB_SIZE, config.THUMB_SIZE))
            if thumb.mode not in ("RGB", "RGBA"):
                thumb = thumb.convert("RGB")
    except Exception as exc:
        raise SampleError(f"{name}: not a readable JPG, PNG or WebP photo.") from exc
    stored = f"{uuid4().hex}{ext}"
    thumb.save(thumb_path(stored), "WEBP", quality=80)
    upload.seek(0)
    original_path(stored).write_bytes(upload.read())
    photo = SamplePhoto(goods=goods, original_filename=name, stored_filename=stored, mime=mime, uploaded_by=user)
    item.samples.append(photo)
    return photo


def groups(item: DropImage) -> list[tuple[GoodsType | None, list[SamplePhoto]]]:
    """An item's photos by goods: every chosen kind (also without photos), then kinds that only have photos."""
    kinds: list[GoodsType | None] = [*sorted(item.goods, key=lambda g: g.name.lower())]
    kinds.extend(dict.fromkeys(p.goods for p in item.samples if p.goods not in kinds))
    return [(g, [p for p in item.samples if p.goods is g]) for g in kinds]


# A photo goes with its drop, image or drop item too, so its files are removed wherever the row is deleted from,
# and only once that is committed.
_GONE = "deleted_sample_files"


@event.listens_for(SamplePhoto, "after_delete")
def _row_deleted(_mapper: Any, _connection: Any, photo: SamplePhoto) -> None:
    if (session := object_session(photo)) is not None:
        session.info.setdefault(_GONE, []).append(photo.stored_filename)


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    for stored in session.info.pop(_GONE, []):
        original_path(stored).unlink(missing_ok=True)
        thumb_path(stored).unlink(missing_ok=True)


@event.listens_for(Session, "after_rollback")
def _rolled_back(session: Session) -> None:
    session.info.pop(_GONE, None)
