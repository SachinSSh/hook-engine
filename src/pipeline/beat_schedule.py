# src/pipeline/beat_schedule.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery beat schedule definitions for the Hook Mining Engine.
#
# This module is imported by celery_app.py to configure the beat schedule.
# Keeping it separate makes it easy to modify the schedule without
# touching the Celery app configuration.
#
# All times are UTC. The pipeline runs every Monday morning:
# - 02:00 UTC: Reddit crawl
# - 02:30 UTC: HackerNews crawl
# - 03:00 UTC: LinkedIn crawl
# - 03:30 UTC: Twitter crawl
# - 05:00 UTC: Extract batch (after all crawls expected to finish)
# - 06:00 UTC: Classify batch (after extraction)
# - 08:00 UTC: Trend analysis (after classification)
#
# Buffer times between stages account for variable crawl durations.
# In practice, all crawls finish well within the 3-hour window.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from celery.schedules import crontab

# ── Schedule configuration dictionary ─────────────────────────────────────────
# Imported and applied to app.conf.beat_schedule in celery_app.py

BEAT_SCHEDULE: dict = {

    # ─────────────────────────────────────────────────────────────────────────
    # WEEKLY CRAWL JOBS — every Monday, staggered by 30 minutes
    # day_of_week=1 = Monday (ISO weekday)
    # ─────────────────────────────────────────────────────────────────────────

    "weekly-reddit-crawl": {
        "task":    "src.pipeline.tasks.crawl_task.run_platform_crawl",
        "schedule": crontab(
            hour=2,
            minute=0,
            day_of_week=1,
        ),
        "args":    ("reddit",),
        "kwargs":  {},
        "options": {
            "queue":   "crawl",
            "expires": 82800,       # Task expires after 23 hours (don't run stale)
        },
        "relative": False,
    },

    "weekly-hackernews-crawl": {
        "task":    "src.pipeline.tasks.crawl_task.run_platform_crawl",
        "schedule": crontab(
            hour=2,
            minute=30,
            day_of_week=1,
        ),
        "args":    ("hackernews",),
        "options": {
            "queue":   "crawl",
            "expires": 82800,
        },
    },

    "weekly-linkedin-crawl": {
        "task":    "src.pipeline.tasks.crawl_task.run_platform_crawl",
        "schedule": crontab(
            hour=3,
            minute=0,
            day_of_week=1,
        ),
        "args":    ("linkedin",),
        "options": {
            "queue":   "crawl",
            "expires": 82800,
        },
    },

    "weekly-twitter-crawl": {
        "task":    "src.pipeline.tasks.crawl_task.run_platform_crawl",
        "schedule": crontab(
            hour=3,
            minute=30,
            day_of_week=1,
        ),
        "args":    ("twitter",),
        "options": {
            "queue":   "crawl",
            "expires": 82800,
        },
    },

    # ─────────────────────────────────────────────────────────────────────────
    # WEEKLY EXTRACT JOB — Monday 05:00 UTC
    # 90-minute buffer after last crawl (Twitter at 03:30)
    # ─────────────────────────────────────────────────────────────────────────

    "weekly-extract-all": {
        "task":    "src.pipeline.tasks.extract_task.run_extract_batch",
        "schedule": crontab(
            hour=5,
            minute=0,
            day_of_week=1,
        ),
        "args":    (),
        "options": {
            "queue":   "extract",
            "expires": 82800,
        },
    },

    # ─────────────────────────────────────────────────────────────────────────
    # WEEKLY CLASSIFY JOB — Monday 06:00 UTC
    # 1-hour buffer after extract (extraction typically takes 20-40 minutes)
    # ─────────────────────────────────────────────────────────────────────────

    "weekly-classify-all": {
        "task":    "src.pipeline.tasks.classify_task.run_classify_batch",
        "schedule": crontab(
            hour=6,
            minute=0,
            day_of_week=1,
        ),
        "args":    (),
        "options": {
            "queue":   "classify",
            "expires": 82800,
        },
    },

    # ─────────────────────────────────────────────────────────────────────────
    # WEEKLY TREND ANALYSIS — Monday 08:00 UTC
    # 2-hour buffer after classify (classification typically takes 30-60 minutes)
    # ─────────────────────────────────────────────────────────────────────────

    "weekly-trend-analysis": {
        "task":    "src.pipeline.tasks.trend_task.run_weekly_trends",
        "schedule": crontab(
            hour=8,
            minute=0,
            day_of_week=1,
        ),
        "args":    (),
        "options": {
            "queue":   "trend",
            "expires": 82800,
        },
    },

    # ─────────────────────────────────────────────────────────────────────────
    # HEALTH CHECKS — runs every 30 minutes all week
    # Updates bloom filter saturation metric for Grafana
    # ─────────────────────────────────────────────────────────────────────────

    "bloom-filter-health-check": {
        "task":    "src.pipeline.tasks.trend_task.run_weekly_trends",
        "schedule": crontab(minute="*/30"),   # Every 30 minutes
        "args":    (),
        "enabled": False,   # Enable when bloom filter monitoring task is added
    },
}


# ── Schedule summary for logging ──────────────────────────────────────────────

def get_schedule_summary() -> list[dict]:
    """
    Returns a human-readable summary of all scheduled tasks.
    Logged at startup and available via GET /info.
    """
    summary = []
    for name, config in BEAT_SCHEDULE.items():
        schedule = config.get("schedule", "")
        summary.append({
            "name":     name,
            "task":     config.get("task", ""),
            "schedule": str(schedule),
            "args":     config.get("args", ()),
            "queue":    config.get("options", {}).get("queue", "default"),
            "enabled":  config.get("enabled", True),
        })
    return summary