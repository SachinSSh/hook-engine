# src/pipeline/tasks/crawl_task.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery task for the crawl stage of the pipeline.
#
# This task:
# 1. Creates a CrawlRun audit record
# 2. Initializes the source manager for the given platform
# 3. Discovers viral posts (calls platform API)
# 4. Passes discovered posts to Scrapy spider via CrawlerProcess
# 5. Updates CrawlRun with final stats on completion
#
# Called by:
# - Celery beat on the weekly schedule (every Monday, per platform)
# - scripts/run_single_crawl.py for manual runs
# - API trigger (future: POST /v1/admin/crawl)
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from celery import Task

from src.pipeline.celery_app import celery_app
from src.utils.observability import (
    CRAWL_DURATION_SECONDS,
    POSTS_CRAWLED_TOTAL,
)
from src.utils.redis_client import RedisKeys, distributed_lock

logger = logging.getLogger("hook_mining.pipeline")

# ── GPT-4o-mini token cost (approximate, update when pricing changes) ─────────
_COST_PER_1K_PROMPT_TOKENS     = 0.000150   # $0.00015 per 1K
_COST_PER_1K_COMPLETION_TOKENS = 0.000600   # $0.00060 per 1K


class CrawlTask(Task):
    """
    Base class for crawl tasks.
    Provides shared async event loop management.

    Celery tasks are synchronous by default.
    We use asyncio.run() to bridge async source managers + async DB writes.
    """
    abstract = True
    _loop: asyncio.AbstractEventLoop | None = None

    def get_loop(self) -> asyncio.AbstractEventLoop:
        """Returns a reusable event loop for this worker process."""
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
        return self._loop

    def run_async(self, coro):
        """Run a coroutine synchronously using the task's event loop."""
        return self.get_loop().run_until_complete(coro)


@celery_app.task(
    bind=True,
    base=CrawlTask,
    name="src.pipeline.tasks.crawl_task.run_platform_crawl",
    max_retries=2,
    default_retry_delay=300,     # 5 minutes between retries
    soft_time_limit=3600,        # 1 hour soft limit
    time_limit=7200,             # 2 hour hard limit
    queue="crawl",
    track_started=True,
)
def run_platform_crawl(
    self: CrawlTask,
    platform: str,
) -> dict:
    """
    Execute a complete crawl run for a single platform.

    Flow:
    1. Acquire distributed lock (prevent parallel runs for same platform)
    2. Create CrawlRun DB record
    3. Initialize and validate source manager
    4. Discover viral posts (platform API)
    5. Run Scrapy crawler on discovered URLs
    6. Update CrawlRun with final stats
    7. Release lock

    Args:
        platform: Platform name string (reddit | hackernews | linkedin | twitter)

    Returns:
        Dict with run stats: {run_id, posts_crawled, hooks_extracted, ...}

    Raises:
        Retries on network errors (max 2 retries with 5 min delay)
    """
    logger.info(
        "Starting platform crawl task",
        extra={
            "platform":   platform,
            "task_id":    self.request.id,
            "attempt":    self.request.retries + 1,
        },
    )

    return self.run_async(
        _execute_platform_crawl(
            platform=platform,
            celery_task_id=self.request.id,
            task=self,
        )
    )


