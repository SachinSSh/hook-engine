# src/pipeline/workflow.py
# ─────────────────────────────────────────────────────────────────────────────
# Pipeline workflow orchestration — chains Celery tasks into complete runs.
#
# The Hook Mining Engine pipeline has two execution modes:
#
# 1. SCHEDULED MODE (weekly, via Celery beat):
#    Each stage runs independently on a fixed time schedule.
#    This is the production default — each stage has a buffer window
#    that accounts for variable crawl duration.
#
# 2. CHAINED MODE (on-demand, via workflow.py):
#    Tasks are chained using Celery's chain() primitive.
#    Each task starts only after the previous one completes successfully.
#    Used for manual runs and CI/CD pipeline validation.
#
# This file provides the chain builder functions used by both modes.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from datetime import datetime, timezone

from celery import chain, chord, group
from celery.result import AsyncResult

from src.pipeline.celery_app import celery_app

logger = logging.getLogger("hook_mining.pipeline")


# ─────────────────────────────────────────────────────────────────────────────
# ── Full Pipeline Chain ───────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def run_full_pipeline(
    platforms: list[str] | None = None,
    async_mode: bool = True,
) -> AsyncResult | dict:
    """
    Build and dispatch the full Hook Mining Engine pipeline as a Celery workflow.

    Execution graph:
    ┌─────────────────────────────────────────────────┐
    │  CRAWL GROUP (parallel, all platforms)          │
    │  reddit_crawl ──┐                               │
    │  hn_crawl ──────┤                               │
    │  linkedin_crawl ┤→ chord callback               │
    │  twitter_crawl ─┘                               │
    └──────────────────────┬──────────────────────────┘
                           │ (all crawls done)
                           ▼
    ┌──────────────────────────────────────────────────┐
    │  extract_task  (single task, all platforms)      │
    └──────────────────────┬───────────────────────────┘
                           │
                           ▼
    ┌──────────────────────────────────────────────────┐
    │  classify_task (single task, all hooks)          │
    └──────────────────────┬───────────────────────────┘
                           │
                           ▼
    ┌──────────────────────────────────────────────────┐
    │  trend_task (single task, runs trend analysis)   │
    └──────────────────────────────────────────────────┘

    Args:
        platforms:   List of platforms to crawl. Defaults to all enabled.
        async_mode:  If True, dispatch and return immediately (AsyncResult).
                     If False, block until pipeline completes (used in scripts).

    Returns:
        AsyncResult if async_mode=True
        Final result dict if async_mode=False
    """
    from src.pipeline.tasks.crawl_task    import run_platform_crawl
    from src.pipeline.tasks.extract_task  import run_extract_batch
    from src.pipeline.tasks.classify_task import run_classify_batch
    from src.pipeline.tasks.trend_task    import run_weekly_trends
    from config.settings import get_settings

    settings          = get_settings()
    active_platforms  = platforms or settings.PLATFORMS_ENABLED

    logger.info(
        "Dispatching full pipeline",
        extra={
            "platforms":  active_platforms,
            "async_mode": async_mode,
        },
    )

    # ── Build crawl group (all platforms run in parallel) ─────────────────────
    crawl_tasks = group(
        run_platform_crawl.s(platform).set(queue="crawl")
        for platform in active_platforms
    )

    # ── Build the downstream chain ────────────────────────────────────────────
    downstream_chain = chain(
        run_extract_batch.si().set(queue="extract"),    # .si() = ignore args from previous task
        run_classify_batch.si().set(queue="classify"),
        run_weekly_trends.si().set(queue="trend"),
    )

    # ── chord: run crawl group, then trigger downstream chain ─────────────────
    # chord(header)(callback) — callback runs after ALL header tasks complete
    workflow = chord(
        header=crawl_tasks,
        body=downstream_chain,
    )

    if async_mode:
        result = workflow.apply_async()
        logger.info(
            "Pipeline dispatched asynchronously",
            extra={"chord_id": str(result.id)},
        )
        return result

    # Synchronous execution (blocking — used in scripts)
    logger.info("Running pipeline synchronously (blocking)...")
    result = workflow.apply()
    return result.get(timeout=14400)   # 4-hour timeout


# ─────────────────────────────────────────────────────────────────────────────
# ── Single Platform Pipeline ──────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def run_single_platform_pipeline(
    platform:   str,
    async_mode: bool = True,
) -> AsyncResult | dict:
    """
    Run the complete pipeline for a single platform.
    Useful for debugging or re-processing a specific platform.

    Chain:
    crawl_task(platform) → extract_task → classify_task → trend_task
    """
    from src.pipeline.tasks.crawl_task    import run_platform_crawl
    from src.pipeline.tasks.extract_task  import run_extract_batch
    from src.pipeline.tasks.classify_task import run_classify_batch
    from src.pipeline.tasks.trend_task    import run_weekly_trends

    logger.info(
        "Dispatching single-platform pipeline",
        extra={"platform": platform},
    )

    pipeline = chain(
        run_platform_crawl.s(platform).set(queue="crawl"),
        run_extract_batch.si().set(queue="extract"),
        run_classify_batch.si().set(queue="classify"),
        run_weekly_trends.si().set(queue="trend"),
    )

    if async_mode:
        result = pipeline.apply_async()
        logger.info(
            "Single-platform pipeline dispatched",
            extra={"platform": platform, "task_id": str(result.id)},
        )
        return result

    result = pipeline.apply()
    return result.get(timeout=7200)


# ─────────────────────────────────────────────────────────────────────────────
# ── Partial Pipeline Runs ─────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def run_classify_and_trend_only(async_mode: bool = True) -> AsyncResult | dict:
    """
    Run only classify + trend stages (skip crawl + extract).
    Used when crawl/extract already ran but classify failed.
    """
    from src.pipeline.tasks.classify_task import run_classify_batch
    from src.pipeline.tasks.trend_task    import run_weekly_trends

    pipeline = chain(
        run_classify_batch.si().set(queue="classify"),
        run_weekly_trends.si().set(queue="trend"),
    )

    if async_mode:
        return pipeline.apply_async()
    return pipeline.apply().get(timeout=7200)


def run_trend_only(async_mode: bool = True) -> AsyncResult | dict:
    """
    Run only the trend analysis stage.
    Used to regenerate trend data after manual data corrections.
    """
    from src.pipeline.tasks.trend_task import run_weekly_trends

    if async_mode:
        return run_weekly_trends.apply_async(queue="trend")

    return run_weekly_trends.apply().get(timeout=3600)


# ─────────────────────────────────────────────────────────────────────────────
# ── Pipeline Status Checker ───────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def get_pipeline_status(task_id: str) -> dict:
    """
    Check the status of a dispatched pipeline workflow.

    Returns a dict with:
    - task_id: The Celery task/chord ID
    - state: PENDING | STARTED | SUCCESS | FAILURE | RETRY
    - result: The task result (if SUCCESS)
    - error: Error message (if FAILURE)
    """
    result = AsyncResult(task_id, app=celery_app)

    status = {
        "task_id": task_id,
        "state":   result.state,
        "ready":   result.ready(),
        "failed":  result.failed(),
    }

    if result.ready() and not result.failed():
        try:
            status["result"] = result.get(timeout=5)
        except Exception:
            status["result"] = None

    if result.failed():
        status["error"] = str(result.result)

    return status