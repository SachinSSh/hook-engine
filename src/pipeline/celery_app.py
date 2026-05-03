# src/pipeline/celery_app.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery application factory for the Hook Mining Engine pipeline.
#
# Celery coordinates the weekly pipeline execution:
# - celery beat:   Triggers crawl tasks on schedule (every Monday 2AM UTC)
# - celery worker: Executes crawl, extract, classify, and trend tasks
# - flower:        Web UI for monitoring task queues and worker health
#
# Architecture:
# - Redis as both broker AND result backend
# - 4 dedicated task queues (crawl, extract, classify, trend)
#   Separation allows independent scaling of CPU-heavy vs I/O-heavy stages
# - Tasks are idempotent — safe to retry on failure
# - All task state is persisted in Redis (survives worker restarts)
#
# Start commands:
#   Worker: celery -A src.pipeline.celery_app worker -Q crawl,extract,classify,trend
#   Beat:   celery -A src.pipeline.celery_app beat --scheduler django_celery_beat.schedulers:DatabaseScheduler
#   Flower: celery -A src.pipeline.celery_app flower --port=5555
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging

from celery import Celery
from celery.signals import (
    task_failure,
    task_postrun,
    task_prerun,
    task_retry,
    worker_ready,
    worker_shutdown,
)
from kombu import Exchange, Queue

from config.settings import get_settings

logger = logging.getLogger("hook_mining.pipeline")

# ── Celery app factory ────────────────────────────────────────────────────────

def create_celery_app() -> Celery:
    """
    Creates and fully configures the Celery application.

    Using a factory function allows tests to create isolated Celery instances
    with in-memory brokers without affecting the production configuration.
    """
    settings = get_settings()

    app = Celery(
        main="hook_mining_engine",
        broker=settings.CELERY_BROKER_URL,
        backend=settings.CELERY_RESULT_BACKEND,
    )

    # ── Core configuration ────────────────────────────────────────────────────
    app.conf.update(
        # Serialization
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],

        # Timezone
        timezone="UTC",
        enable_utc=True,

        # Result expiry — keep results in Redis for 24 hours
        result_expires=86400,

        # Task execution limits
        task_soft_time_limit=settings.CELERY_TASK_SOFT_TIME_LIMIT,  # Raises SoftTimeLimitExceeded
        task_time_limit=settings.CELERY_TASK_TIME_LIMIT,             # Hard kill

        # Retry policy for unexpected failures
        task_acks_late=True,            # Acknowledge AFTER task completes (safer)
        task_reject_on_worker_lost=True, # Re-queue if worker dies mid-task

        # Concurrency — IO-heavy tasks benefit from higher concurrency
        worker_concurrency=4,
        worker_prefetch_multiplier=1,   # One task at a time per worker (prevents starvation)

        # Task result tracking
        task_track_started=True,        # Marks task as STARTED when worker picks it up
        task_send_sent_event=True,      # Enables Flower monitoring

        # Auto-discover tasks from all registered modules
        include=[
            "src.pipeline.tasks.crawl_task",
            "src.pipeline.tasks.extract_task",
            "src.pipeline.tasks.classify_task",
            "src.pipeline.tasks.trend_task",
        ],
    )

    # ── Queue definitions ─────────────────────────────────────────────────────
    # Separate queues allow independent scaling per stage:
    # - crawl:    Network I/O heavy — needs high concurrency
    # - extract:  CPU moderate (spaCy) — medium concurrency
    # - classify: API I/O (OpenAI) — limited by API rate limits
    # - trend:    Light computation — single worker is fine

    default_exchange = Exchange("hook_mining", type="direct")

    app.conf.task_queues = (
        Queue("crawl",    Exchange("crawl",    type="direct"), routing_key="crawl"),
        Queue("extract",  Exchange("extract",  type="direct"), routing_key="extract"),
        Queue("classify", Exchange("classify", type="direct"), routing_key="classify"),
        Queue("trend",    Exchange("trend",    type="direct"), routing_key="trend"),
        Queue("default",  default_exchange,                    routing_key="default"),
    )

    app.conf.task_default_queue   = "default"
    app.conf.task_default_exchange = "hook_mining"
    app.conf.task_default_routing_key = "default"

    # ── Task routing ──────────────────────────────────────────────────────────
    # Routes each task module to its dedicated queue
    app.conf.task_routes = {
        "src.pipeline.tasks.crawl_task.*":    {"queue": "crawl"},
        "src.pipeline.tasks.extract_task.*":  {"queue": "extract"},
        "src.pipeline.tasks.classify_task.*": {"queue": "classify"},
        "src.pipeline.tasks.trend_task.*":    {"queue": "trend"},
    }

    # ── Beat schedule ─────────────────────────────────────────────────────────
    # Weekly pipeline schedule — all times UTC
    # Staggered starts prevent resource contention
    _configure_beat_schedule(app, settings)

    return app


