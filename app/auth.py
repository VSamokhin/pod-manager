import logging
import os
import secrets

import bcrypt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import AppMeta, DropState, GoodsType, User, get_db

log = logging.getLogger("pod")


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


class LoginRequiredError(Exception):
    pass


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if not user or not user.is_active:
        request.session.clear()
        raise LoginRequiredError()
    request.state.user = user
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admins only")
    return user


DEFAULT_STATES = [
    ("Future", "#3b82f6", 10, True),
    ("Test print", "#d97706", 15, False),  # test prints of the artwork on different goods
    ("Released", "#16a34a", 20, False),
    ("Parked", "#9ca3af", 30, False),
]

TEST_PRINT_KEY = "drop_state_test_print"

DEFAULT_GOODS = [
    ("T-shirt", 300, 400),
    ("Hoodie", 300, 400),
    ("Poster A3", 297, 420),
    ("Mug", 200, 85),
    ("Sticker", 100, 100),
    ("Tote bag", 300, 350),
]


def seed(db: Session) -> None:
    from .packages.lifecycle import seed_packages

    if not db.scalar(select(User).limit(1)):
        username = os.environ.get("POD_ADMIN_USERNAME", "admin")
        password = os.environ.get("POD_ADMIN_PASSWORD")
        if not password:
            password = secrets.token_urlsafe(12)
            log.warning("=" * 60)
            log.warning("Created initial admin user '%s' with password: %s", username, password)
            log.warning("Change it after first login (Admin > Users).")
            log.warning("=" * 60)
        db.add(User(username=username, password_hash=hash_password(password), role="admin"))
    if not db.scalar(select(DropState).limit(1)):
        for name, color, order, default in DEFAULT_STATES:
            db.add(DropState(name=name, color=color, sort_order=order, is_default=default))
        db.merge(AppMeta(key=TEST_PRINT_KEY, value="1"))
    elif not db.get(AppMeta, TEST_PRINT_KEY):
        # Once for installs seeded before "Test print" existed; if an admin deletes it later, it stays deleted.
        if not db.scalar(select(DropState).where(func.lower(DropState.name) == "test print")):
            db.add(DropState(name="Test print", color="#d97706", sort_order=15, is_default=False))
        db.merge(AppMeta(key=TEST_PRINT_KEY, value="1"))
    if not db.scalar(select(GoodsType).limit(1)):
        for name, w, h in DEFAULT_GOODS:
            db.add(GoodsType(name=name, print_width_mm=w, print_height_mm=h))
    db.commit()
    seed_packages(db)
