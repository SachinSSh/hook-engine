# src/library/repositories/raw_post_repo.py
# ─────────────────────────────────────────────────────────────────────────────
# Repository for raw_posts table operations.
#
# The repository pattern isolates ALL database logic from business logic.
# No SQLAlchemy queries appear in tasks, API routers, or anywhere else.
# Only repository methods interact with the DB directly.
#
# This file handles: raw post storage, batch inserts, state transitions,
# failed crawl tracking, and unprocessed post retrieval for the extract task.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.library.models.raw_post import RawPost

logger = logging.getLogger("hook_mining.library")


class RawPostRepository:
    """
    Data access layer for the raw_posts table.

    All methods are async and expect an AsyncSession injected at construction.
    The session's transaction is managed by the caller (the db_dependency
    context manager handles commit/rollback automatically).

    Usage:
        async with get_db_session() as session:
            repo = RawPostRepository(session)
            posts = await repo.get_unprocessed_posts(limit=100)
    """

    def __init__(self, session: AsyncSession):
        self._session = session

    # ── Write operations ──────────────────────────────────────────────────────

    async def bulk_insert_raw_posts(
        self,
        post_dicts: list[dict],
    ) -> int:
        """
        Bulk insert raw post records.
        Uses PostgreSQL INSERT ... ON CONFLICT DO NOTHING to handle:
        - Bloom filter false negatives (URL seen before but filter missed it)
        - Race conditions between concurrent crawl workers

        Returns the number of rows actually inserted (conflicts excluded).
        """
        if not post_dicts:
            return 0

        # Ensure all required fields have defaults
        for post in post_dicts:
            post.setdefault("id", uuid.uuid4())
            post.setdefault("created_at", datetime.now(tz=timezone.utc))
            post.setdefault("updated_at", datetime.now(tz=timezone.utc))
            post.setdefault("processing_state", "raw")
            post.setdefault("engagement_metrics", {})
            post.setdefault("tags", [])
            post.setdefault("language", "en")

        stmt = (
            pg_insert(RawPost)
            .values(post_dicts)
            .on_conflict_do_nothing(
                index_elements=["url_fingerprint"],   # ON CONFLICT (url_fingerprint)
            )
        )

        result   = await self._session.execute(stmt)
        inserted = result.rowcount

        logger.debug(
            "Bulk inserted raw posts",
            extra={
                "attempted": len(post_dicts),
                "inserted":  inserted,
                "conflicts": len(post_dicts) - inserted,
            },
        )

        return inserted

    async def bulk_insert_failed_crawls(
        self,
        failed_dicts: list[dict],
    ) -> int:
        """
        Record failed crawl attempts.
        Uses a raw SQL INSERT into failed_crawls table.
        This table is not a SQLAlchemy model (pure diagnostic log).
        """
        if not failed_dicts:
            return 0

        for record in failed_dicts:
            record.setdefault("id", str(uuid.uuid4()))
            record.setdefault("failed_at", datetime.now(tz=timezone.utc))
            record.setdefault("attempt_count", 1)

        insert_sql = text("""
            INSERT INTO failed_crawls
                (id, url, platform, crawl_run_id, error_type,
                 error_message, http_status, attempt_count, failed_at)
            VALUES
                (:id, :url, :platform, :crawl_run_id, :error_type,
                 :error_message, :http_status, :attempt_count, :failed_at)
            ON CONFLICT (url, crawl_run_id) DO UPDATE
                SET attempt_count = failed_crawls.attempt_count + 1,
                    error_message = EXCLUDED.error_message,
                    failed_at     = EXCLUDED.failed_at
        """)

        for record in failed_dicts:
            await self._session.execute(insert_sql, record)

        return len(failed_dicts)

    async def mark_processing_state(
        self,
        post_ids:  list[uuid.UUID],
        new_state: str,
    ) -> int:
        """
        Update the processing_state for a batch of posts.

        Valid transitions:
        raw → extracted → classified
        raw → failed
        extracted → failed

        Returns count of updated rows.
        """
        if not post_ids:
            return 0

        stmt = (
            update(RawPost)
            .where(RawPost.id.in_(post_ids))
            .values(
                processing_state=new_state,
                updated_at=func.now(),
            )
        )

        result  = await self._session.execute(stmt)
        updated = result.rowcount

        logger.debug(
            "Updated processing state",
            extra={
                "new_state": new_state,
                "count":     updated,
            },
        )

        return updated

    # ── Read operations ───────────────────────────────────────────────────────

    async def get_unprocessed_posts(
        self,
        limit:    int            = 100,
        platform: Optional[str] = None,
    ) -> list[RawPost]:
        """
        Fetch raw posts that haven't been through the hook extractor yet.
        Used by ExtractTask to get its work batch.

        Ordered by primary_metric DESC — process highest-engagement posts first.
        """
        stmt = (
            select(RawPost)
            .where(
                RawPost.processing_state == "raw",
                RawPost.is_self_post == True,    # Only text posts have hook-worthy body
            )
            .order_by(RawPost.primary_metric.desc())
            .limit(limit)
        )

        if platform:
            stmt = stmt.where(RawPost.platform == platform)

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_id(self, post_id: uuid.UUID) -> Optional[RawPost]:
        """Fetch a single RawPost by its UUID primary key."""
        stmt   = select(RawPost).where(RawPost.id == post_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_fingerprint(
        self,
        url_fingerprint: str,
    ) -> Optional[RawPost]:
        """Fetch a RawPost by its URL fingerprint (used for dedup checks)."""
        stmt   = select(RawPost).where(RawPost.url_fingerprint == url_fingerprint)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_posts_for_crawl_run(
        self,
        crawl_run_id: uuid.UUID,
        limit:        int = 500,
    ) -> list[RawPost]:
        """Fetch all posts belonging to a specific crawl run."""
        stmt = (
            select(RawPost)
            .where(RawPost.crawl_run_id == crawl_run_id)
            .order_by(RawPost.primary_metric.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ── Aggregation queries ───────────────────────────────────────────────────

    async def get_platform_counts(
        self,
        crawl_run_id: Optional[uuid.UUID] = None,
    ) -> dict[str, int]:
        """
        Returns post count grouped by platform.
        Optionally filtered to a specific crawl run.
        """
        stmt = (
            select(RawPost.platform, func.count(RawPost.id).label("count"))
            .group_by(RawPost.platform)
        )

        if crawl_run_id:
            stmt = stmt.where(RawPost.crawl_run_id == crawl_run_id)

        result = await self._session.execute(stmt)
        return {row.platform: row.count for row in result.fetchall()}

    async def get_processing_state_counts(
        self,
        crawl_run_id: Optional[uuid.UUID] = None,
    ) -> dict[str, int]:
        """
        Returns post count grouped by processing_state.
        Used for pipeline health monitoring.
        """
        stmt = (
            select(
                RawPost.processing_state,
                func.count(RawPost.id).label("count"),
            )
            .group_by(RawPost.processing_state)
        )

        if crawl_run_id:
            stmt = stmt.where(RawPost.crawl_run_id == crawl_run_id)

        result = await self._session.execute(stmt)
        return {row.processing_state: row.count for row in result.fetchall()}

    async def count_posts_in_week(
        self,
        week_number: int,
        year:        int,
        platform:    Optional[str] = None,
    ) -> int:
        """Count raw posts crawled in a specific week."""
        stmt = (
            select(func.count(RawPost.id))
            .where(
                func.extract("week", RawPost.crawled_at) == week_number,
                func.extract("year", RawPost.crawled_at) == year,
            )
        )
        if platform:
            stmt = stmt.where(RawPost.platform == platform)

        result = await self._session.execute(stmt)
        return result.scalar() or 0