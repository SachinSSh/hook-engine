# src/pipeline/tasks/classify_task.py
# ─────────────────────────────────────────────────────────────────────────────
# Celery task for the classification + embedding stage of the pipeline.
#
# This task runs AFTER extract_task completes and:
# 1. Fetches all hooks that are extracted but not yet classified
#    (hook_type IS NULL)
# 2. Sends hooks to GPT-4o-mini in batches of OPENAI_BATCH_SIZE
# 3. Writes classification results back to the hooks table
# 4. Generates sentence-transformer embeddings for each classified hook
# 5. Writes embeddings to the hooks.embedding column (pgvector)
# 6. Updates CrawlRun with tokens used + estimated cost
#
# Called by:
# - Celery beat every Monday at 06:00 UTC (after extract_task)
# - workflow.py chain (chained directly after extract_task)
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Optional

from src.pipeline.celery_app import celery_app
from src.utils.observability import (
    CLASSIFICATION_CONFIDENCE_DISTRIBUTION,
    HOOKS_CLASSIFIED_TOTAL,
    OPENAI_TOKENS_USED_TOTAL,
)

logger = logging.getLogger("hook_mining.pipeline")

# ── Cost constants (GPT-4o-mini pricing, update as needed) ───────────────────
_COST_PER_1K_PROMPT_TOKENS     = 0.000150   # $0.00015 / 1K prompt tokens
_COST_PER_1K_COMPLETION_TOKENS = 0.000600   # $0.00060 / 1K completion tokens

# ── Batch size for fetching unclassified hooks from DB ───────────────────────
_CLASSIFY_DB_BATCH = 200


