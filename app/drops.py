"""Drop membership: which images are in which drop, shared by the image and drop pages and their pick dialogs."""

import math
from collections.abc import Collection, Iterable, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import Drop, DropImage, DropState, Image, PrintArea


def default_state_id(db: Session) -> int | None:
    """The state a new drop starts in: the one marked default, else the first in the list."""
    state = db.scalar(select(DropState).where(DropState.is_default.is_(True))) or db.scalar(
        select(DropState).order_by(DropState.sort_order)
    )
    return state.id if state else None


def clean_name(raw: str) -> str:
    return " ".join(raw.split())[:200]


def find_or_create(db: Session, name: str) -> tuple[Drop, bool]:
    """A drop by name (any case), or a new one in the default state. Returns the drop and whether it is new."""
    found = db.scalar(select(Drop).where(func.lower(Drop.name) == name.lower()).order_by(Drop.id.desc()).limit(1))
    if found:
        return found, False
    drop = Drop(name=name, state_id=default_state_id(db))
    db.add(drop)
    db.flush()
    return drop, True


def holds_work(item: DropImage) -> bool:
    """Goods, notes or sample photos the image has in that drop: removing the image would lose them."""
    return bool(item.goods or item.notes.strip() or item.samples)


def goods_count(drop: Drop) -> dict[str, int]:
    """How many images of the drop go on each kind of goods."""
    count: dict[str, int] = {}
    for it in drop.items:
        for g in it.goods:
            count[g.name] = count.get(g.name, 0) + 1
    return count


def image_areas(img: Image) -> list[PrintArea]:
    """The print areas set for an image, over all the drops it is in."""
    found = [a for it in img.drop_links for a in it.print_areas]
    return sorted(found, key=lambda a: (a.goods.name.lower(), a.item.drop.name.lower()))


MAX_AREA_MM = 10_000


def parse_area(width: str, height: str) -> tuple[float, float] | None:
    """Width and height in mm, or None when both are empty. Raises ValueError for anything that is not a size."""
    if not width.strip() and not height.strip():
        return None
    size = float(width), float(height)
    if not all(math.isfinite(v) and 0 < v <= MAX_AREA_MM for v in size):
        raise ValueError("not a print size")
    return size


def set_areas(db: Session, item: DropImage, sizes: dict[int, tuple[float, float] | None]) -> None:
    """Set or clear (None) the print areas of goods chosen for the item. Goods not in `sizes` keep theirs."""
    db.flush()  # an area refers to the chosen goods, so that choice has to be stored first
    db.expire(item, ["print_areas"])  # areas of goods just unticked are gone from the database
    current = item.areas_by_goods
    for goods_id, size in sizes.items():
        area = current.get(goods_id)
        if size is None:
            if area:
                item.print_areas.remove(area)
        elif area:
            area.width_mm, area.height_mm = size
        else:
            item.print_areas.append(PrintArea(goods_type_id=goods_id, width_mm=size[0], height_mm=size[1]))


def add_images_to_drop(db: Session, drop: Drop, images: Sequence[Image]) -> int:
    existing = {it.image_id for it in drop.items}
    pos = max((it.position for it in drop.items), default=0)
    added = 0
    for img in images:
        if img.id in existing:
            continue
        pos += 1
        drop.items.append(DropImage(image=img, position=pos))
        added += 1
    return added


def sync_links(
    db: Session,
    links: Iterable[DropImage],
    wanted: Collection[int],
    listed: Collection[int],
    confirmed: Collection[int],
    key: str,
) -> list[DropImage]:
    """Remove the links a pick dialog unticked; return the ones kept because they hold work nobody confirmed losing.

    `key` is the link attribute the dialog's rows stand for ("drop_id" or "image_id"). Only rows the dialog
    listed are touched, so a drop or image that appeared since the dialog was rendered is left alone.
    """
    kept: list[DropImage] = []
    for link in list(links):
        k = getattr(link, key)
        if k in wanted or k not in listed:
            continue
        if holds_work(link) and k not in confirmed:
            kept.append(link)
            continue
        db.delete(link)
    return kept
