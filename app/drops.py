"""Drop membership: which images are in which drop, shared by the image and drop pages and their pick dialogs."""

from collections.abc import Collection, Iterable, Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import Drop, DropImage, DropState, Image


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
