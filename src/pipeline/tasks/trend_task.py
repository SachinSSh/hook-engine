# src/pipeline/tasks/trend_task.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery task for the trend analysis + cluster detection stage.
#
# This is the FINAL stage of the weekly pipeline. It runs after classification
# completes and produces the intelligence that the dashboard and API expose.
#
# This task:
# 1. Computes weekly pattern frequency trends (TrendDetector)
# 2. Identifies emerging semantic clusters (ClusterAnalyzer)
# 3. Marks trending hooks in the hooks table (is_trending flag)
# 4. Updates hook_patterns table with trend data
# 5. Emits a summary log readable by the dashboard
#
# Called by:
# - Celery beat every Monday at 08:00 UTC (final pipeline stage)
# - workflow.py chain (after classify_task)
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from src.pipeline.celery_app import celery_app
from src.utils.observability import TRENDING_PATTERNS_COUNT, WEEKLY_HOOKS_ADDED

logger = logging.getLogger("hook_mining.pipeline")


@celery_app.task(
    bind=True,
    name="src.pipeline.tasks.trend_task.run_weekly_trends",
    max_retries=2,
    default_retry_delay=300,
    soft_time_limit=3600,
    time_limit=5400,
    queue="trend",
    track_started=True,
)
def run_weekly_trends(self) -> dict:
    """
    Run full trend analysis for the current ISO week.

    Executes:
    1. Pattern frequency trend detection (rising/declining/stable)
    2. Semantic cluster analysis (emerging hook groups)
    3. Trending hook flag updates on the hooks table

    Returns:
        Dict with trend report summary:
        {
          week_number, year, trending_up, trending_down,
          new_patterns, emerging_clusters, duration_seconds
        }
    """
    logger.info(
        "Starting weekly trends task",
        extra={"task_id": self.request.id},
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        return loop.run_until_complete(_execute_weekly_trends())
    except Exception as exc:
        logger.exception(
            "Weekly trends task failed",
            extra={"error": str(exc)},
        )
        raise self.retry(exc=exc)
    finally:
        loop.close()


async def _execute_weekly_trends() -> dict:
    """Full async implementation of the trend analysis pipeline stage."""
    from src.classifier.trend_detector import TrendDetector
    from src.classifier.cluster_analyzer import ClusterAnalyzer
    from src.library.repositories.hook_repo import HookRepository
    from src.utils.db import get_db_session
    from src.utils.redis_client import RedisKeys, distributed_lock

    start_time   = time.monotonic()
    now          = datetime.now(tz=timezone.utc)
    iso_calendar = now.isocalendar()
    week_number  = iso_calendar.week
    year         = iso_calendar.year

    # Distributed lock — prevent duplicate trend runs for same week
    lock_key = RedisKeys.TREND_LOCK.replace("{week}", f"{year}-W{week_number:02d}")

    async with distributed_lock(lock_key, ttl_seconds=5400):

        # ── Stage 1: Trend detection ──────────────────────────────────────────
        logger.info(
            "Running trend detection",
            extra={"week_number": week_number, "year": year},
        )

        trend_start = time.monotonic()
        detector    = TrendDetector()
        trend_report = await detector.compute_trends(
            week_number=week_number,
            year=year,
        )
        trend_duration = time.monotonic() - trend_start

        logger.info(
            "Trend detection complete",
            extra={
                "trending_up":   trend_report.trending_up,
                "trending_down": trend_report.trending_down,
                "new_patterns":  trend_report.new_patterns,
                "duration_s":    f"{trend_duration:.2f}",
            },
        )

        # ── Stage 2: Cluster analysis ─────────────────────────────────────────
        logger.info(
            "Running cluster analysis",
            extra={"week_number": week_number, "year": year},
        )

        cluster_start   = time.monotonic()
        analyzer        = ClusterAnalyzer()
        cluster_result  = await analyzer.analyze_week(
            week_number=week_number,
            year=year,
        )
        cluster_duration = time.monotonic() - cluster_start

        logger.info(
            "Cluster analysis complete",
            extra={
                "clusters_found":    len(cluster_result.clusters),
                "emerging_clusters": len(cluster_result.emerging_clusters),
                "clustered_hooks":   cluster_result.clustered_hooks,
                "duration_s":        f"{cluster_duration:.2f}",
            },
        )

        # ── Stage 3: Mark trending hooks in hooks table ───────────────────────
        # Collect hook IDs that belong to trending pattern types
        trending_pattern_types = set(trend_report.trending_up + trend_report.new_patterns)

        if trending_pattern_types:
            marked_count = await _mark_trending_hooks(
                week_number=week_number,
                year=year,
                trending_types=trending_pattern_types,
            )
            logger.info(
                "Marked trending hooks",
                extra={"count": marked_count, "pattern_types": list(trending_pattern_types)},
            )

        # ── Stage 4: Update Prometheus metrics ────────────────────────────────
        TRENDING_PATTERNS_COUNT.set(len(trending_pattern_types))

        # Count hooks added this week per platform
        await _update_weekly_hook_gauges(week_number=week_number, year=year)

        # ── Final summary ─────────────────────────────────────────────────────
        total_duration = time.monotonic() - start_time

        summary = {
            "week_number":        week_number,
            "year":               year,
            "total_hooks":        trend_report.total_hooks,
            "trending_up":        trend_report.trending_up,
            "trending_down":      trend_report.trending_down,
            "new_patterns":       trend_report.new_patterns,
            "top_rising_pattern": trend_report.top_rising_pattern,
            "clusters_found":     len(cluster_result.clusters),
            "emerging_clusters":  len(cluster_result.emerging_clusters),
            "emerging_cluster_texts": [
                c.representative_text[:80]
                for c in cluster_result.emerging_clusters[:3]
            ],
            "stage_durations": {
                "trend_detection_s":  round(trend_duration, 2),
                "cluster_analysis_s": round(cluster_duration, 2),
            },
            "duration_seconds": round(total_duration, 2),
        }

        logger.info(
            "═══════════════════════════════════════\n"
            "  WEEKLY TREND REPORT COMPLETE\n"
            f"  Week: {year}-W{week_number:02d}\n"
            f"  Total hooks this week: {trend_report.total_hooks}\n"
            f"  Rising patterns:  {', '.join(trend_report.trending_up) or 'none'}\n"
            f"  Declining patterns: {', '.join(trend_report.trending_down) or 'none'}\n"
            f"  New patterns: {', '.join(trend_report.new_patterns) or 'none'}\n"
            f"  Emerging clusters: {len(cluster_result.emerging_clusters)}\n"
            f"  Duration: {total_duration:.1f}s\n"
            "═══════════════════════════════════════",
            extra=summary,
        )

        return summary


async def _mark_trending_hooks(
    week_number:     int,
    year:            int,
    trending_types:  set[str],
) -> int:
    """
    Set is_trending=True on all hooks this week whose pattern is trending.
    First resets all is_trending flags for this week, then sets for trending types.
    """
    from sqlalchemy import and_, update
    from src.library.models.hook import Hook
    from src.utils.db import get_db_session

    async with get_db_session() as session:
        # Reset all is_trending flags for this week first
        reset_stmt = (
            update(Hook)
            .where(
                and_(
                    Hook.week_number == week_number,
                    Hook.crawl_year  == year,
                    Hook.is_deleted  == False,
                )
            )
            .values(is_trending=False)
        )
        await session.execute(reset_stmt)

        if not trending_types:
            return 0

        # Mark trending hooks
        mark_stmt = (
            update(Hook)
            .where(
                and_(
                    Hook.week_number == week_number,
                    Hook.crawl_year  == year,
                    Hook.hook_type.in_(trending_types),
                    Hook.is_deleted  == False,
                )
            )
            .values(is_trending=True)
        )
        result = await session.execute(mark_stmt)
        return result.rowcount


async def _update_weekly_hook_gauges(week_number: int, year: int) -> None:
    """
    Update Prometheus gauges showing hooks added this week per platform.
    """
    from sqlalchemy import and_, func, select
    from src.library.models.hook import Hook
    from src.utils.db import get_db_session

    async with get_db_session() as session:
        stmt = (
            select(Hook.platform, func.count(Hook.id).label("count"))
            .where(
                and_(
                    Hook.week_number == week_number,
                    Hook.crawl_year  == year,
                    Hook.is_deleted  == False,
                )
            )
            .group_by(Hook.platform)
        )
        result = await session.execute(stmt)
        for row in result.fetchall():
            WEEKLY_HOOKS_ADDED.labels(platform=row.platform).set(row.count)