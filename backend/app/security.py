import hashlib
import secrets
import time
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .db import new_id, now, session_scope
from .models import RateCounter, RefreshToken, User

_hasher = PasswordHasher()
# Verified against when the account does not exist, so timing does not reveal it.
_DUMMY_HASH = _hasher.hash("not-a-real-password")

ROLES = {"staff": 1, "manager": 2, "admin": 3, "owner": 4}


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, hashed: str | None) -> bool:
    try:
        return _hasher.verify(hashed or _DUMMY_HASH, password) and hashed is not None
    except (Argon2Error, InvalidHashError):
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def access_token(user: User) -> str:
    s = get_settings()
    return jwt.encode(
        {"sub": user.id, "org": user.org_id,
         "exp": now() + timedelta(minutes=s.access_token_minutes)},
        s.jwt_secret, algorithm="HS256",
    )  # fmt: skip


def read_access_token(token: str) -> dict:
    return jwt.decode(
        token, get_settings().jwt_secret, algorithms=["HS256"],
        options={"require": ["sub", "org", "exp"]},
    )  # fmt: skip


async def issue_refresh(db: AsyncSession, user: User, family: str | None = None) -> str:
    raw = new_token()
    db.add(RefreshToken(
        org_id=user.org_id, user_id=user.id, family=family or new_id(), token_hash=digest(raw),
        expires_at=now() + timedelta(days=get_settings().refresh_token_days),
    ))  # fmt: skip
    return raw


async def hit(key: str, limit: int, window_seconds: int) -> bool:
    """Fixed-window rate limit shared by every API replica. True means allowed."""
    window = int(time.time()) // window_seconds * window_seconds
    key = key if len(key) <= 160 else digest(key)
    where = (RateCounter.key == key, RateCounter.window == window)
    async with session_scope(system=True) as db:
        for _ in range(2):
            count = await db.scalar(
                update(RateCounter).where(*where).values(count=RateCounter.count + 1)
                .returning(RateCounter.count).execution_options(synchronize_session=False)
            )  # fmt: skip
            if count is None:
                try:
                    await db.execute(insert(RateCounter).values(key=key, window=window, count=1))
                    count = 1
                except IntegrityError:
                    await db.rollback()
                    continue
            await db.commit()
            return count <= limit
    return False


async def find_login(db: AsyncSession, identifier: str) -> User | None:
    column = User.email if "@" in identifier else User.phone
    return await db.scalar(select(User).where(column == identifier))
