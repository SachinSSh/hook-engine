# src/extractor/embedding_generator.py
# ─────────────────────────────────────────────────────────────────────────────
# Embedding generation for hook texts using sentence-transformers.
#
# Generates 384-dimensional dense vector embeddings for each hook.
# These embeddings are stored in PostgreSQL via pgvector and used for:
# 1. Semantic similarity search (find hooks similar to an example)
# 2. Clustering (discover groups of semantically similar hooks)
# 3. Deduplication (find near-duplicate hooks across platforms)
#
# Model: all-MiniLM-L6-v2
# - 384 dimensions (compact — good pgvector performance)
# - 80MB model size (fast to load)
# - Cosine similarity score range: -1 to 1 (1 = identical)
# - Optimized for semantic similarity tasks
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import numpy as np

from config.settings import get_settings
from src.utils.observability import CLASSIFICATION_CACHE_HITS_TOTAL
from src.utils.redis_client import RedisKeys, cache_get, cache_set
from src.utils.text_utils import compute_text_hash

logger = logging.getLogger("hook_mining.extractor")

# TTL for embedding cache: 30 days
# Same hook text = same embedding, so this is safe to cache long-term
_EMBEDDING_CACHE_TTL = 30 * 24 * 3600

# Thread pool for CPU-bound embedding computation
# sentence-transformers is synchronous — run in executor
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="embedder")


