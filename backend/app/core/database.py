import logging
import socket
from pathlib import Path
from typing import AsyncGenerator
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings

logger = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_SQLITE_URL = f"sqlite+aiosqlite:///{(_BACKEND_DIR / 'promofinder.db').as_posix()}"


class Base(DeclarativeBase):
    pass


def _resolve_database_url() -> str:
    configured = (settings.DATABASE_URL or "").strip()
    if not configured or configured.startswith("sqlite"):
        return configured or _SQLITE_URL

    parsed = urlparse(configured)
    host = parsed.hostname
    port = parsed.port or 5432
    if host:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return configured
        except OSError:
            logger.warning(
                "PostgreSQL inacessível em %s:%s; usando banco local SQLite (%s).",
                host,
                port,
                _SQLITE_URL,
            )
            return _SQLITE_URL

    return _SQLITE_URL


def _make_engine():
    db_url = _resolve_database_url()
    if db_url.startswith("sqlite"):
        return create_async_engine(
            db_url,
            echo=settings.APP_DEBUG,
            connect_args={"check_same_thread": False},
        )
    return create_async_engine(
        db_url,
        echo=settings.APP_DEBUG,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


# Lazy engine — not created at import time
_engine = None
_session_factory = None


def get_engine():
    global _engine, _session_factory
    if _engine is None:
        _engine = _make_engine()
        _session_factory = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _engine, _session_factory


def get_session_factory():
    """Return the session factory (used by background tasks)."""
    _, factory = get_engine()
    return factory


async def dispose_engine():
    """Release pooled connections before a background task's event loop closes."""
    if _engine is not None:
        await _engine.dispose()


async def init_db():
    """Create all tables if they don't exist yet."""
    import app.models.models  # noqa: F401

    engine, _ = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    _, factory = get_engine()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()