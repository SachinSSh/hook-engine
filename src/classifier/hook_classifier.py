# src/classifier/hook_classifier.py
# ─────────────────────────────────────────────────────────────────────────────
# Multi-provider LLM hook pattern classifier.
#
# Takes a hook text (extracted from a viral post) and classifies it into
# one of 12 hook pattern types defined in pattern_taxonomy.py.
#
# Supports multiple LLM providers via OpenAI-compatible API:
#   - OpenAI (GPT-4o-mini) — paid, highest quality
#   - Groq (Llama 3.1 70B) — free tier, fast inference
#   - Google Gemini (Gemini 2.0 Flash) — free tier via AI Studio
#
# All three providers expose OpenAI-compatible REST endpoints,
# so we use a single AsyncOpenAI client with configurable base_url.
#
# Batches 20 hooks per API call to minimize latency and cost.
# All results are cached in Redis — same hook text is never classified twice.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

import openai
from openai import AsyncOpenAI

from config.settings import LLMProvider, get_settings
from src.classifier.pattern_taxonomy import (
    EmotionalTrigger,
    HookPattern,
    ValuePromise,
)
from src.utils.observability import (
    CLASSIFICATION_CACHE_HITS_TOTAL,
    CLASSIFICATION_ERRORS_TOTAL,
    CLASSIFICATION_LATENCY_SECONDS,
    HOOKS_CLASSIFIED_TOTAL,
    OPENAI_TOKENS_USED_TOTAL,
)
from src.utils.redis_client import RedisKeys, cache_get, cache_set
from src.utils.text_utils import compute_text_hash, truncate_to_token_limit

logger = logging.getLogger("hook_mining.classifier")

# ── Classification cache TTL: 90 days ────────────────────────────────────────
# A hook's pattern doesn't change — "Stop doing X" is always Contrarian.
# Safe to cache for the lifetime of the project.
_CACHE_TTL_SECONDS = 90 * 24 * 3600


# ── Classification result dataclass ──────────────────────────────────────────

@dataclass
class ClassificationResult:
    """
    Result of classifying a single hook text.

    All fields are validated against the taxonomy enums before returning.
    confidence is the model's self-reported confidence (0.0–1.0).
    """
    hook_text:         str
    hook_type:         HookPattern
    emotional_trigger: EmotionalTrigger
    value_promise:     ValuePromise
    confidence:        float
    reasoning:         str              = ""
    from_cache:        bool             = False
    classification_ms: int              = 0     # API call latency

    @property
    def is_high_confidence(self) -> bool:
        return self.confidence >= 0.80

    def to_dict(self) -> dict:
        return {
            "hook_type":         self.hook_type.value,
            "emotional_trigger": self.emotional_trigger.value,
            "value_promise":     self.value_promise.value,
            "confidence":        self.confidence,
            "reasoning":         self.reasoning,
        }


@dataclass
class BatchClassificationResult:
    """
    Result of classifying a batch of hook texts.
    Includes per-item results and batch-level statistics.
    """
    results:           list[tuple[str, Optional[ClassificationResult]]]
    total:             int
    successful:        int
    failed:            int
    from_cache:        int
    api_calls_made:    int
    total_tokens_used: int
    duration_ms:       int


# ── Hook Classifier ───────────────────────────────────────────────────────────

