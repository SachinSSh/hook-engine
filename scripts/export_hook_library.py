#!/usr/bin/env python3
# scripts/export_hook_library.py
# ─────────────────────────────────────────────────────────────────────────────
# Exports the hook library to CSV or JSON files.
#
# Useful for:
#   - Sharing the hook library with non-technical stakeholders
#   - Creating offline backups of the hook data
#   - Importing into spreadsheet tools or notebooks
#
# Usage:
#   python scripts/export_hook_library.py --format csv --output hooks_export.csv
#   python scripts/export_hook_library.py --format json --min-score 70
#   python scripts/export_hook_library.py --platform reddit --hook-type curiosity_gap
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, ".")

from config.settings import get_settings
from src.library.repositories.hook_repo import HookRepository
from src.utils.db import get_db_session

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("hook_mining.scripts.export")


async def export_hooks(
    output_path: str,
    format:      str,
    platform:    str | None,
    hook_type:   str | None,
    min_score:   float,
    max_results: int,
) -> None:
    """Export hooks matching the given filters."""
    async with get_db_session() as session:
        repo = HookRepository(session)

        hooks, total = await repo.search_by_filters(
            platform=platform,
            hook_type=hook_type,
            min_score=min_score,
            page=1,
            page_size=max_results,
        )

    if not hooks:
        print("No hooks found matching the given filters.")
        return

    output = Path(output_path)

    if format == "csv":
        _export_csv(hooks, output)
    else:
        _export_json(hooks, output)

    print(f"\n  Exported {len(hooks)} hooks (out of {total} total) to: {output}")
    print(f"  Format: {format.upper()}")
    if platform:
        print(f"  Platform filter: {platform}")
    if hook_type:
        print(f"  Hook type filter: {hook_type}")
    print(f"  Min score: {min_score}")
    print()


def _export_csv(hooks: list, output: Path) -> None:
    """Write hooks to CSV file."""
    fieldnames = [
        "id", "hook_text", "hook_type", "platform", "virality_score",
        "emotional_trigger", "value_promise", "classifier_confidence",
        "post_url", "author", "published_at", "week_number",
        "is_trending", "is_emerging", "crawled_at",
    ]

    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()

        for hook in hooks:
            writer.writerow({
                "id":                    str(hook.id),
                "hook_text":             hook.hook_text,
                "hook_type":             hook.hook_type or "",
                "platform":              hook.platform,
                "virality_score":        hook.virality_score,
                "emotional_trigger":     hook.emotional_trigger or "",
                "value_promise":         hook.value_promise or "",
                "classifier_confidence": hook.classifier_confidence,
                "post_url":              hook.post_url,
                "author":                hook.author,
                "published_at":          hook.published_at.isoformat() if hook.published_at else "",
                "week_number":           hook.week_number,
                "is_trending":           hook.is_trending,
                "is_emerging":           hook.is_emerging,
                "crawled_at":            hook.crawled_at.isoformat() if hook.crawled_at else "",
            })


def _export_json(hooks: list, output: Path) -> None:
    """Write hooks to JSON file."""
    data = []
    for hook in hooks:
        data.append({
            "id":                    str(hook.id),
            "hook_text":             hook.hook_text,
            "hook_type":             hook.hook_type,
            "platform":              hook.platform,
            "virality_score":        hook.virality_score,
            "emotional_trigger":     hook.emotional_trigger,
            "value_promise":         hook.value_promise,
            "classifier_confidence": hook.classifier_confidence,
            "post_url":              hook.post_url,
            "author":                hook.author,
            "published_at":          hook.published_at.isoformat() if hook.published_at else None,
            "week_number":           hook.week_number,
            "is_trending":           hook.is_trending,
            "is_emerging":           hook.is_emerging,
        })

    with output.open("w", encoding="utf-8") as f:
        json.dump({"hooks": data, "total": len(data)}, f, indent=2)


def main():
    parser = argparse.ArgumentParser(
        description="Export hook library to CSV or JSON",
    )
    parser.add_argument(
        "--output", "-o", type=str, default="hooks_export.csv",
        help="Output file path (default: hooks_export.csv)",
    )
    parser.add_argument(
        "--format", "-f", type=str, default="csv", choices=["csv", "json"],
        help="Export format (default: csv)",
    )
    parser.add_argument(
        "--platform", type=str, default=None,
        choices=["reddit", "hackernews", "linkedin", "twitter"],
        help="Filter by platform",
    )
    parser.add_argument(
        "--hook-type", type=str, default=None,
        help="Filter by hook type (e.g., curiosity_gap, transformation)",
    )
    parser.add_argument(
        "--min-score", type=float, default=0.0,
        help="Minimum virality score (default: 0.0)",
    )
    parser.add_argument(
        "--max-results", type=int, default=5000,
        help="Maximum number of hooks to export (default: 5000)",
    )

    args = parser.parse_args()
    asyncio.run(export_hooks(
        output_path=args.output,
        format=args.format,
        platform=args.platform,
        hook_type=args.hook_type,
        min_score=args.min_score,
        max_results=args.max_results,
    ))


if __name__ == "__main__":
    main()
