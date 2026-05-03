#!/usr/bin/env python3
# scripts/backfill_embeddings.py
# ─────────────────────────────────────────────────────────────────────────────
# Backfills embedding vectors for classified hooks that are missing them.
#
# Use this script when:
#   - The embedding step was skipped during initial pipeline runs
#   - You upgraded the embedding model and want to regenerate
#   - New hooks were imported without embeddings
#
# Usage:
#   python scripts/backfill_embeddings.py
#   python scripts/backfill_embeddings.py --batch-size 100 --limit 1000
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time

sys.path.insert(0, ".")

from config.settings import get_settings
from src.extractor.embedding_generator import EmbeddingGenerator
from src.library.repositories.hook_repo import HookRepository
from src.utils.db import get_db_session

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("hook_mining.scripts.backfill_embeddings")


async def backfill(batch_size: int, limit: int) -> None:
    """Backfill embeddings for hooks missing them."""
    settings  = get_settings()
    generator = EmbeddingGenerator()
    start_time = time.monotonic()

    total_processed = 0
    total_embedded  = 0

    logger.info(
        "Starting embedding backfill",
        extra={
            "model":      settings.EMBEDDING_MODEL,
            "dimension":  settings.EMBEDDING_DIMENSION,
            "batch_size": batch_size,
            "limit":      limit,
        },
    )

    while total_processed < limit:
        fetch_count = min(batch_size, limit - total_processed)

        async with get_db_session() as session:
            repo  = HookRepository(session)
            hooks = await repo.get_hooks_without_embeddings(limit=fetch_count)

            if not hooks:
                logger.info("No more hooks without embeddings — backfill complete")
                break

            # Generate embeddings in batch
            texts      = [hook.hook_text for hook in hooks]
            embeddings = await generator.generate_batch(texts)

            # Write embeddings back to database
            updates = []
            for hook, embedding in zip(hooks, embeddings):
                if embedding is not None:
                    updates.append((hook.id, embedding))

            if updates:
                updated = await repo.bulk_update_embeddings(updates)
                total_embedded += updated

            await session.commit()

        total_processed += len(hooks)

        logger.info(
            "Backfill batch complete",
            extra={
                "batch_size":      len(hooks),
                "embedded":        len(updates),
                "total_processed": total_processed,
                "total_embedded":  total_embedded,
            },
        )

    duration = time.monotonic() - start_time

    print(f"\n{'='*60}")
    print(f"  Embedding Backfill Complete")
    print(f"{'='*60}")
    print(f"  Hooks processed:  {total_processed}")
    print(f"  Embeddings added: {total_embedded}")
    print(f"  Model:            {settings.EMBEDDING_MODEL}")
    print(f"  Duration:         {duration:.1f}s")
    print(f"{'='*60}\n")


def main():
    parser = argparse.ArgumentParser(
        description="Backfill embedding vectors for hooks missing them",
    )
    parser.add_argument(
        "--batch-size", type=int, default=64,
        help="Hooks per batch (default: 64)",
    )
    parser.add_argument(
        "--limit", type=int, default=10000,
        help="Maximum hooks to process (default: 10000)",
    )

    args = parser.parse_args()
    asyncio.run(backfill(args.batch_size, args.limit))


if __name__ == "__main__":
    main()
