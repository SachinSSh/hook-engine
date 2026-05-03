# alembic/env.py
# ─────────────────────────────────────────────────────────────────────────────
# Alembic migration environment configuration.
# Supports both online (direct DB) and offline (SQL script) migration modes.
# Uses our Settings class — never hardcodes the DATABASE_URL.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from config.settings import get_settings

# ── Alembic config object ────────────────────────────────────────────────────
config = context.config

# ── Logging ──────────────────────────────────────────────────────────────────
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

logger = logging.getLogger("alembic.env")

# ── Import all models so Alembic can detect schema changes ───────────────────
# IMPORTANT: Every SQLAlchemy model MUST be imported here.
# If a model is missing, Alembic won't detect its changes.
from src.library.models.raw_post     import RawPost      # noqa: F401
from src.library.models.hook         import Hook         # noqa: F401
from src.library.models.hook_pattern import HookPattern  # noqa: F401
from src.library.models.crawl_run    import CrawlRun     # noqa: F401

# Import the shared declarative Base
from src.library.models.base import Base

target_metadata = Base.metadata


# ── Inject DATABASE_URL from Settings ────────────────────────────────────────

def get_url() -> str:
    """
    Always read DATABASE_URL from our Settings singleton.
    Never from alembic.ini — that file never stores credentials.
    """
    settings = get_settings()
    return settings.database_url_sync  # Alembic uses sync psycopg2 driver


# ── Offline mode (generates SQL scripts, no live connection) ──────────────────

def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode.

    Useful for:
    - Generating SQL scripts to review before applying
    - Environments where direct DB access is restricted
    - CI/CD pipelines that only need a diff review

    Produces a .sql file you can run manually.
    """
    url = get_url()

    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # Include schemas and compare types for accurate diffs
        compare_type=True,
        compare_server_default=True,
        include_schemas=True,
    )

    with context.begin_transaction():
        context.run_migrations()

    logger.info("Offline migration script generated successfully.")


# ── Online mode (runs migrations directly against the database) ───────────────

def run_migrations_online() -> None:
    """
    Run migrations in 'online' mode — directly against the live database.

    Uses a NullPool to avoid connection reuse across migration steps.
    This is intentional: migrations run once, connections should not be cached.
    """
    cfg = config.get_section(config.config_ini_section, {})
    cfg["sqlalchemy.url"] = get_url()

    connectable = engine_from_config(
        cfg,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,  # No pooling during migrations — safer
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_schemas=True,
            # Render as batch for SQLite compatibility in tests (no-op on Postgres)
            render_as_batch=False,
            # Transaction per migration step — if one fails, only that step rolls back
            transaction_per_migration=True,
        )

        logger.info("Starting online migration...")

        with context.begin_transaction():
            context.run_migrations()

        logger.info("Online migration completed successfully.")


# ── Entry point ───────────────────────────────────────────────────────────────

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()