class HookClassifier:
    """
    Classifies hook texts into pattern types using LLM providers.

    Supports three providers (all via OpenAI-compatible API):
    - OpenAI (GPT-4o-mini)   — paid, highest quality
    - Groq (Llama 3.1 70B)   — free tier, blazing fast
    - Google Gemini (2.0 Flash) — free tier via AI Studio

    Architecture:
    - Single instance, reused across all classification calls
    - Async OpenAI-compatible client (non-blocking)
    - Redis-backed result cache (same hook = same classification)
    - Batched API calls (configurable batch size)
    - Exponential retry on API failures
    - Strict JSON output parsing with fallback to safe defaults
    """

    def __init__(self):
        self.settings    = get_settings()
        self._provider   = self.settings.LLM_PROVIDER
        self._model      = self.settings.active_llm_model
        self._batch_size = self.settings.LLM_BATCH_SIZE
        self._max_retries = self.settings.LLM_MAX_RETRIES
        self._timeout    = self.settings.LLM_TIMEOUT

        # Build AsyncOpenAI client with provider-specific configuration
        # Groq and Gemini both expose OpenAI-compatible REST endpoints,
        # so we just set the base_url + api_key and use the same client.
        client_kwargs = {
            "api_key": self.settings.active_llm_api_key,
        }
        base_url = self.settings.active_llm_base_url
        if base_url:
            client_kwargs["base_url"] = base_url

        self._client = AsyncOpenAI(**client_kwargs)

        # Load system prompt from file
        self._system_prompt = self._load_system_prompt()

        logger.info(
            "HookClassifier initialized",
            extra={
                "provider": self._provider.value,
                "model":    self._model,
                "base_url": base_url or "default",
            },
        )
    def _load_system_prompt(self) -> str:
        """Load the classification system prompt from the prompts directory."""
        import os
        prompt_path = os.path.join(
            os.path.dirname(__file__),
            "prompts",
            "classify_hook.txt",
        )
        try:
            with open(prompt_path, encoding="utf-8") as f:
                return f.read().strip()
        except FileNotFoundError:
            logger.error(
                "classify_hook.txt prompt file not found",
                extra={"path": prompt_path},
            )
            # Return minimal fallback prompt
            return (
                "Classify the hook text into one of these types: "
                + ", ".join(p.value for p in HookPattern)
                + ". Return JSON with: hook_type, emotional_trigger, "
                  "value_promise, confidence (0-1), reasoning."
            )

    async def classify(
        self,
        hook_text: str,
    ) -> Optional[ClassificationResult]:
        """
        Classify a single hook text.
        Checks cache first. Falls back to single-item batch API call.
        """
        results = await self.classify_batch([hook_text])
        if results.results and results.results[0][1]:
            return results.results[0][1]
        return None

    async def classify_batch(
        self,
        hook_texts: list[str],
    ) -> BatchClassificationResult:
        """
        Classify a batch of hook texts efficiently.

        Process:
        1. Check Redis cache for each hook (by text hash)
        2. Group cache misses into sub-batches of OPENAI_BATCH_SIZE
        3. Call OpenAI API for each sub-batch
        4. Parse and validate responses
        5. Cache successful classifications
        6. Return results in original order

        Args:
            hook_texts: List of hook text strings to classify.

        Returns:
            BatchClassificationResult with per-item results and stats.
        """
        start_ms     = int(time.monotonic() * 1000)
        total        = len(hook_texts)
        results_map: dict[str, Optional[ClassificationResult]] = {}
        cache_hits   = 0
        api_calls    = 0
        tokens_used  = 0

        # ── Step 1: Cache lookup ──────────────────────────────────────────────
        miss_texts: list[str] = []
        for text in hook_texts:
            if not text:
                results_map[text] = None
                continue

            cached = await self._get_from_cache(text)
            if cached:
                results_map[text] = cached
                cache_hits += 1
                CLASSIFICATION_CACHE_HITS_TOTAL.inc()
            else:
                miss_texts.append(text)

        logger.info(
            "Classification cache lookup complete",
            extra={
                "total":       total,
                "cache_hits":  cache_hits,
                "api_misses":  len(miss_texts),
            },
        )

        # ── Step 2: Batch API calls for cache misses ──────────────────────────
        for i in range(0, len(miss_texts), self._batch_size):
            batch = miss_texts[i : i + self._batch_size]
            batch_results, tokens, calls = await self._classify_api_batch(batch)

            tokens_used += tokens
            api_calls   += calls

            for text, result in zip(batch, batch_results):
                results_map[text] = result
                if result:
                    await self._save_to_cache(text, result)
                    HOOKS_CLASSIFIED_TOTAL.labels(
                        hook_type=result.hook_type.value
                    ).inc()

        # ── Step 3: Build final ordered results ───────────────────────────────
        final_results: list[tuple[str, Optional[ClassificationResult]]] = [
            (text, results_map.get(text))
            for text in hook_texts
        ]

        successful = sum(1 for _, r in final_results if r is not None)
        failed     = total - successful - cache_hits

        duration_ms = int(time.monotonic() * 1000) - start_ms

        logger.info(
            "Batch classification complete",
            extra={
                "total":        total,
                "successful":   successful,
                "cache_hits":   cache_hits,
                "failed":       failed,
                "api_calls":    api_calls,
                "tokens_used":  tokens_used,
                "duration_ms":  duration_ms,
            },
        )

        return BatchClassificationResult(
            results=final_results,
            total=total,
            successful=successful,
            failed=failed,
            from_cache=cache_hits,
            api_calls_made=api_calls,
            total_tokens_used=tokens_used,
            duration_ms=duration_ms,
        )

    async def _classify_api_batch(
        self,
        hooks: list[str],
    ) -> tuple[list[Optional[ClassificationResult]], int, int]:
        """
        Call the LLM provider API to classify a batch of hooks.
        Supports OpenAI, Groq, and Gemini (all OpenAI-compatible).
        Returns (results, tokens_used, api_calls_made).
        """
        if not hooks:
            return [], 0, 0

        # Build the user message with numbered hook list
        user_message = self._build_batch_user_message(hooks)

        start_ms = int(time.monotonic() * 1000)

        for attempt in range(self._max_retries + 1):
            try:
                # Build API call kwargs — response_format varies by provider
                api_kwargs = {
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": self._system_prompt},
                        {"role": "user",   "content": user_message},
                    ],
                    "temperature": self.settings.LLM_TEMPERATURE,
                    "max_tokens": self.settings.LLM_MAX_TOKENS,
                    "timeout": self._timeout,
                }

                # response_format={"type": "json_object"} works on OpenAI + Groq
                # Gemini supports it too via the OpenAI-compatible endpoint
                if self._provider in (LLMProvider.OPENAI, LLMProvider.GROQ, LLMProvider.GEMINI):
                    api_kwargs["response_format"] = {"type": "json_object"}

                response = await self._client.chat.completions.create(**api_kwargs)

                duration_ms = int(time.monotonic() * 1000) - start_ms
                CLASSIFICATION_LATENCY_SECONDS.observe(duration_ms / 1000)

                # Track token usage
                usage      = response.usage
                prompt_tok = usage.prompt_tokens if usage else 0
                compl_tok  = usage.completion_tokens if usage else 0

                OPENAI_TOKENS_USED_TOTAL.labels(token_type="prompt").inc(prompt_tok)
                OPENAI_TOKENS_USED_TOTAL.labels(token_type="completion").inc(compl_tok)

                total_tokens = (usage.total_tokens if usage else 0)

                # Parse the response
                content = response.choices[0].message.content
                results = self._parse_batch_response(content, hooks)

                return results, total_tokens, 1

            except openai.RateLimitError as exc:
                wait_time = 2 ** (attempt + 1)
                logger.warning(
                    "LLM rate limited — backing off",
                    extra={"provider": self._provider.value, "attempt": attempt, "wait_s": wait_time},
                )
                CLASSIFICATION_ERRORS_TOTAL.labels(error_type="rate_limit").inc()
                await asyncio.sleep(wait_time)

            except openai.APIConnectionError as exc:
                logger.error(
                    "LLM API connection error",
                    extra={"provider": self._provider.value, "attempt": attempt, "error": str(exc)},
                )
                CLASSIFICATION_ERRORS_TOTAL.labels(error_type="connection_error").inc()
                if attempt < self._max_retries:
                    await asyncio.sleep(2 ** attempt)

            except openai.BadRequestError as exc:
                # Don't retry bad requests — they won't succeed
                logger.error(
                    "LLM bad request — skipping batch",
                    extra={"provider": self._provider.value, "error": str(exc)},
                )
                CLASSIFICATION_ERRORS_TOTAL.labels(error_type="bad_request").inc()
                break

            except Exception as exc:
                logger.error(
                    "Unexpected LLM API error",
                    extra={"provider": self._provider.value, "attempt": attempt, "error": str(exc)},
                )
                CLASSIFICATION_ERRORS_TOTAL.labels(error_type="unknown").inc()
                if attempt < self._max_retries:
                    await asyncio.sleep(2 ** attempt)

        # All retries exhausted — return None for each hook in batch
        return [None] * len(hooks), 0, 1

    def _build_batch_user_message(self, hooks: list[str]) -> str:
        """
        Build the user message for a batch of hooks.
        Format: numbered list that the model processes and returns as JSON array.
        """
        truncated_hooks = [
            truncate_to_token_limit(h, max_tokens=100)
            for h in hooks
        ]

        hooks_text = "\n".join(
            f"{i + 1}. {hook}"
            for i, hook in enumerate(truncated_hooks)
        )

        return (
            f"Classify each of the following {len(hooks)} hook texts.\n\n"
            f"Return a JSON object with key 'classifications' containing "
            f"an array of {len(hooks)} objects, one per hook, in the same order.\n\n"
            f"HOOKS:\n{hooks_text}"
        )

    def _parse_batch_response(
        self,
        content: str,
        hooks: list[str],
    ) -> list[Optional[ClassificationResult]]:
        """
        Parse the JSON response from GPT-4o-mini.
        Validates each field against the taxonomy enums.
        Returns None for individual hooks where parsing fails.
        """
        results: list[Optional[ClassificationResult]] = [None] * len(hooks)

        try:
            data            = json.loads(content)
            classifications = data.get("classifications", [])

            if not isinstance(classifications, list):
                logger.error(
                    "LLM response: 'classifications' is not a list",
                    extra={"provider": self._provider.value, "content_preview": content[:200]},
                )
                return results

            for i, item in enumerate(classifications):
                if i >= len(hooks):
                    break

                result = self._parse_single_classification(
                    data=item,
                    hook_text=hooks[i],
                )
                results[i] = result

        except json.JSONDecodeError as exc:
            logger.error(
                "Failed to parse LLM JSON response",
                extra={
                    "provider":        self._provider.value,
                    "error":           str(exc),
                    "content_preview": content[:200] if content else "empty",
                },
            )
            CLASSIFICATION_ERRORS_TOTAL.labels(error_type="json_parse_error").inc()

        return results

    def _parse_single_classification(
        self,
        data: dict,
        hook_text: str,
    ) -> Optional[ClassificationResult]:
        """
        Parse and validate a single classification dict.
        Returns None if required fields are missing or invalid.
        """
        try:
            # Validate hook_type
            hook_type_str = data.get("hook_type", "").lower().strip()
            try:
                hook_type = HookPattern(hook_type_str)
            except ValueError:
                # Try fuzzy match against known values
                hook_type = self._fuzzy_match_pattern(hook_type_str)
                if hook_type is None:
                    logger.warning(
                        "Unknown hook_type in classification response",
                        extra={"hook_type": hook_type_str},
                    )
                    return None

            # Validate emotional_trigger
            trigger_str = data.get("emotional_trigger", "").lower().strip()
            try:
                emotional_trigger = EmotionalTrigger(trigger_str)
            except ValueError:
                emotional_trigger = EmotionalTrigger.UNKNOWN

            # Validate value_promise
            promise_str = data.get("value_promise", "").lower().strip()
            try:
                value_promise = ValuePromise(promise_str)
            except ValueError:
                value_promise = ValuePromise.UNKNOWN

            # Parse confidence
            confidence = float(data.get("confidence", 0.7))
            confidence = max(0.0, min(1.0, confidence))

            reasoning = str(data.get("reasoning", ""))[:500]  # Cap at 500 chars

            return ClassificationResult(
                hook_text=hook_text,
                hook_type=hook_type,
                emotional_trigger=emotional_trigger,
                value_promise=value_promise,
                confidence=confidence,
                reasoning=reasoning,
            )

        except Exception as exc:
            logger.warning(
                "Failed to parse single classification",
                extra={"error": str(exc), "data": str(data)[:200]},
            )
            return None

    @staticmethod
    def _fuzzy_match_pattern(value: str) -> Optional[HookPattern]:
        """
        Attempt to match a non-exact string to a HookPattern enum value.
        Handles minor variations like spaces vs underscores, plurals, etc.
        """
        normalized = value.replace(" ", "_").replace("-", "_").lower()

        # Direct match after normalization
        for pattern in HookPattern:
            if pattern.value == normalized:
                return pattern

        # Partial match (e.g., "curiosity" → "curiosity_gap")
        for pattern in HookPattern:
            if normalized in pattern.value or pattern.value in normalized:
                return pattern

        return None

    # ── Cache helpers ─────────────────────────────────────────────────────────

    async def _get_from_cache(
        self,
        hook_text: str,
    ) -> Optional[ClassificationResult]:
        """Retrieve a cached classification result."""
        text_hash = compute_text_hash(hook_text)
        cache_key = RedisKeys.classifier_cache(text_hash)
        cached    = await cache_get(cache_key)

        if not cached:
            return None

        try:
            data = json.loads(cached)
            return ClassificationResult(
                hook_text=hook_text,
                hook_type=HookPattern(data["hook_type"]),
                emotional_trigger=EmotionalTrigger(data.get("emotional_trigger", "unknown")),
                value_promise=ValuePromise(data.get("value_promise", "unknown")),
                confidence=float(data.get("confidence", 0.7)),
                reasoning=data.get("reasoning", ""),
                from_cache=True,
            )
        except (json.JSONDecodeError, KeyError, ValueError):
            return None

    async def _save_to_cache(
        self,
        hook_text: str,
        result: ClassificationResult,
    ) -> None:
        """Save a classification result to Redis cache."""
        text_hash = compute_text_hash(hook_text)
        cache_key = RedisKeys.classifier_cache(text_hash)
        await cache_set(
            key=cache_key,
            value=json.dumps(result.to_dict()),
            ttl_seconds=_CACHE_TTL_SECONDS,
        )