# src/utils/db.py
# ─────────────────────────────────────────────────────────────────────────────
# Async SQLAlchemy engine + session factory for the Hook Mining Engine.
# All database access in this project goes through this module.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool

from config.settings import get_settings

logger = logging.getLogger("hook_mining.library")

# ── Engine factory ────────────────────────────────────────────────────────────

def _build_engine() -> AsyncEngine:
    """
    Build and configure the async SQLAlchemy engine.

    Connection pool is tuned for production:
    - pool_size: steady-state connections kept alive
    - max_overflow: burst connections allowed beyond pool_size
    - pool_timeout: how long to wait for a connection from pool
    - pool_recycle: recycle connections older than 30 min (prevents stale conn issues)
    - pool_pre_ping: validates connection before use (handles DB restarts gracefully)
    """
    settings = get_settings()

    engine = create_async_engine(
        str(settings.DATABASE_URL),
        poolclass=AsyncAdaptedQueuePool,
        pool_size=settings.DATABASE_POOL_SIZE,
        max_overflow=settings.DATABASE_MAX_OVERFLOW,
        pool_timeout=settings.DATABASE_POOL_TIMEOUT,
        pool_recycle=1800,      # Recycle connections every 30 minutes
        pool_pre_ping=True,     # Check connection health before each use
        echo=settings.DATABASE_ECHO_SQL,
        echo_pool=False,        # Pool event logging — too noisy even in debug
        future=True,            # SQLAlchemy 2.0 behavior
        connect_args={
            # asyncpg-specific: statement cache improves repeated query performance
            "statement_cache_size": 200,
            "command_timeout": 60,
        },
    )

    # Register an event listener to verify pgvector extension on first connect
    @event.listens_for(engine.sync_engine, "connect")
    def verify_pgvector(dbapi_connection, connection_record):
        """Ensure pgvector extension is installed."""
        cursor = dbapi_connection.cursor()
        cursor.execute("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        result = cursor.fetchone()
        cursor.close()
        if not result:
            logger.warning(
                "pgvector extension not found! "
                "Run: CREATE EXTENSION IF NOT EXISTS vector; "
                "in your PostgreSQL database."
            )

    logger.info(
        "Database engine created",
        extra={
            "pool_size": settings.DATABASE_POOL_SIZE,
            "max_overflow": settings.DATABASE_MAX_OVERFLOW,
        },
    )

    return engine


# ── Module-level singletons ───────────────────────────────────────────────────

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Returns the module-level AsyncEngine. Creates it on first call."""
    global _engine
    if _engine is None:
        _engine = _build_engine()
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Returns the module-level session factory. Creates it on first call."""
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,  # Don't expire objects after commit (safer for async)
            autoflush=False,         # Manual flush control — prevents accidental queries
            autocommit=False,
        )
    return _session_factory


# ── Session context manager ───────────────────────────────────────────────────

@asynccontextmanager
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Async context manager that provides a database session.

    Handles:
    - Automatic commit on success
    - Automatic rollback on any exception
    - Session cleanup (close) in all cases

    Usage:
        async with get_db_session() as session:
            result = await session.execute(select(Hook))
            hooks = result.scalars().all()

    FastAPI Dependency usage:
        async def some_endpoint(session: AsyncSession = Depends(db_dependency)):
            ...
    """
    factory = get_session_factory()
    session: AsyncSession = factory()

    try:
        yield session
        await session.commit()
    except Exception as exc:
        await session.rollback()
        logger.error(
            "Database session rolled back due to exception",
            extra={"error": str(exc), "error_type": type(exc).__name__},
        )
        raise
    finally:
        await session.close()


# ── FastAPI dependency ────────────────────────────────────────────────────────

async def db_dependency() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI-compatible dependency injection for database sessions.

    Usage in FastAPI:
        @router.get("/hooks")
        async def list_hooks(db: AsyncSession = Depends(db_dependency)):
            ...
    """
    async with get_db_session() as session:
        yield session


# ── Health check ──────────────────────────────────────────────────────────────

async def check_db_health() -> dict[str, str]:
    """
    Validates database connectivity.
    Used by the /health endpoint.
    Returns {"status": "ok"} or {"status": "error", "detail": "..."}.
    """
    try:
        async with get_db_session() as session:
            await session.execute(text("SELECT 1"))
        return {"status": "ok"}
    except Exception as exc:
        logger.error("Database health check failed", extra={"error": str(exc)})
        return {"status": "error", "detail": str(exc)}


# ── Teardown ──────────────────────────────────────────────────────────────────

async def close_db_connections() -> None:
    """
    Gracefully closes all database connections.
    Called during application shutdown (FastAPI lifespan, Celery shutdown signal).
    """
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        logger.info("Database connection pool closed.")