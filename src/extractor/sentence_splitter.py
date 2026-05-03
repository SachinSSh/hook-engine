# src/extractor/sentence_splitter.py
# ─────────────────────────────────────────────────────────────────────────────
# Sentence boundary detection for the Hook Mining Engine.
#
# Uses spaCy's en_core_web_sm model for accurate sentence segmentation.
# spaCy's sentencizer handles edge cases that naive regex splitting fails on:
# - "I made $4.5M in revenue." (decimal point ≠ sentence boundary)
# - "Dr. Smith said..." (title abbreviation ≠ sentence boundary)
# - "U.S. market grew..." (abbreviation ≠ sentence boundary)
#
# Falls back to regex-based splitting if spaCy is not available.
# The fallback is less accurate but always available — never blocks the pipeline.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Optional

logger = logging.getLogger("hook_mining.extractor")

# ── Regex fallback splitter ───────────────────────────────────────────────────
# Used when spaCy is unavailable. Less accurate but dependency-free.
# Splits on: period/!/? followed by whitespace + capital letter
# But NOT on: common abbreviations, decimal numbers, ellipsis

_ABBREV_PATTERN = re.compile(
    r"\b(mr|mrs|ms|dr|prof|sr|jr|vs|etc|i\.e|e\.g|u\.s|u\.k|est|inc|ltd|corp)\.",
    re.I,
)
_DECIMAL_PATTERN    = re.compile(r"\d+\.\d+")
_ELLIPSIS_PATTERN   = re.compile(r"\.\.\.")
_SENTENCE_BOUNDARY  = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def _regex_sentence_split(text: str) -> list[str]:
    """
    Regex-based sentence splitter as fallback.
    Handles common abbreviations and decimal numbers.
    """
    # Temporarily mask abbreviations, decimals, and ellipsis
    # to prevent false sentence boundaries
    masked = text
    placeholders: list[tuple[str, str]] = []

    def mask(match: re.Match, prefix: str) -> str:
        placeholder = f"__MASK_{prefix}_{len(placeholders)}__"
        placeholders.append((placeholder, match.group(0)))
        return placeholder

    masked = _ABBREV_PATTERN.sub(lambda m: mask(m, "ABBREV"), masked)
    masked = _DECIMAL_PATTERN.sub(lambda m: mask(m, "DECIMAL"), masked)
    masked = _ELLIPSIS_PATTERN.sub(lambda m: mask(m, "ELLIPSIS"), masked)

    # Split on sentence boundaries
    sentences = _SENTENCE_BOUNDARY.split(masked)

    # Restore masked content
    result: list[str] = []
    for sentence in sentences:
        restored = sentence
        for placeholder, original in placeholders:
            restored = restored.replace(placeholder, original)
        cleaned = restored.strip()
        if cleaned:
            result.append(cleaned)

    return result


# ── spaCy-based splitter ──────────────────────────────────────────────────────

class SentenceSplitter:
    """
    Splits text into sentences using spaCy's sentence boundary detection.

    Lazy loads the spaCy model on first use (not at import time).
    Falls back to regex splitting if spaCy model is unavailable.

    The splitter is designed to be fast:
    - Uses the lightweight en_core_web_sm model (not en_core_web_trf)
    - Disables NER and parser components (we only need the sentencizer)
    - Caches the model instance — loaded once, reused forever

    Setup:
        python -m spacy download en_core_web_sm
    """

    _nlp = None           # Class-level model cache
    _use_spacy: bool = True  # Will be set False if spaCy fails to load

    def __init__(self):
        self._ensure_model_loaded()

    @classmethod
    def _ensure_model_loaded(cls) -> None:
        """
        Lazy-load the spaCy model on first instantiation.
        Uses only the sentencizer pipeline component — fastest option.
        """
        if cls._nlp is not None or not cls._use_spacy:
            return

        try:
            import spacy
            # Load with only sentencizer — disables NER, parser, etc.
            # en_core_web_sm with disabled components is very fast
            cls._nlp = spacy.load(
                "en_core_web_sm",
                disable=["ner", "attribute_ruler", "lemmatizer"],
            )

            # Ensure sentencizer is in the pipeline
            if "senter" not in cls._nlp.pipe_names and "sentencizer" not in cls._nlp.pipe_names:
                cls._nlp.add_pipe("sentencizer")

            logger.info(
                "spaCy model loaded for sentence splitting",
                extra={
                    "model":    "en_core_web_sm",
                    "pipeline": cls._nlp.pipe_names,
                },
            )

        except (ImportError, OSError) as exc:
            logger.warning(
                "spaCy model not available — falling back to regex splitter",
                extra={"error": str(exc)},
            )
            cls._use_spacy = False
            cls._nlp       = None

    def split(self, text: str) -> list[str]:
        """
        Split text into a list of sentences.

        Args:
            text: Clean text to split. Should be plain text (no HTML/Markdown).

        Returns:
            List of sentence strings. Empty list if input is empty.
            Sentences are stripped of leading/trailing whitespace.
            Minimum sentence length: 3 characters (filters out artifacts).
        """
        if not text or not text.strip():
            return []

        # Truncate to prevent processing very long posts
        # (we only need the first ~500 chars for hook extraction)
        working_text = text[:1000]

        sentences: list[str] = []

        if self._use_spacy and self._nlp is not None:
            sentences = self._spacy_split(working_text)
        else:
            sentences = _regex_sentence_split(working_text)

        # Filter and clean
        return [
            s.strip()
            for s in sentences
            if s.strip() and len(s.strip()) >= 3
        ]

    def _spacy_split(self, text: str) -> list[str]:
        """Run spaCy sentence boundary detection."""
        try:
            doc = self._nlp(text)
            return [sent.text.strip() for sent in doc.sents]
        except Exception as exc:
            logger.warning(
                "spaCy sentence split failed — using regex fallback",
                extra={"error": str(exc)},
            )
            return _regex_sentence_split(text)

    def split_batch(self, texts: list[str]) -> list[list[str]]:
        """
        Split multiple texts efficiently using spaCy's pipe() for batching.

        More efficient than calling split() in a loop because spaCy
        processes multiple documents in a single pass.
        """
        if not texts:
            return []

        if not self._use_spacy or self._nlp is None:
            return [_regex_sentence_split(t) for t in texts]

        try:
            # spaCy's pipe() is significantly faster than individual calls
            results: list[list[str]] = []
            for doc in self._nlp.pipe(
                texts,
                batch_size=50,
                disable=["ner"],
            ):
                sentences = [
                    sent.text.strip()
                    for sent in doc.sents
                    if sent.text.strip() and len(sent.text.strip()) >= 3
                ]
                results.append(sentences)
            return results

        except Exception as exc:
            logger.warning(
                "spaCy batch split failed — using regex fallback",
                extra={"error": str(exc)},
            )
            return [_regex_sentence_split(t) for t in texts]