def _configure_beat_schedule(app: Celery, settings) -> None:
    """Configure the Celery beat periodic task schedule."""
    from celery.schedules import crontab

    app.conf.beat_schedule = {
        # ── Weekly crawl jobs (Monday, staggered by 30 minutes) ───────────────
        "weekly-reddit-crawl": {
            "task":     "src.pipeline.tasks.crawl_task.run_platform_crawl",
            "schedule": crontab(hour=2, minute=0, day_of_week=1),   # Mon 02:00 UTC
            "args":     ("reddit",),
            "options":  {"queue": "crawl"},
        },
        "weekly-hackernews-crawl": {
            "task":     "src.pipeline.tasks.crawl_task.run_platform_crawl",
            "schedule": crontab(hour=2, minute=30, day_of_week=1),  # Mon 02:30 UTC
            "args":     ("hackernews",),
            "options":  {"queue": "crawl"},
        },
        "weekly-linkedin-crawl": {
            "task":     "src.pipeline.tasks.crawl_task.run_platform_crawl",
            "schedule": crontab(hour=3, minute=0, day_of_week=1),   # Mon 03:00 UTC
            "args":     ("linkedin",),
            "options":  {"queue": "crawl"},
        },
        "weekly-twitter-crawl": {
            "task":     "src.pipeline.tasks.crawl_task.run_platform_crawl",
            "schedule": crontab(hour=3, minute=30, day_of_week=1),  # Mon 03:30 UTC
            "args":     ("twitter",),
            "options":  {"queue": "crawl"},
        },

        # ── Weekly extract batch (runs after all crawls) ───────────────────────
        "weekly-extract-all": {
            "task":     "src.pipeline.tasks.extract_task.run_extract_batch",
            "schedule": crontab(hour=5, minute=0, day_of_week=1),   # Mon 05:00 UTC
            "args":     (),
            "options":  {"queue": "extract"},
        },

        # ── Weekly classify batch ─────────────────────────────────────────────
        "weekly-classify-all": {
            "task":     "src.pipeline.tasks.classify_task.run_classify_batch",
            "schedule": crontab(hour=6, minute=0, day_of_week=1),   # Mon 06:00 UTC
            "args":     (),
            "options":  {"queue": "classify"},
        },

        # ── Weekly trend analysis (after classification completes) ─────────────
        "weekly-trend-analysis": {
            "task":     "src.pipeline.tasks.trend_task.run_weekly_trends",
            "schedule": crontab(hour=8, minute=0, day_of_week=1),   # Mon 08:00 UTC
            "args":     (),
            "options":  {"queue": "trend"},
        },
    }


# ── Signal handlers ───────────────────────────────────────────────────────────

@worker_ready.connect
def on_worker_ready(sender, **kwargs) -> None:
    """Log when a Celery worker is ready to process tasks."""
    logger.info(
        "Celery worker ready",
        extra={"hostname": sender.hostname},
    )


@worker_shutdown.connect
def on_worker_shutdown(sender, **kwargs) -> None:
    """Log when a Celery worker is shutting down."""
    logger.info(
        "Celery worker shutting down",
        extra={"hostname": sender.hostname},
    )


@task_prerun.connect
def on_task_prerun(task_id, task, args, kwargs, **extras) -> None:
    """Log task start with key metadata."""
    logger.info(
        "Task started",
        extra={
            "task_id":   task_id,
            "task_name": task.name,
            "args":      str(args)[:100],
        },
    )


@task_postrun.connect
def on_task_postrun(task_id, task, args, kwargs, retval, state, **extras) -> None:
    """Log task completion."""
    logger.info(
        "Task completed",
        extra={
            "task_id":   task_id,
            "task_name": task.name,
            "state":     state,
        },
    )


@task_failure.connect
def on_task_failure(task_id, exception, traceback, sender, **kwargs) -> None:
    """Log task failures with full exception context."""
    logger.error(
        "Task failed",
        extra={
            "task_id":    task_id,
            "task_name":  sender.name,
            "error":      str(exception),
            "error_type": type(exception).__name__,
        },
    )


@task_retry.connect
def on_task_retry(request, reason, einfo, **kwargs) -> None:
    """Log task retries."""
    logger.warning(
        "Task retrying",
        extra={
            "task_id": request.id,
            "reason":  str(reason),
            "retries": request.retries,
        },
    )


# ── Module-level app instance ──────────────────────────────────────────────────
# Imported by all task modules and the CLI startup commands

celery_app = create_celery_app()