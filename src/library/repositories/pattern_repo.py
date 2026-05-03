# src/library/repositories/pattern_repo.py
# ─────────────────────────────────────────────────────────────────────────────
# Repository for hook_patterns and crawl_runs table operations.
#
# hook_patterns: aggregated weekly statistics per pattern type
# crawl_runs:   pipeline execution audit log
#
# Both tables are managed here since they're small, closely related,
# and share similar query patterns (week-based, status-based filtering).
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.library.models.crawl_run import CrawlRun
from src.library.models.hook_pattern import HookPattern

logger = logging.getLogger("hook_mining.library")


class PatternRepository:
    """
    Data access layer for hook_patterns and crawl_runs tables.
    """

    def __init__(self, session: AsyncSession):
        self._session = session

    # ─────────────────────────────────────────────────────────────────────────
    # ── HOOK PATTERNS ─────────────────────────────────────────────────────────
    # ─────────────────────────────────────────────────────────────────────────

    async def get_all_patterns(
        self,
        week_number: Optional[int] = None,
        year:        Optional[int] = None,
    ) -> list[HookPattern]:
        """
        Fetch all hook pattern records for a given week.
        If week_number/year omitted, returns the most recent week's data.
        Used by GET /patterns.
        """
        if week_number is None or year is None:
            # Auto-resolve to most recent week with data
            latest = await self._get_latest_week()
            if latest is None:
                return []
            week_number, year = latest

        stmt = (
            select(HookPattern)
            .where(
                HookPattern.week_number == week_number,
                HookPattern.year        == year,
            )
            .order_by(HookPattern.hook_count.desc())
        )

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_trending_patterns(
        self,
        week_number: Optional[int] = None,
        year:        Optional[int] = None,
        direction:   Optional[str] = None,  # "rising" | "declining" | None (both)
    ) -> list[HookPattern]:
        """
        Fetch hook patterns currently flagged as trending.
        Used by GET /patterns/trending.
        """
        if week_number is None or year is None:
            latest = await self._get_latest_week()
            if latest is None:
                return []
            week_number, year = latest

        conditions = [
            HookPattern.week_number == week_number,
            HookPattern.year        == year,
            HookPattern.is_trending == True,
        ]

        if direction:
            conditions.append(HookPattern.trend_direction == direction)

        stmt = (
            select(HookPattern)
            .where(and_(*conditions))
            .order_by(HookPattern.change_pct.desc())
        )

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_pattern_history(
        self,
        hook_type:     str,
        lookback_weeks: int = 12,
    ) -> list[HookPattern]:
        """
        Fetch week-by-week history for a single hook pattern type.
        Powers the trend sparkline charts in the dashboard.

        Returns up to lookback_weeks records, newest first.
        """
        stmt = (
            select(HookPattern)
            .where(HookPattern.hook_type == hook_type)
            .order_by(
                HookPattern.year.desc(),
                HookPattern.week_number.desc(),
            )
            .limit(lookback_weeks)
        )

        result = await self._session.execute(stmt)
        # Return oldest-first for charting
        return list(reversed(result.scalars().all()))

    async def get_pattern_by_type_and_week(
        self,
        hook_type:   str,
        week_number: int,
        year:        int,
    ) -> Optional[HookPattern]:
        """Fetch a specific pattern record by type + week + year."""
        stmt = (
            select(HookPattern)
            .where(
                HookPattern.hook_type   == hook_type,
                HookPattern.week_number == week_number,
                HookPattern.year        == year,
            )
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def _get_latest_week(self) -> Optional[tuple[int, int]]:
        """
        Returns (week_number, year) of the most recently populated week.
        Returns None if the hook_patterns table is empty.
        """
        stmt = (
            select(HookPattern.week_number, HookPattern.year)
            .order_by(
                HookPattern.year.desc(),
                HookPattern.week_number.desc(),
            )
            .limit(1)
        )
        result = await self._session.execute(stmt)
        row    = result.fetchone()
        return (row.week_number, row.year) if row else None

    # ─────────────────────────────────────────────────────────────────────────
    # ── CRAWL RUNS ────────────────────────────────────────────────────────────
    # ─────────────────────────────────────────────────────────────────────────

    async def create_crawl_run(
        self,
        platform:      str,
        week_number:   int,
        year:          int,
        triggered_by:  str            = "celery_beat",
        celery_task_id: Optional[str] = None,
        config_snapshot: dict         = None,
    ) -> CrawlRun:
        """
        Create a new CrawlRun record at the start of a pipeline execution.
        Status starts as 'pending'.
        """
        run = CrawlRun(
            platform=platform,
            week_number=week_number,
            year=year,
            triggered_by=triggered_by,
            celery_task_id=celery_task_id,
            status="pending",
            config_snapshot=config_snapshot or {},
            stage_durations={},
        )

        self._session.add(run)
        await self._session.flush()  # Get the generated ID without committing

        logger.info(
            "CrawlRun created",
            extra={
                "run_id":   str(run.id),
                "platform": platform,
                "week":     f"{year}-W{week_number:02d}",
            },
        )

        return run

    async def mark_run_started(self, run_id: uuid.UUID) -> bool:
        """Transition a CrawlRun from pending → running."""
        stmt = (
            update(CrawlRun)
            .where(CrawlRun.id == run_id)
            .values(
                status="running",
                started_at=func.now(),
                updated_at=func.now(),
            )
        )
        result = await self._session.execute(stmt)
        return result.rowcount > 0

    async def mark_run_completed(
        self,
        run_id:          uuid.UUID,
        stats:           dict,
        duration_seconds: float,
        status:          str  = "completed",
    ) -> bool:
        """
        Mark a CrawlRun as completed (or partially completed / failed).
        Writes all volume counters and timing data.

        Args:
            run_id:           UUID of the CrawlRun to update.
            stats:            Dict with counter fields matching CrawlRun columns.
            duration_seconds: Total wall-clock time of the run.
            status:           Final status: completed | failed | partial.
        """
        update_values = {
            "status":           status,
            "completed_at":     func.now(),
            "duration_seconds": duration_seconds,
            "updated_at":       func.now(),
        }

        # Merge counter stats into update values (only known fields)
        counter_fields = {
            "posts_discovered", "posts_attempted", "posts_crawled",
            "posts_skipped_dedup", "posts_failed", "hooks_extracted",
            "hooks_classified", "hooks_below_threshold", "hooks_embedded",
            "openai_tokens_used", "openai_cost_usd", "stage_durations",
        }

        for field_name in counter_fields:
            if field_name in stats:
                update_values[field_name] = stats[field_name]

        if stats.get("error_message"):
            update_values["error_message"] = str(stats["error_message"])[:2000]

        stmt = (
            update(CrawlRun)
            .where(CrawlRun.id == run_id)
            .values(**update_values)
        )

        result = await self._session.execute(stmt)
        return result.rowcount > 0

    async def get_crawl_run_by_id(
        self,
        run_id: uuid.UUID,
    ) -> Optional[CrawlRun]:
        """Fetch a single CrawlRun by UUID."""
        stmt   = select(CrawlRun).where(CrawlRun.id == run_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_recent_crawl_runs(
        self,
        platform:  Optional[str] = None,
        status:    Optional[str] = None,
        limit:     int           = 20,
    ) -> list[CrawlRun]:
        """
        Fetch recent crawl runs, newest first.
        Used by GET /crawl-runs endpoint.
        """
        conditions: list = []

        if platform:
            conditions.append(CrawlRun.platform == platform)
        if status:
            conditions.append(CrawlRun.status == status)

        stmt = select(CrawlRun).order_by(desc(CrawlRun.created_at)).limit(limit)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def get_last_successful_run(
        self,
        platform: str,
    ) -> Optional[CrawlRun]:
        """
        Returns the most recent completed CrawlRun for a platform.
        Used by health checks to verify pipeline is running on schedule.
        """
        stmt = (
            select(CrawlRun)
            .where(
                CrawlRun.platform == platform,
                CrawlRun.status   == "completed",
            )
            .order_by(desc(CrawlRun.completed_at))
            .limit(1)
        )

        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_run_stats_summary(
        self,
        week_number: int,
        year:        int,
    ) -> dict:
        """
        Aggregate stats across all crawl runs for a given week.
        Powers the crawl health summary in the dashboard.
        """
        stmt = (
            select(
                func.sum(CrawlRun.posts_crawled).label("total_posts_crawled"),
                func.sum(CrawlRun.hooks_extracted).label("total_hooks_extracted"),
                func.sum(CrawlRun.hooks_classified).label("total_hooks_classified"),
                func.sum(CrawlRun.openai_tokens_used).label("total_tokens"),
                func.sum(CrawlRun.openai_cost_usd).label("total_cost_usd"),
                func.count(CrawlRun.id).label("total_runs"),
                func.sum(
                    func.cast(CrawlRun.status == "failed", type_=func.count())
                ).label("failed_runs"),
            )
            .where(
                CrawlRun.week_number == week_number,
                CrawlRun.year        == year,
            )
        )

        result = await self._session.execute(stmt)
        row    = result.fetchone()

        if not row:
            return {}

        return {
            "week_number":         week_number,
            "year":                year,
            "total_posts_crawled": int(row.total_posts_crawled or 0),
            "total_hooks_extracted": int(row.total_hooks_extracted or 0),
            "total_hooks_classified": int(row.total_hooks_classified or 0),
            "total_tokens_used":   int(row.total_tokens or 0),
            "total_cost_usd":      round(float(row.total_cost_usd or 0), 4),
            "total_runs":          int(row.total_runs or 0),
        }