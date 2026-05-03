#!/usr/bin/env python3
# scripts/run_single_crawl.py
# ─────────────────────────────────────────────────────────────────────────────
# Run a single crawl cycle for one platform without Celery.
#
# Useful for:
#   - Local development/testing
#   - Debugging a specific platform source
#   - One-off data collection runs
#
# Usage:
#   python scripts/run_single_crawl.py --platform reddit --limit 50
#   python scripts/run_single_crawl.py --platform hackernews --limit 100
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time
from datetime import datetime, timezone

# Add project root to path
sys.path.insert(0, ".")

from config.settings import Platform, get_settings
from src.sources.source_registry import SourceRegistry
from src.utils.db import get_db_session
from src.library.repositories.raw_post_repo import RawPostRepository
from src.utils.text_utils import compute_url_fingerprint

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("hook_mining.scripts.single_crawl")


async def run_crawl(platform_name: str, limit: int) -> None:
    """Run a single crawl cycle for the given platform."""
    settings = get_settings()
    start_time = time.monotonic()

    logger.info(
        "Starting single crawl",
        extra={"platform": platform_name, "limit": limit},
    )

    # Initialize source
    registry = SourceRegistry()
    source   = await registry.get_source(Platform(platform_name))

    if source is None:
        logger.error(f"Source '{platform_name}' not available or failed health check")
        return

    # Discover viral posts
    candidates = await source.discover_viral_posts(limit=limit)
    logger.info(f"Discovered {len(candidates)} candidates from {platform_name}")

    if not candidates:
        logger.warning("No candidates found — check API credentials and thresholds")
        return

    # Store in database
    now = datetime.now(tz=timezone.utc)
    iso_cal = now.isocalendar()

    post_dicts = []
    for candidate in candidates:
        post_dicts.append({
            "url":                candidate.url,
            "url_fingerprint":   compute_url_fingerprint(candidate.url),
            "title":             candidate.title,
            "body":              candidate.body,
            "platform":          candidate.platform.value,
            "author":            candidate.author,
            "published_at":      candidate.published_at,
            "crawled_at":        now,
            "primary_metric":    candidate.engagement_metrics.primary_metric,
            "engagement_metrics": {
                "primary_metric": candidate.engagement_metrics.primary_metric,
                "comment_count":  candidate.engagement_metrics.comment_count,
                "share_count":    candidate.engagement_metrics.share_count,
                "view_count":     candidate.engagement_metrics.view_count,
            },
            "is_self_post":      candidate.is_self_post,
            "processing_state":  "raw",
            "tags":              candidate.tags,
            "language":          candidate.language,
        })

    async with get_db_session() as session:
        repo     = RawPostRepository(session)
        inserted = await repo.bulk_insert_raw_posts(post_dicts)
        await session.commit()

    duration = time.monotonic() - start_time

    logger.info(
        "Single crawl complete",
        extra={
            "platform":       platform_name,
            "discovered":     len(candidates),
            "inserted":       inserted,
            "duplicates":     len(candidates) - inserted,
            "duration_secs":  f"{duration:.1f}",
        },
    )

    # Print summary
    print(f"\n{'='*60}")
    print(f"  Crawl Summary — {platform_name.upper()}")
    print(f"{'='*60}")
    print(f"  Posts discovered:  {len(candidates)}")
    print(f"  Posts inserted:    {inserted}")
    print(f"  Duplicates:       {len(candidates) - inserted}")
    print(f"  Duration:         {duration:.1f}s")
    print(f"  Week:             {iso_cal.year}-W{iso_cal.week:02d}")
    print(f"{'='*60}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Run a single crawl cycle for one platform",
    )
    parser.add_argument(
        "--platform",
        type=str,
        required=True,
        choices=["reddit", "hackernews", "linkedin", "twitter"],
        help="Platform to crawl",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum posts to discover (default: 50)",
    )

    args = parser.parse_args()
    asyncio.run(run_crawl(args.platform, args.limit))


if __name__ == "__main__":
    main()