@celery_app.task(
    bind=True,
    name="src.pipeline.tasks.classify_task.run_classify_batch",
    max_retries=3,
    default_retry_delay=180,
    soft_time_limit=7200,
    time_limit=10800,
    queue="classify",
    track_started=True,
)
def run_classify_batch(self) -> dict:
    """
    Classify all unclassified hooks in the database and generate embeddings.

    Processes hooks in DB batches of _CLASSIFY_DB_BATCH.
    Within each DB batch, sends to OpenAI in sub-batches of OPENAI_BATCH_SIZE.
    Continues until no unclassified hooks remain.

    Returns:
        Dict with classification stats:
        {
          total_classified, total_embedded, total_failed,
          total_tokens_used, estimated_cost_usd, duration_seconds
        }
    """
    logger.info(
        "Starting classify batch task",
        extra={"task_id": self.request.id},
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        return loop.run_until_complete(_execute_classify_batch())
    except Exception as exc:
        logger.exception(
            "Classify batch task failed",
            extra={"error": str(exc)},
        )
        raise self.retry(exc=exc)
    finally:
        loop.close()


async def _execute_classify_batch() -> dict:
    """
    Full async implementation of the classify + embed batch.
    """
    from src.classifier.hook_classifier import HookClassifier
    from src.extractor.embedding_generator import EmbeddingGenerator
    from src.library.repositories.hook_repo import HookRepository
    from src.utils.db import get_db_session
    from config.settings import get_settings

    settings    = get_settings()
    classifier  = HookClassifier()
    embedder    = EmbeddingGenerator()

    start_time          = time.monotonic()
    total_classified    = 0
    total_embedded      = 0
    total_failed        = 0
    total_tokens_prompt = 0
    total_tokens_compl  = 0

    # ── Process in DB batches until no unclassified hooks remain ──────────────
    while True:
        async with get_db_session() as session:
            hook_repo = HookRepository(session)

            # Fetch hooks with no hook_type yet
            unclassified = await _fetch_unclassified_hooks(
                hook_repo=hook_repo,
                limit=_CLASSIFY_DB_BATCH,
            )

        if not unclassified:
            logger.info(
                "No more unclassified hooks — classification complete",
                extra={"total_classified": total_classified},
            )
            break

        logger.info(
            "Processing classification batch",
            extra={
                "batch_size":    len(unclassified),
                "total_so_far":  total_classified,
            },
        )

        # ── Classify batch via GPT-4o-mini ────────────────────────────────────
        hook_texts = [h.hook_text for h in unclassified]

        classify_result = await classifier.classify_batch(hook_texts)

        # Track token usage + cost
        total_tokens_prompt += classify_result.total_tokens_used // 2   # Approx split
        total_tokens_compl  += classify_result.total_tokens_used // 2

        # ── Write classification results to DB ────────────────────────────────
        classification_updates: list[tuple[uuid.UUID, dict]] = []

        for i, (hook_text, result) in enumerate(classify_result.results):
            hook = unclassified[i]

            if result is None:
                total_failed += 1
                logger.warning(
                    "Classification returned None for hook",
                    extra={"hook_id": str(hook.id), "text_preview": hook_text[:60]},
                )
                continue

            classification_updates.append((hook.id, {
                "hook_type":         result.hook_type.value,
                "emotional_trigger": result.emotional_trigger.value,
                "value_promise":     result.value_promise.value,
                "confidence":        result.confidence,
                "reasoning":         result.reasoning,
            }))

            HOOKS_CLASSIFIED_TOTAL.labels(hook_type=result.hook_type.value).inc()
            CLASSIFICATION_CONFIDENCE_DISTRIBUTION.observe(result.confidence)

        # Bulk write classifications
        if classification_updates:
            async with get_db_session() as session:
                hook_repo = HookRepository(session)
                for hook_id, fields in classification_updates:
                    await hook_repo.update_classification(
                        hook_id=hook_id,
                        hook_type=fields["hook_type"],
                        emotional_trigger=fields["emotional_trigger"],
                        value_promise=fields["value_promise"],
                        confidence=fields["confidence"],
                        reasoning=fields["reasoning"],
                    )

            total_classified += len(classification_updates)

        # ── Generate embeddings for classified hooks ───────────────────────────
        texts_for_embedding = [
            (unclassified[i].id, hook_text)
            for i, (hook_text, result) in enumerate(classify_result.results)
            if result is not None
        ]

        if texts_for_embedding:
            hook_ids_ordered = [t[0] for t in texts_for_embedding]
            texts_ordered    = [t[1] for t in texts_for_embedding]

            embeddings = await embedder.generate_batch(texts_ordered)

            # Build update pairs for non-None embeddings
            embed_updates: list[tuple[uuid.UUID, list[float]]] = []
            for hook_id, embedding in zip(hook_ids_ordered, embeddings):
                if embedding is not None:
                    embed_updates.append((hook_id, embedding))

            if embed_updates:
                async with get_db_session() as session:
                    hook_repo = HookRepository(session)
                    updated   = await hook_repo.bulk_update_embeddings(embed_updates)
                    total_embedded += updated

                logger.debug(
                    "Embeddings written",
                    extra={"count": len(embed_updates)},
                )

        # Short pause between DB batches — prevents overwhelming OpenAI
        await asyncio.sleep(1.0)

    # ── Compute cost estimate ─────────────────────────────────────────────────
    estimated_cost = (
        (total_tokens_prompt / 1000) * _COST_PER_1K_PROMPT_TOKENS +
        (total_tokens_compl  / 1000) * _COST_PER_1K_COMPLETION_TOKENS
    )

    total_duration = time.monotonic() - start_time

    summary = {
        "total_classified":   total_classified,
        "total_embedded":     total_embedded,
        "total_failed":       total_failed,
        "total_tokens_used":  total_tokens_prompt + total_tokens_compl,
        "estimated_cost_usd": round(estimated_cost, 6),
        "duration_seconds":   round(total_duration, 2),
        "classification_rate": (
            round(
                (total_classified / (total_classified + total_failed)) * 100, 2
            )
            if (total_classified + total_failed) > 0 else 0.0
        ),
    }

    logger.info("Classify batch task complete", extra=summary)
    return summary


async def _fetch_unclassified_hooks(
    hook_repo,
    limit: int,
) -> list:
    """
    Fetch hooks that have been extracted but not yet classified.
    hook_type IS NULL means the classifier hasn't run yet.
    Ordered by virality_score DESC — classify the best content first.
    """
    from sqlalchemy import and_, select
    from src.library.models.hook import Hook

    stmt = (
        select(Hook)
        .where(
            and_(
                Hook.is_deleted == False,
                Hook.hook_type.is_(None),       # Not yet classified
                Hook.hook_text.isnot(None),     # Must have hook text
                Hook.hook_text != "",
            )
        )
        .order_by(Hook.virality_score.desc())
        .limit(limit)
    )

    result = await hook_repo._session.execute(stmt)
    return list(result.scalars().all())