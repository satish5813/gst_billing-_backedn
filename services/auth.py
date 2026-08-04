from __future__ import annotations

import bcrypt
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import User


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode()


def authenticate(session: Session, username: str, password: str) -> User | None:
    user = session.scalar(
        select(User).where(User.username == username.strip(), User.active.is_(True))
    )
    if user and bcrypt.checkpw(password.encode("utf-8"), user.password_hash.encode()):
        return user
    return None


def create_initial_admin(session: Session, username: str, password: str) -> User:
    if session.scalar(select(User.id).limit(1)) is not None:
        raise ValueError("An administrator already exists.")
    if len(password) < 8:
        raise ValueError("Password must contain at least 8 characters.")
    user = User(
        username=username.strip(),
        password_hash=hash_password(password),
        role="Admin",
        must_change_password=False,
    )
    session.add(user)
    session.flush()
    return user