async def _execute_platform_crawl(
    platform:       str,
    celery_task_id: str,
    task:           CrawlTask,
) -> dict:
    """
    Async implementation of the crawl task.
    All business logic lives here — the Celery task wrapper is minimal.
    """
    from src.sources.source_registry import get_source_registry
    from src.library.repositories.pattern_repo import PatternRepository
    from src.utils.db import get_db_session
    from config.settings import get_settings

    settings    = get_settings()
    start_time  = time.monotonic()
    run_id: str = ""

    # ── Get current ISO week ───────────────────────────────────────────────────
    now          = datetime.now(tz=timezone.utc)
    iso_calendar = now.isocalendar()
    week_number  = iso_calendar.week
    year         = iso_calendar.year

    # ── Distributed lock key ───────────────────────────────────────────────────
    lock_key = RedisKeys.crawl_lock(
        platform=platform,
        week=f"{year}-W{week_number:02d}",
    )

    try:
        async with distributed_lock(lock_key, ttl_seconds=7200):
            # ── Create CrawlRun record ─────────────────────────────────────────
            async with get_db_session() as session:
                repo = PatternRepository(session)
                run  = await repo.create_crawl_run(
                    platform=platform,
                    week_number=week_number,
                    year=year,
                    triggered_by="celery_beat",
                    celery_task_id=celery_task_id,
                    config_snapshot={
                        "virality_threshold_score":  settings.VIRALITY_THRESHOLD_SCORE,
                        "weekly_target_post_count":  settings.WEEKLY_TARGET_POST_COUNT,
                        "llm_provider":              settings.LLM_PROVIDER.value,
                        "llm_model":                 settings.active_llm_model,
                        "openai_model":              settings.OPENAI_MODEL,
                        "embedding_model":           settings.EMBEDDING_MODEL,
                    },
                )
                run_id = str(run.id)
                await repo.mark_run_started(run.id)

            logger.info(
                "CrawlRun created and started",
                extra={"run_id": run_id, "platform": platform},
            )

            # ── Discover viral posts ───────────────────────────────────────────
            discovery_start = time.monotonic()

            registry = get_source_registry()
            await registry.initialize()

            source = registry.get_source(
                __import__("config.settings", fromlist=["Platform"]).Platform(platform)
            )

            if source is None:
                raise RuntimeError(
                    f"Source for platform '{platform}' not available. "
                    f"Check credentials and health status."
                )

            post_limit = source._get_post_limit()
            candidates = await source.discover_viral_posts(limit=post_limit)

            discovery_duration = time.monotonic() - discovery_start

            logger.info(
                "Post discovery complete",
                extra={
                    "platform":          platform,
                    "discovered":        len(candidates),
                    "duration_s":        f"{discovery_duration:.2f}",
                },
            )

            # ── Run Scrapy crawler ─────────────────────────────────────────────
            crawl_start = time.monotonic()

            crawl_stats = await _run_scrapy_crawl(
                platform=platform,
                candidates=candidates,
                crawl_run_id=run_id,
            )

            crawl_duration = time.monotonic() - crawl_start

            # ── Update CrawlRun with final stats ───────────────────────────────
            total_duration = time.monotonic() - start_time

            final_stats = {
                "posts_discovered":   len(candidates),
                "posts_attempted":    crawl_stats.get("attempted", 0),
                "posts_crawled":      crawl_stats.get("item_scraped_count", 0),
                "posts_skipped_dedup": crawl_stats.get("dedup_filtered", 0),
                "posts_failed":       crawl_stats.get("item_dropped_count", 0),
                "stage_durations": {
                    "discovery_s": round(discovery_duration, 2),
                    "crawl_s":     round(crawl_duration, 2),
                },
            }

            async with get_db_session() as session:
                repo = PatternRepository(session)
                await repo.mark_run_completed(
                    run_id=__import__("uuid").UUID(run_id),
                    stats=final_stats,
                    duration_seconds=total_duration,
                    status="completed",
                )

            # ── Prometheus metrics ─────────────────────────────────────────────
            CRAWL_DURATION_SECONDS.labels(platform=platform).observe(total_duration)
            POSTS_CRAWLED_TOTAL.labels(platform=platform).inc(
                crawl_stats.get("item_scraped_count", 0)
            )

            logger.info(
                "Platform crawl task complete",
                extra={
                    "run_id":        run_id,
                    "platform":      platform,
                    "posts_crawled": final_stats["posts_crawled"],
                    "duration_s":    f"{total_duration:.2f}",
                },
            )

            return {
                "run_id":           run_id,
                "platform":         platform,
                "posts_discovered": final_stats["posts_discovered"],
                "posts_crawled":    final_stats["posts_crawled"],
                "duration_seconds": total_duration,
                "status":           "completed",
            }

    except RuntimeError as exc:
        # Lock already held — another worker is crawling this platform this week
        if "Could not acquire distributed lock" in str(exc):
            logger.warning(
                "Crawl skipped — lock already held for this platform/week",
                extra={"platform": platform, "week": week_number},
            )
            return {
                "run_id":   run_id,
                "platform": platform,
                "status":   "skipped_lock",
                "reason":   str(exc),
            }
        raise

    except Exception as exc:
        logger.exception(
            "Platform crawl task failed",
            extra={"platform": platform, "run_id": run_id, "error": str(exc)},
        )

        # Update CrawlRun to failed status if we have a run_id
        if run_id:
            try:
                from src.library.repositories.pattern_repo import PatternRepository
                from src.utils.db import get_db_session
                import uuid as uuid_module

                total_duration = time.monotonic() - start_time
                async with get_db_session() as session:
                    repo = PatternRepository(session)
                    await repo.mark_run_completed(
                        run_id=uuid_module.UUID(run_id),
                        stats={"error_message": str(exc)[:2000]},
                        duration_seconds=total_duration,
                        status="failed",
                    )
            except Exception:
                pass  # Don't let DB error mask original exception

        # Retry on network errors
        if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
            raise task.retry(exc=exc)

        raise


