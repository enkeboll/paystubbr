from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        connect_args = {}
        if settings.database_url.startswith("sqlite"):
            connect_args = {"check_same_thread": False}
        _engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=not settings.database_url.startswith("sqlite"),
            connect_args=connect_args,
        )
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
        )
    return _session_factory


def reset_db_engine(database_url: str | None = None) -> None:
    """Used in tests to bind a dedicated async database engine."""
    global _engine, _session_factory
    if database_url is not None:
        get_settings().database_url = database_url
    _engine = None
    _session_factory = None


@asynccontextmanager
async def get_rls_session(
    current_user_id: str | None = None,
    *,
    system_bypass: bool = False,
) -> AsyncIterator[AsyncSession]:
    """
    Opens a transactional AsyncSession and configures PostgreSQL Row-Level Security (RLS)
    context variables (`app.current_user_id` and `app.system_bypass`) via `SET LOCAL` so they
    are strictly scoped to the current transaction and can never leak across pooled connections.
    """
    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            dialect = session.bind.dialect.name if session.bind else ""
            if dialect == "postgresql":
                await session.execute(
                    text("SELECT set_config('app.current_user_id', :uid, true)"),
                    {"uid": current_user_id or ""},
                )
                await session.execute(
                    text("SELECT set_config('app.system_bypass', :bypass, true)"),
                    {"bypass": "on" if system_bypass else "off"},
                )
            yield session
