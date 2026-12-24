"""Database sessions with tenant isolation enforced in one place.

Every ORM statement that touches a `Tenant` model is filtered by the org id bound
to the session. A session with no org id refuses to run such a statement, so a
forgotten filter fails loudly instead of leaking another business's data.
"""

import os
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Table, TypeDecorator, event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, with_loader_criteria
from sqlalchemy.sql.visitors import iterate

from .config import get_settings


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    """UUIDv7 as hex: time ordered, so it doubles as a pagination cursor."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ms & ((1 << 48) - 1)) << 80 | 0x7 << 76 | ((rand >> 68) & 0xFFF) << 64
    value |= 0b10 << 62 | (rand & ((1 << 62) - 1))
    return f"{value:032x}"


class UTCDateTime(TypeDecorator):
    """Always timezone aware, including on SQLite which drops the offset."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime, int: BigInteger}


class Record:
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class Tenant(Record):
    org_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("orgs.id", ondelete="CASCADE"), index=True
    )


class TenantScopeError(RuntimeError):
    pass


@lru_cache
def _tenant_tables() -> frozenset[str]:
    return frozenset(m.local_table.name for m in Base.registry.mappers if issubclass(m.class_, Tenant))


@event.listens_for(Session, "do_orm_execute")
def _scope_statements(state):
    info = state.session.info
    if info.get("system") or state.is_column_load or state.is_relationship_load:
        return
    # Look at the tables really in the SQL. `state.all_mappers` misses statements
    # such as select(count()).select_from(Contact), which would then run unscoped.
    if not any(isinstance(e, Table) and e.name in _tenant_tables() for e in iterate(state.statement)):
        return
    org_id = info.get("org_id")
    if not org_id:
        raise TenantScopeError("Tenant data was queried without an organisation in scope")
    state.statement = state.statement.options(
        with_loader_criteria(Tenant, lambda cls: cls.org_id == org_id, include_aliases=True)
    )


@event.listens_for(Session, "before_flush")
def _scope_writes(session, _ctx, _instances):
    if session.info.get("system"):
        return
    org_id = session.info.get("org_id")
    for obj in set(session.new) | set(session.dirty) | set(session.deleted):
        if not isinstance(obj, Tenant):
            continue
        if not org_id:
            raise TenantScopeError("Tenant data was written without an organisation in scope")
        if obj.org_id is None:
            obj.org_id = org_id
        elif obj.org_id != org_id:
            raise TenantScopeError("Refusing to write another organisation's data")


def make_engine(url: str):
    if url.startswith("sqlite"):
        path = make_url(url).database
        if path and path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        eng = create_async_engine(url, connect_args={"timeout": 15})

        @event.listens_for(eng.sync_engine, "connect")
        def _pragmas(conn, _):
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return eng
    return create_async_engine(
        url, pool_size=get_settings().db_pool_size, max_overflow=get_settings().db_max_overflow, pool_pre_ping=True
    )


engine = make_engine(get_settings().database_url)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


@asynccontextmanager
async def session_scope(org_id: str | None = None, *, system: bool = False):
    """`system=True` bypasses tenant scoping: login, scheduler and job claiming only."""
    async with SessionLocal(info={"org_id": org_id, "system": system}) as session:
        yield session
