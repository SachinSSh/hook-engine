# src/pipeline/tasks/extract_task.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery task for the extraction stage of the pipeline.
#
# This task:
# 1. Fetches unprocessed raw posts from the DB (processing_state = 'raw')
# 2. Cleans and splits post text into sentences
# 3. Extracts the best hook candidate from each post
# 4. Computes the virality score for each hook
# 5. Filters out hooks below VIRALITY_THRESHOLD_SCORE
# 6. Writes valid hooks to the hooks table
# 7. Marks processed raw posts as 'extracted'
#
# Called by:
# - Celery beat every Monday at 05:00 UTC (after crawl tasks complete)
# - Manually via scripts/run_single_crawl.py
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone

from src.pipeline.celery_app import celery_app
from src.utils.observability import (
    EXTRACTION_DURATION_SECONDS,
    HOOKS_EXTRACTED_TOTAL,
    HOOKS_REJECTED_TOTAL,
)

logger = logging.getLogger("hook_mining.pipeline")

# ── Batch size: how many raw posts to process per task execution ──────────────
_EXTRACT_BATCH_SIZE = 100


@celery_app.task(
    bind=True,
    name="src.pipeline.tasks.extract_task.run_extract_batch",
    max_retries=3,
    default_retry_delay=120,     # 2 minutes between retries
    soft_time_limit=3600,
    time_limit=7200,
    queue="extract",
    track_started=True,
)
def run_extract_batch(self) -> dict:
    """
    Extract hooks from all unprocessed raw posts in the database.

    Processes posts in batches of _EXTRACT_BATCH_SIZE.
    Continues until no unprocessed posts remain.

    Returns:
        Dict with extraction stats:
        {total_processed, hooks_extracted, hooks_filtered, duration_seconds}
    """
    logger.info(
        "Starting extract batch task",
        extra={"task_id": self.request.id},
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        return loop.run_until_complete(_execute_extract_batch())
    except Exception as exc:
        logger.exception(
            "Extract batch task failed",
            extra={"error": str(exc)},
        )
        raise self.retry(exc=exc)
    finally:
        loop.close()


async def _execute_extract_batch() -> dict:
    """
    Full async implementation of the extraction batch.
    Loops until all unprocessed posts are extracted.
    """
    from src.extractor.hook_extractor import HookExtractor
    from src.extractor.virality_scorer import ViralityScorer
    from src.extractor.text_cleaner import normalize_for_display
    from src.library.repositories.raw_post_repo import RawPostRepository
    from src.library.repositories.hook_repo import HookRepository
    from src.utils.db import get_db_session
    from src.utils.text_utils import compute_text_hash
    from config.settings import get_settings

    settings  = get_settings()
    extractor = HookExtractor()
    scorer    = ViralityScorer()

    start_time         = time.monotonic()
    total_processed    = 0
    total_extracted    = 0
    total_filtered     = 0
    total_failed       = 0

    # ── Process in batches until no unprocessed posts remain ──────────────────
    while True:
        async with get_db_session() as session:
            raw_repo   = RawPostRepository(session)
            hook_repo  = HookRepository(session)

            # Fetch next batch of unprocessed posts
            raw_posts  = await raw_repo.get_unprocessed_posts(
                limit=_EXTRACT_BATCH_SIZE,
            )

        if not raw_posts:
            logger.info(
                "No more unprocessed posts — extraction complete",
                extra={"total_processed": total_processed},
            )
            break

        logger.info(
            "Processing extraction batch",
            extra={
                "batch_size":       len(raw_posts),
                "total_so_far":     total_processed,
            },
        )

        batch_start   = time.monotonic()
        hooks_to_insert: list[dict] = []
        processed_ids:  list[uuid.UUID] = []
        failed_ids:     list[uuid.UUID]  = []

        for raw_post in raw_posts:
            processed_ids.append(raw_post.id)

            try:
                # ── Step 1: Extract hook ───────────────────────────────────────
                extraction_result = extractor.extract(
                    title=raw_post.title,
                    body=raw_post.body,
                    platform=raw_post.platform,
                    raw_post_id=str(raw_post.id),
                )

                if extraction_result is None:
                    HOOKS_REJECTED_TOTAL.labels(
                        platform=raw_post.platform,
                        rejection_reason="no_valid_hook",
                    ).inc()
                    total_filtered += 1
                    continue

                # ── Step 2: Compute virality score ─────────────────────────────
                virality_result = scorer.score(
                    platform=raw_post.platform,
                    primary_metric=raw_post.primary_metric,
                    comment_count=raw_post.comment_count,
                    share_count=raw_post.share_count,
                    published_at=raw_post.published_at,
                    view_count=raw_post.view_count,
                    ratio=raw_post.engagement_ratio,
                )

                if not virality_result.passes_threshold:
                    HOOKS_REJECTED_TOTAL.labels(
                        platform=raw_post.platform,
                        rejection_reason="below_virality_threshold",
                    ).inc()
                    total_filtered += 1
                    continue

                # ── Step 3: Normalize hook text for display ────────────────────
                display_text = normalize_for_display(extraction_result.hook_text)

                # ── Step 4: Compute ISO week number ────────────────────────────
                crawl_iso    = raw_post.crawled_at.isocalendar()
                week_number  = crawl_iso.week
                crawl_year   = crawl_iso.year

                # ── Step 5: Build hook dict for bulk insert ────────────────────
                hook_dict = {
                    "id":                    uuid.uuid4(),
                    "raw_post_id":           raw_post.id,
                    "platform":              raw_post.platform,
                    "post_url":              raw_post.url,
                    "post_title":            raw_post.title[:512],
                    "author":                raw_post.author,
                    "hook_text":             display_text,
                    "hook_hash":             compute_text_hash(display_text),
                    "extraction_source":     extraction_result.source,
                    "hook_signal_score":     extraction_result.signal_score,
                    "char_count":            extraction_result.char_count,
                    "word_count":            extraction_result.word_count,
                    "virality_score":        virality_result.score,
                    "engagement_metrics":    raw_post.engagement_metrics,
                    "published_at":          raw_post.published_at,
                    "crawled_at":            raw_post.crawled_at,
                    "week_number":           week_number,
                    "crawl_year":            crawl_year,
                    "crawl_run_id":          raw_post.crawl_run_id,
                    "is_trending":           False,
                    "is_emerging":           False,
                    "processing_state":      "extracted",
                }

                hooks_to_insert.append(hook_dict)
                total_extracted += 1

                HOOKS_EXTRACTED_TOTAL.labels(
                    platform=raw_post.platform
                ).inc()

            except Exception as exc:
                logger.error(
                    "Hook extraction failed for post",
                    extra={
                        "raw_post_id": str(raw_post.id),
                        "platform":    raw_post.platform,
                        "error":       str(exc),
                    },
                )
                failed_ids.append(raw_post.id)
                total_failed += 1

        # ── Batch write hooks to DB ────────────────────────────────────────────
        if hooks_to_insert:
            async with get_db_session() as session:
                hook_repo = HookRepository(session)
                inserted  = await hook_repo.bulk_insert_hooks(hooks_to_insert)

                logger.debug(
                    "Batch hooks inserted",
                    extra={
                        "attempted": len(hooks_to_insert),
                        "inserted":  inserted,
                    },
                )

        # ── Mark raw posts as processed ────────────────────────────────────────
        if processed_ids:
            async with get_db_session() as session:
                raw_repo = RawPostRepository(session)
                await raw_repo.mark_processing_state(
                    post_ids=processed_ids,
                    new_state="extracted",
                )

        if failed_ids:
            async with get_db_session() as session:
                raw_repo = RawPostRepository(session)
                await raw_repo.mark_processing_state(
                    post_ids=failed_ids,
                    new_state="failed",
                )

        batch_duration = time.monotonic() - batch_start
        total_processed += len(raw_posts)

        EXTRACTION_DURATION_SECONDS.labels(platform="all").observe(batch_duration)

        logger.info(
            "Extraction batch complete",
            extra={
                "batch_size":    len(raw_posts),
                "extracted":     len(hooks_to_insert),
                "filtered":      total_filtered,
                "failed":        total_failed,
                "duration_s":    f"{batch_duration:.2f}",
            },
        )

        # Short pause to prevent overwhelming the DB between batches
        await asyncio.sleep(0.1)

    # ── Final summary ─────────────────────────────────────────────────────────
    total_duration = time.monotonic() - start_time

    summary = {
        "total_processed":  total_processed,
        "hooks_extracted":  total_extracted,
        "hooks_filtered":   total_filtered,
        "hooks_failed":     total_failed,
        "duration_seconds": round(total_duration, 2),
        "extraction_rate":  (
            round((total_extracted / total_processed) * 100, 2)
            if total_processed > 0 else 0.0
        ),
    }

    logger.info(
        "Extract batch task complete",
        extra=summary,
    )

    return summary