class EmbeddingGenerator:
    """
    Generates vector embeddings for hook texts using sentence-transformers.

    Features:
    - Lazy model loading (loaded on first use, not at import time)
    - Redis caching of embeddings (same text → same vector, no recomputation)
    - Async interface wrapping synchronous sentence-transformers
    - Batch processing for efficiency (single model.encode() call for N texts)
    - Automatic normalization to unit vectors (required for cosine similarity)

    Usage:
        generator = EmbeddingGenerator()
        embedding = await generator.generate("Your hook text here")
        # Returns: list[float] with 384 dimensions
    """

    _model      = None          # Class-level model cache
    _model_name: str = ""

    def __init__(self):
        self.settings    = get_settings()
        self._model_name = self.settings.EMBEDDING_MODEL
        self._dimension  = self.settings.EMBEDDING_DIMENSION
        self._batch_size = self.settings.EMBEDDING_BATCH_SIZE

    @classmethod
    def _ensure_model_loaded(cls, model_name: str) -> None:
        """
        Lazy-load the sentence-transformers model.
        Only loads if not already loaded or if model name changed.
        This runs in the thread pool executor — safe to block.
        """
        if cls._model is not None and cls._model_name == model_name:
            return

        try:
            from sentence_transformers import SentenceTransformer
            cls._model      = SentenceTransformer(model_name)
            cls._model_name = model_name

            logger.info(
                "Sentence transformer model loaded",
                extra={
                    "model":     model_name,
                    "dimension": cls._model.get_sentence_embedding_dimension(),
                },
            )
        except Exception as exc:
            logger.error(
                "Failed to load sentence transformer model",
                extra={"model": model_name, "error": str(exc)},
            )
            raise

    async def generate(self, text: str) -> Optional[list[float]]:
        """
        Generate a 384-dimensional embedding for a single hook text.

        Checks Redis cache first. If cached, returns immediately without
        running the model. This is the main cost-saving mechanism — the
        same hook text may appear in multiple weeks' crawls.

        Args:
            text: Hook text to embed. Should be clean, normalized text.

        Returns:
            List of 384 floats (unit vector) or None on failure.
        """
        if not text or not text.strip():
            return None

        # Check cache first
        text_hash  = compute_text_hash(text)
        cache_key  = RedisKeys.embedding_cache(text_hash)
        cached_val = await cache_get(cache_key)

        if cached_val:
            CLASSIFICATION_CACHE_HITS_TOTAL.inc()
            try:
                return json.loads(cached_val)
            except (json.JSONDecodeError, ValueError):
                pass  # Cache corrupted — regenerate

        # Generate embedding in thread pool (synchronous operation)
        loop = asyncio.get_event_loop()
        try:
            embedding = await loop.run_in_executor(
                _EXECUTOR,
                self._generate_sync,
                [text],
            )
            vector = embedding[0] if embedding else None

            if vector:
                # Cache for 30 days
                await cache_set(
                    key=cache_key,
                    value=json.dumps(vector),
                    ttl_seconds=_EMBEDDING_CACHE_TTL,
                )

            return vector

        except Exception as exc:
            logger.error(
                "Embedding generation failed",
                extra={"text_preview": text[:50], "error": str(exc)},
            )
            return None

    async def generate_batch(
        self,
        texts: list[str],
    ) -> list[Optional[list[float]]]:
        """
        Generate embeddings for multiple hook texts efficiently.

        Strategy:
        1. Check cache for each text
        2. Batch-generate embeddings for all cache misses in one model call
        3. Cache all newly generated embeddings
        4. Return results in original order

        This is significantly faster than calling generate() in a loop
        because sentence_transformers.encode() is highly optimized for batches.

        Args:
            texts: List of hook texts to embed.

        Returns:
            List of embeddings (same order as input).
            None at position i if text[i] embedding failed.
        """
        if not texts:
            return []

        results: list[Optional[list[float]]] = [None] * len(texts)
        miss_indices: list[int]              = []
        miss_texts:   list[str]              = []

        # ── Cache lookup pass ─────────────────────────────────────────────────
        for i, text in enumerate(texts):
            if not text or not text.strip():
                continue

            text_hash  = compute_text_hash(text)
            cache_key  = RedisKeys.embedding_cache(text_hash)
            cached_val = await cache_get(cache_key)

            if cached_val:
                try:
                    results[i] = json.loads(cached_val)
                    CLASSIFICATION_CACHE_HITS_TOTAL.inc()
                except (json.JSONDecodeError, ValueError):
                    miss_indices.append(i)
                    miss_texts.append(text)
            else:
                miss_indices.append(i)
                miss_texts.append(text)

        if not miss_texts:
            logger.debug(
                "All embeddings served from cache",
                extra={"count": len(texts)},
            )
            return results

        # ── Batch generate for cache misses ───────────────────────────────────
        logger.debug(
            "Generating embeddings for cache misses",
            extra={"miss_count": len(miss_texts), "total": len(texts)},
        )

        loop = asyncio.get_event_loop()
        try:
            new_embeddings = await loop.run_in_executor(
                _EXECUTOR,
                self._generate_sync,
                miss_texts,
            )

            # Store results and cache
            for idx, (original_idx, text, embedding) in enumerate(
                zip(miss_indices, miss_texts, new_embeddings)
            ):
                if embedding:
                    results[original_idx] = embedding
                    # Cache asynchronously — don't await (fire and forget for speed)
                    text_hash = compute_text_hash(text)
                    cache_key = RedisKeys.embedding_cache(text_hash)
                    asyncio.create_task(
                        cache_set(
                            key=cache_key,
                            value=json.dumps(embedding),
                            ttl_seconds=_EMBEDDING_CACHE_TTL,
                        )
                    )

        except Exception as exc:
            logger.error(
                "Batch embedding generation failed",
                extra={"miss_count": len(miss_texts), "error": str(exc)},
            )

        return results

    def _generate_sync(self, texts: list[str]) -> list[Optional[list[float]]]:
        """
        Synchronous embedding generation — run in thread pool executor.

        Processes texts in sub-batches defined by EMBEDDING_BATCH_SIZE.
        Returns normalized (unit vector) embeddings as Python float lists.

        Normalization is required for cosine similarity to work correctly
        with pgvector's <=> operator.
        """
        self._ensure_model_loaded(self._model_name)
        model = self.__class__._model

        if model is None:
            return [None] * len(texts)

        all_embeddings: list[Optional[list[float]]] = []

        # Process in sub-batches
        for i in range(0, len(texts), self._batch_size):
            batch = texts[i : i + self._batch_size]
            try:
                # encode() returns numpy array of shape (batch_size, embedding_dim)
                vectors = model.encode(
                    batch,
                    normalize_embeddings=True,  # L2 normalization for cosine similarity
                    show_progress_bar=False,
                    convert_to_numpy=True,
                    batch_size=self._batch_size,
                )

                for vector in vectors:
                    if vector is not None:
                        # Convert numpy float32 to Python float (JSON-serializable)
                        all_embeddings.append(
                            [float(v) for v in vector.tolist()]
                        )
                    else:
                        all_embeddings.append(None)

            except Exception as exc:
                logger.error(
                    "Embedding sub-batch failed",
                    extra={
                        "batch_start": i,
                        "batch_size":  len(batch),
                        "error":       str(exc),
                    },
                )
                all_embeddings.extend([None] * len(batch))

        return all_embeddings

    def cosine_similarity(
        self,
        vec_a: list[float],
        vec_b: list[float],
    ) -> float:
        """
        Compute cosine similarity between two embedding vectors.
        Since all embeddings are L2-normalized, this is just the dot product.

        Returns float in range [-1.0, 1.0]:
        - 1.0 = identical meaning
        - 0.0 = unrelated
        - -1.0 = opposite meaning (rare in practice)
        """
        a = np.array(vec_a, dtype=np.float32)
        b = np.array(vec_b, dtype=np.float32)
        return float(np.dot(a, b))