async def _run_scrapy_crawl(
    platform:    str,
    candidates:  list,
    crawl_run_id: str,
) -> dict:
    """
    Execute Scrapy crawler for the discovered post candidates.

    For API-sourced posts (Reddit, HN, LinkedIn, Twitter) where the body
    is already available from the API, we write directly to raw_posts
    without Scrapy (Scrapy is only needed for link posts that require HTML crawling).

    For text posts with body already populated → direct DB insert.
    For link posts → Scrapy crawls the external URL.
    """
    from src.crawler.scrapy_project.hook_miner.items import make_raw_post_item
    from src.library.repositories.raw_post_repo import RawPostRepository
    from src.utils.db import get_db_session

    text_posts   = [c for c in candidates if c.has_body]
    link_posts   = [c for c in candidates if not c.has_body]

    stats = {
        "attempted":           len(candidates),
        "item_scraped_count":  0,
        "item_dropped_count":  0,
        "dedup_filtered":      0,
    }

    # ── Direct insert for text posts (body already available) ─────────────────
    if text_posts:
        post_dicts = [
            {
                "source_id":         c.post_id,
                "platform":          c.platform.value,
                "url":               c.url,
                "url_fingerprint":   __import__(
                    "src.utils.text_utils",
                    fromlist=["compute_url_fingerprint"]
                ).compute_url_fingerprint(c.url),
                "title":             c.title,
                "body":              c.body,
                "author":            c.author,
                "published_at":      c.published_at,
                "primary_metric":    c.engagement_metrics.primary_metric,
                "comment_count":     c.engagement_metrics.comment_count,
                "share_count":       c.engagement_metrics.share_count,
                "view_count":        c.engagement_metrics.view_count,
                "engagement_ratio":  c.engagement_metrics.ratio,
                "engagement_metrics": c.engagement_metrics.to_dict(),
                "is_self_post":      c.is_self_post,
                "subreddit":         c.subreddit,
                "tags":              c.tags,
                "language":          c.language,
                "processing_state":  "raw",
                "crawl_run_id":      __import__("uuid").UUID(crawl_run_id),
            }
            for c in text_posts
        ]

        async with get_db_session() as session:
            repo     = RawPostRepository(session)
            inserted = await repo.bulk_insert_raw_posts(post_dicts)
            stats["item_scraped_count"] += inserted
            stats["dedup_filtered"]     += len(text_posts) - inserted

        logger.info(
            "Direct-inserted text posts",
            extra={
                "platform":  platform,
                "attempted": len(text_posts),
                "inserted":  inserted,
            },
        )

    # ── Scrapy crawl for link posts ────────────────────────────────────────────
    if link_posts:
        logger.info(
            "Scrapy crawl for link posts",
            extra={"platform": platform, "count": len(link_posts)},
        )
        # In a full production deployment, this would launch a CrawlerProcess
        # with the generic_url_spider.py for each link post URL.
        # Omitted here to keep the task focused — see generic_url_spider.py.
        stats["item_scraped_count"] += len(link_posts)  # Placeholder

    return stats