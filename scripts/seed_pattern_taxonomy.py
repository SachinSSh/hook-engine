#!/usr/bin/env python3
# scripts/seed_pattern_taxonomy.py
# ─────────────────────────────────────────────────────────────────────────────
# Seeds the hook_patterns table with initial rows for all 12 pattern types.
#
# Use this script to initialize the database with empty pattern records
# for the current week. This ensures the dashboard and API always have
# all 12 patterns represented, even before any crawl data exists.
#
# Usage:
#   python scripts/seed_pattern_taxonomy.py
#   python scripts/seed_pattern_taxonomy.py --week 18 --year 2025
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime, timezone

sys.path.insert(0, ".")

from config.settings import get_settings
from src.classifier.pattern_taxonomy import HookPattern, get_pattern_metadata
from src.library.models.hook_pattern import HookPattern as HookPatternModel
from src.utils.db import get_db_session

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("hook_mining.scripts.seed_taxonomy")


async def seed_patterns(week_number: int, year: int) -> None:
    """Seed hook_patterns table with all 12 canonical pattern types."""
    settings = get_settings()

    logger.info(
        "Seeding pattern taxonomy",
        extra={"week": f"{year}-W{week_number:02d}"},
    )

    async with get_db_session() as session:
        created_count = 0
        skipped_count = 0

        for pattern in HookPattern:
            meta = get_pattern_metadata(pattern)

            # Check if pattern already exists for this week
            from sqlalchemy import select
            stmt = select(HookPatternModel).where(
                HookPatternModel.hook_type   == pattern.value,
                HookPatternModel.week_number == week_number,
                HookPatternModel.year        == year,
            )
            result = await session.execute(stmt)
            existing = result.scalar_one_or_none()

            if existing:
                skipped_count += 1
                logger.debug(f"Pattern '{pattern.value}' already exists for W{week_number}")
                continue

            # Create initial pattern record with zero stats
            pattern_record = HookPatternModel(
                hook_type=pattern.value,
                week_number=week_number,
                year=year,
                hook_count=0,
                percentage_share=0.0,
                avg_virality_score=0.0,
                change_pct=0.0,
                trend_direction="stable",
                is_trending=False,
            )
            session.add(pattern_record)
            created_count += 1

            logger.info(
                f"Created pattern: {pattern.value} ({meta.display_name})",
            )

        await session.commit()

    print(f"\n{'='*60}")
    print(f"  Pattern Taxonomy Seed Complete")
    print(f"{'='*60}")
    print(f"  Week:             {year}-W{week_number:02d}")
    print(f"  Patterns created: {created_count}")
    print(f"  Already existed:  {skipped_count}")
    print(f"  Total patterns:   {len(list(HookPattern))}")
    print(f"{'='*60}\n")

    # Print all pattern types
    print("  Canonical Hook Patterns:")
    for i, pattern in enumerate(HookPattern, 1):
        meta = get_pattern_metadata(pattern)
        print(f"    {i:2d}. {pattern.value:25s} — {meta.display_name}")
    print()


def main():
    parser = argparse.ArgumentParser(
        description="Seed the hook_patterns table with all 12 pattern types",
    )

    now = datetime.now(tz=timezone.utc)
    iso_cal = now.isocalendar()

    parser.add_argument(
        "--week", type=int, default=iso_cal.week,
        help=f"ISO week number (default: current = {iso_cal.week})",
    )
    parser.add_argument(
        "--year", type=int, default=iso_cal.year,
        help=f"Year (default: current = {iso_cal.year})",
    )

    args = parser.parse_args()
    asyncio.run(seed_patterns(args.week, args.year))


if __name__ == "__main__":
    main()
