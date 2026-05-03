# src/library/repositories/hook_repo.py
# ─────────────────────────────────────────────────────────────────────────────
# Repository for hooks table operations.
#
# This is the most-queried repository in the project.
# It handles everything from basic CRUD to pgvector similarity search.
#
# Key methods:
# - bulk_insert_hooks: Write new hooks from the extract/classify pipeline
# - search_by_filters: Power the main API endpoint with flexible filtering
# - semantic_search:   pgvector cosine similarity search
# - get_trending:      Hooks flagged as trending this week
# - update_embeddings: Write embedding vectors back to rows
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy import Float, and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.library.models.hook import Hook

logger = logging.getLogger("hook_mining.library")


class HookRepository:
    """
    Data access layer for the hooks table.

    Design principles:
    - Every public method is async
    - No raw SQL strings unless absolutely necessary (uses SQLAlchemy ORM)
    - Pagination is implemented via offset/limit (simple, predictable)
    - Vector search uses pgvector's <=> (cosine distance) operator
    - Soft-deleted hooks are always excluded from public read queries
    """

    def __init__(self, session: AsyncSession):
        self._session = session

    # ── Write operations ──────────────────────────────────────────────────────

    async def bulk_insert_hooks(
        self,
        hook_dicts: list[dict],
    ) -> int:
        """
        Bulk insert hook records.
        ON CONFLICT on hook_hash (same hook text from different posts = skip).

        Returns count of newly inserted hooks.
        """
        if not hook_dicts:
            return 0

        stmt = (
            pg_insert(Hook)
            .values(hook_dicts)
            .on_conflict_do_nothing(
                index_elements=["hook_hash"],
            )
        )

        result   = await self._session.execute(stmt)
        inserted = result.rowcount

        logger.debug(
            "Bulk inserted hooks",
            extra={
                "attempted":  len(hook_dicts),
                "inserted":   inserted,
                "duplicates": len(hook_dicts) - inserted,
            },
        )

        return inserted

    async def update_classification(
        self,
        hook_id:           uuid.UUID,
        hook_type:         str,
        emotional_trigger: str,
        value_promise:     str,
        confidence:        float,
        reasoning:         str = "",
    ) -> bool:
        """Update a hook's classification fields after GPT-4o-mini processes it."""
        stmt = (
            update(Hook)
            .where(Hook.id == hook_id)
            .values(
                hook_type=hook_type,
                emotional_trigger=emotional_trigger,
                value_promise=value_promise,
                classifier_confidence=confidence,
                classifier_reasoning=reasoning,
                updated_at=func.now(),
            )
        )
        result = await self._session.execute(stmt)
        return result.rowcount > 0

    async def update_embedding(
        self,
        hook_id:   uuid.UUID,
        embedding: list[float],
    ) -> bool:
        """Write an embedding vector to a hook record."""
        stmt = (
            update(Hook)
            .where(Hook.id == hook_id)
            .values(
                embedding=embedding,
                updated_at=func.now(),
            )
        )
        result = await self._session.execute(stmt)
        return result.rowcount > 0

    async def bulk_update_embeddings(
        self,
        updates: list[tuple[uuid.UUID, list[float]]],
    ) -> int:
        """
        Batch update embeddings for multiple hooks.
        More efficient than individual update calls.

        Args:
            updates: List of (hook_id, embedding_vector) tuples.

        Returns: Count of successfully updated rows.
        """
        if not updates:
            return 0

        update_count = 0
        for hook_id, embedding in updates:
            stmt = (
                update(Hook)
                .where(Hook.id == hook_id)
                .values(embedding=embedding, updated_at=func.now())
            )
            result        = await self._session.execute(stmt)
            update_count += result.rowcount

        return update_count

    async def mark_trending(
        self,
        hook_ids:    list[uuid.UUID],
        is_trending: bool = True,
    ) -> int:
        """Batch-update is_trending flag on a list of hooks."""
        if not hook_ids:
            return 0

        stmt = (
            update(Hook)
            .where(Hook.id.in_(hook_ids))
            .values(is_trending=is_trending, updated_at=func.now())
        )
        result = await self._session.execute(stmt)
        return result.rowcount

    async def soft_delete(self, hook_id: uuid.UUID) -> bool:
        """Soft-delete a hook (set is_deleted=True, record deleted_at)."""
        stmt = (
            update(Hook)
            .where(Hook.id == hook_id)
            .values(
                is_deleted=True,
                deleted_at=func.now(),
                updated_at=func.now(),
            )
        )
        result = await self._session.execute(stmt)
        return result.rowcount > 0

    # ── Read operations ───────────────────────────────────────────────────────

    async def get_by_id(self, hook_id: uuid.UUID) -> Optional[Hook]:
        """Fetch a single active hook by UUID."""
        stmt = (
            select(Hook)
            .where(
                Hook.id == hook_id,
                Hook.is_deleted == False,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_hash(self, hook_hash: str) -> Optional[Hook]:
        """Fetch a hook by its text hash (for deduplication checks)."""
        stmt = (
            select(Hook)
            .where(
                Hook.hook_hash == hook_hash,
                Hook.is_deleted == False,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def search_by_filters(
        self,
        platform:         Optional[str]   = None,
        hook_type:        Optional[str]   = None,
        min_score:        Optional[float] = None,
        max_score:        Optional[float] = None,
        week_number:      Optional[int]   = None,
        year:             Optional[int]   = None,
        is_trending:      Optional[bool]  = None,
        is_emerging:      Optional[bool]  = None,
        emotional_trigger: Optional[str]  = None,
        value_promise:    Optional[str]   = None,
        page:             int             = 1,
        page_size:        int             = 20,
    ) -> tuple[list[Hook], int]:
        """
        Flexible hook search with multiple optional filters.
        Returns (hooks, total_count) for pagination.

        This is the primary method powering GET /hooks.
        All filters are optional and combined with AND logic.

        Args:
            page:      1-indexed page number
            page_size: Results per page (max 100)

        Returns:
            Tuple of (list of Hook objects, total count matching filters)
        """
        page_size = min(page_size, 100)
        offset    = (page - 1) * page_size

        # Build filter conditions
        conditions = [Hook.is_deleted == False]

        if platform:
            conditions.append(Hook.platform == platform)
        if hook_type:
            conditions.append(Hook.hook_type == hook_type)
        if min_score is not None:
            conditions.append(Hook.virality_score >= min_score)
        if max_score is not None:
            conditions.append(Hook.virality_score <= max_score)
        if week_number is not None:
            conditions.append(Hook.week_number == week_number)
        if year is not None:
            conditions.append(Hook.crawl_year == year)
        if is_trending is not None:
            conditions.append(Hook.is_trending == is_trending)
        if is_emerging is not None:
            conditions.append(Hook.is_emerging == is_emerging)
        if emotional_trigger:
            conditions.append(Hook.emotional_trigger == emotional_trigger)
        if value_promise:
            conditions.append(Hook.value_promise == value_promise)

        where_clause = and_(*conditions)

        # Count query (runs first for total)
        count_stmt = select(func.count(Hook.id)).where(where_clause)
        total      = (await self._session.execute(count_stmt)).scalar() or 0

        # Data query with pagination
        data_stmt = (
            select(Hook)
            .where(where_clause)
            .order_by(Hook.virality_score.desc())
            .offset(offset)
            .limit(page_size)
        )

        result = await self._session.execute(data_stmt)
        hooks  = list(result.scalars().all())

        return hooks, total

    async def semantic_search(
        self,
        query_embedding: list[float],
        top_k:           int            = 10,
        min_score:       float          = 60.0,
        platform:        Optional[str]  = None,
        hook_type:       Optional[str]  = None,
    ) -> list[tuple[Hook, float]]:
        """
        Find hooks semantically similar to a query embedding using pgvector.

        Uses the <=> operator (cosine distance, lower = more similar).
        Returns hooks sorted by similarity (most similar first).

        Args:
            query_embedding: 384-dim float list from EmbeddingGenerator.
            top_k:           Number of results to return.
            min_score:       Minimum virality score filter.
            platform:        Optional platform filter.
            hook_type:       Optional hook_type filter.

        Returns:
            List of (Hook, similarity_score) tuples.
            similarity_score is in [0.0, 1.0] (1.0 = identical).
        """
        # Convert Python list to pgvector format string
        embedding_str = "[" + ",".join(str(v) for v in query_embedding) + "]"

        # Build base conditions
        conditions = [
            Hook.is_deleted == False,
            Hook.embedding.isnot(None),
            Hook.virality_score >= min_score,
        ]

        if platform:
            conditions.append(Hook.platform == platform)
        if hook_type:
            conditions.append(Hook.hook_type == hook_type)

        # pgvector cosine distance query
        # embedding <=> query_vector gives cosine DISTANCE (0 = identical)
        # 1 - distance = cosine SIMILARITY
        distance_expr = text(
            f"embedding <=> '{embedding_str}'::vector"
        ).columns(distance=Float)

        stmt = (
            select(
                Hook,
                text(f"1 - (embedding <=> '{embedding_str}'::vector) AS similarity"),
            )
            .where(and_(*conditions))
            .order_by(text(f"embedding <=> '{embedding_str}'::vector"))
            .limit(top_k)
        )

        result = await self._session.execute(stmt)
        rows   = result.fetchall()

        return [(row[0], round(float(row[1]), 4)) for row in rows]

    async def get_trending_hooks(
        self,
        week_number:  Optional[int]  = None,
        year:         Optional[int]  = None,
        platform:     Optional[str]  = None,
        limit:        int            = 50,
    ) -> list[Hook]:
        """
        Fetch hooks flagged as trending this week.
        Used by the dashboard's trending section.
        """
        conditions = [
            Hook.is_deleted  == False,
            Hook.is_trending == True,
        ]

        if week_number:
            conditions.append(Hook.week_number == week_number)
        if year:
            conditions.append(Hook.crawl_year == year)
        if platform:
            conditions.append(Hook.platform == platform)

        stmt = (
            select(Hook)
            .where(and_(*conditions))
            .order_by(Hook.virality_score.desc())
            .limit(limit)
        )

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_top_hooks_for_pattern(
        self,
        hook_type:   str,
        week_number: Optional[int] = None,
        limit:       int           = 10,
    ) -> list[Hook]:
        """
        Returns the highest-virality hooks for a given pattern type.
        Powers GET /patterns/{type}/examples.
        """
        conditions = [
            Hook.is_deleted == False,
            Hook.hook_type  == hook_type,
        ]

        if week_number:
            conditions.append(Hook.week_number == week_number)

        stmt = (
            select(Hook)
            .where(and_(*conditions))
            .order_by(Hook.virality_score.desc())
            .limit(limit)
        )

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_hooks_without_embeddings(
        self,
        limit: int = 200,
    ) -> list[Hook]:
        """
        Fetch classified hooks that don't yet have vector embeddings.
        Used by the backfill_embeddings.py script and embed task.
        """
        stmt = (
            select(Hook)
            .where(
                Hook.is_deleted == False,
                Hook.hook_type.isnot(None),     # Must be classified first
                Hook.embedding.is_(None),        # Missing embedding
            )
            .order_by(Hook.virality_score.desc())
            .limit(limit)
        )

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ── Aggregation queries ───────────────────────────────────────────────────

    async def count_by_platform_and_type(
        self,
        week_number: Optional[int] = None,
    ) -> list[dict]:
        """
        Returns hook counts grouped by (platform, hook_type).
        Used for the library overview stats.
        """
        conditions = [Hook.is_deleted == False]
        if week_number:
            conditions.append(Hook.week_number == week_number)

        stmt = (
            select(
                Hook.platform,
                Hook.hook_type,
                func.count(Hook.id).label("count"),
                func.avg(Hook.virality_score).label("avg_score"),
            )
            .where(and_(*conditions))
            .group_by(Hook.platform, Hook.hook_type)
            .order_by(func.count(Hook.id).desc())
        )

        result = await self._session.execute(stmt)
        return [
            {
                "platform":  row.platform,
                "hook_type": row.hook_type,
                "count":     row.count,
                "avg_score": round(float(row.avg_score or 0), 2),
            }
            for row in result.fetchall()
        ]

    async def get_total_hook_count(
        self,
        active_only: bool = True,
    ) -> int:
        """Returns total hook count (active by default)."""
        stmt = select(func.count(Hook.id))
        if active_only:
            stmt = stmt.where(Hook.is_deleted == False)

        result = await self._session.execute(stmt)
        return result.scalar() or 0