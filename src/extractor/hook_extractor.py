# src/extractor/hook_extractor.py
# ─────────────────────────────────────────────────────────────────────────────
# Core hook extraction logic for the Hook Mining Engine.
#
# A "hook" is the opening line(s) of a post that capture attention.
# This module takes a cleaned post body and returns the best hook candidate.
#
# Extraction strategy:
# 1. Split post body into sentences (via sentence_splitter.py)
# 2. Identify the "hook zone" — first 1 to HOOK_MAX_SENTENCES sentences
# 3. Apply heuristic filters to validate each sentence as a hook candidate
# 4. Score candidates by hook signal strength (question, contrast, number, etc.)
# 5. Return the highest-scoring valid hook text
#
# For posts where the title IS the hook (Twitter tweets, HN titles),
# we use the title directly if the body extraction yields nothing better.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from config.settings import get_settings
from src.extractor.sentence_splitter import SentenceSplitter
from src.extractor.text_cleaner import clean_for_extraction
from src.utils.text_utils import (
    compute_text_hash,
    is_valid_hook_text,
    normalize_whitespace,
)

logger = logging.getLogger("hook_mining.extractor")

# ── Hook signal patterns ──────────────────────────────────────────────────────
# Pre-compiled regex patterns that indicate strong hook signals.
# Each pattern adds to the hook candidate's signal score.

_HOOK_SIGNALS: list[tuple[str, re.Pattern, float]] = [
    # (signal_name, pattern, score_bonus)

    # Curiosity gap signals
    ("curiosity_question",    re.compile(r"\?\s*$"),                                   0.20),
    ("what_if_opener",        re.compile(r"^(what if|what happens|imagine)", re.I),    0.18),
    ("nobody_tells_you",      re.compile(r"nobody (tells|talks|says)", re.I),          0.22),
    ("secret_reveal",         re.compile(r"(secret|hidden|what they don't)", re.I),    0.18),

    # Numeric / list signals
    ("number_opener",         re.compile(r"^\d+\s+(things|ways|reasons|tips|steps)", re.I), 0.20),
    ("number_in_text",        re.compile(r"\b\d+\b"),                                  0.08),

    # Transformation / story signals
    ("story_opener",          re.compile(r"^(in \d{4}|last (year|month|week)|i was)", re.I), 0.18),
    ("money_figure",          re.compile(r"\$[\d,]+[km]?\b", re.I),                   0.15),
    ("zero_to",               re.compile(r"\$0\s+to\s+\$", re.I),                     0.20),
    ("from_to_pattern",       re.compile(r"\bfrom\b.+\bto\b", re.I),                  0.12),

    # Pain / contrarian signals
    ("stop_imperative",       re.compile(r"^(stop|quit|never|don't|avoid)", re.I),     0.18),
    ("mistake_signal",        re.compile(r"\b(mistake|wrong|failing|killing)\b", re.I), 0.15),
    ("most_people",           re.compile(r"\bmost (people|founders|marketers)\b", re.I), 0.18),

    # Authority signals
    ("after_years",           re.compile(r"after \d+ years?", re.I),                  0.15),
    ("built_sold",            re.compile(r"(built|sold|grew|scaled).+\$", re.I),       0.20),
    ("i_learned",             re.compile(r"here'?s? (what|how|why) i (learned|discovered|found)", re.I), 0.18),

    # Bold claim signals
    ("bold_assertion",        re.compile(r"\b(always|never|every|no one|everyone)\b", re.I), 0.10),
    ("is_dead",               re.compile(r"\b(is dead|is dying|is broken|is over)\b", re.I), 0.18),
    ("unpopular_opinion",     re.compile(r"(unpopular opinion|hot take|controversial)", re.I), 0.22),

    # How-to promise signals
    ("how_to_opener",         re.compile(r"^how (to|i|we|you)", re.I),                0.15),
    ("here_is_how",           re.compile(r"here'?s? (exactly |how|the)", re.I),       0.15),
    ("step_by_step",          re.compile(r"step[- ]by[- ]step", re.I),                0.12),

    # Identity trigger signals
    ("if_you_are",            re.compile(r"^if you'?re?\b", re.I),                    0.15),
    ("for_anyone",            re.compile(r"^for (anyone|every|all)", re.I),            0.12),

    # FOMO / urgency signals
    ("time_sensitive",        re.compile(r"\b(right now|this week|in \d{4}|today)\b", re.I), 0.12),
    ("trend_signal",          re.compile(r"\b(trending|rising|emerging|new way)\b", re.I), 0.10),
]

# Penalties: signals that REDUCE hook score (these indicate weak hooks)
_HOOK_PENALTIES: list[tuple[str, re.Pattern, float]] = [
    ("starts_with_i_am",      re.compile(r"^i (am|was|have been)\b", re.I),            -0.10),
    ("generic_opener",        re.compile(r"^(today|so|well|ok|alright|anyway)\b", re.I), -0.12),
    ("link_dump",             re.compile(r"^https?://"),                                -0.30),
    ("pure_question_no_body", re.compile(r"^(what|why|how|when|where|who)\??\s*$", re.I), -0.15),
    ("filler_phrase",         re.compile(r"^(just|basically|essentially|honestly)\b", re.I), -0.08),
]


# ── Hook candidate dataclass ──────────────────────────────────────────────────

@dataclass
class HookCandidate:
    """
    A single hook text candidate with its extraction metadata.

    Multiple candidates may be extracted from one post.
    The highest-scoring candidate becomes the final hook.
    """
    text:              str
    source:            str          # "body_sentence_1", "title", "body_combined", etc.
    sentence_index:    int          = 0
    sentence_count:    int          = 1   # How many sentences were combined
    signal_score:      float        = 0.0
    triggered_signals: list[str]    = field(default_factory=list)
    char_count:        int          = 0
    word_count:        int          = 0

    def __post_init__(self):
        self.char_count = len(self.text)
        self.word_count = len(self.text.split())


@dataclass
class HookExtractionResult:
    """
    The final output of the hook extractor for one post.
    Contains the winning hook candidate plus extraction metadata.
    """
    hook_text:         str
    hook_hash:         str          # SHA-256 of hook_text for dedup/cache
    source:            str          # Where the hook came from
    signal_score:      float        # Hook signal strength 0.0 – 1.0+
    triggered_signals: list[str]    # Which patterns fired
    char_count:        int
    word_count:        int
    extraction_method: str          # "sentence_extraction" | "title_fallback" | "combined"
    candidates_count:  int          # How many candidates were evaluated
    raw_post_id:       Optional[str] = None

    @property
    def is_high_signal(self) -> bool:
        """Returns True if this hook has strong pattern signal (score ≥ 0.3)."""
        return self.signal_score >= 0.3


# ── Hook Extractor ────────────────────────────────────────────────────────────

class HookExtractor:
    """
    Extracts the best hook candidate from a post's title and body text.

    For each post:
    1. Clean the text (delegate to text_cleaner.py)
    2. Split into sentences (delegate to sentence_splitter.py)
    3. Evaluate the first N sentences as hook candidates
    4. Score each candidate against hook signal patterns
    5. Consider title as additional candidate
    6. Return the highest-scoring valid candidate

    Design principles:
    - Never raises on bad input — returns None if no valid hook found
    - Fast: no external API calls, no heavy models (pure regex + heuristics)
    - Configurable thresholds via Settings
    """

    def __init__(self):
        self.settings         = get_settings()
        self._splitter        = SentenceSplitter()
        self._min_chars       = self.settings.HOOK_MIN_CHARS
        self._max_chars       = self.settings.HOOK_MAX_CHARS
        self._max_sentences   = self.settings.HOOK_MAX_SENTENCES

    def extract(
        self,
        title:        str,
        body:         str,
        platform:     str   = "unknown",
        raw_post_id:  Optional[str] = None,
    ) -> Optional[HookExtractionResult]:
        """
        Extract the best hook from a post's title and body.

        Args:
            title:       Post title (or first line for platforms without titles).
            body:        Full post body text (may be empty for link posts).
            platform:    Platform name for logging context.
            raw_post_id: Database ID of the source post.

        Returns:
            HookExtractionResult if a valid hook is found, None otherwise.
        """
        # ── Clean inputs ─────────────────────────────────────────────────────
        clean_title = clean_for_extraction(title)
        clean_body  = clean_for_extraction(body)

        all_candidates: list[HookCandidate] = []

        # ── Strategy 1: Extract from body sentences ───────────────────────────
        if clean_body:
            body_candidates = self._extract_from_body(clean_body)
            all_candidates.extend(body_candidates)

        # ── Strategy 2: Use title as hook candidate ───────────────────────────
        if clean_title:
            title_candidate = self._evaluate_candidate(
                text=clean_title,
                source="title",
                sentence_index=0,
            )
            if title_candidate:
                all_candidates.append(title_candidate)

        # ── Strategy 3: Combine title + first body sentence ───────────────────
        if clean_title and clean_body:
            first_sentence = self._get_first_sentence(clean_body)
            if first_sentence and first_sentence != clean_title:
                combined_text = f"{clean_title} {first_sentence}"
                if len(combined_text) <= self._max_chars:
                    combined_candidate = self._evaluate_candidate(
                        text=combined_text,
                        source="title_plus_body",
                        sentence_index=0,
                        sentence_count=2,
                    )
                    if combined_candidate:
                        all_candidates.append(combined_candidate)

        # ── No candidates found ───────────────────────────────────────────────
        if not all_candidates:
            logger.debug(
                "No valid hook candidates found",
                extra={
                    "platform":    platform,
                    "raw_post_id": raw_post_id,
                    "title_len":   len(clean_title),
                    "body_len":    len(clean_body),
                },
            )
            return None

        # ── Select best candidate ─────────────────────────────────────────────
        best = max(all_candidates, key=lambda c: c.signal_score)

        logger.debug(
            "Hook extracted",
            extra={
                "platform":     platform,
                "source":       best.source,
                "signal_score": f"{best.signal_score:.3f}",
                "signals":      best.triggered_signals,
                "char_count":   best.char_count,
            },
        )

        return HookExtractionResult(
            hook_text=best.text,
            hook_hash=compute_text_hash(best.text),
            source=best.source,
            signal_score=best.signal_score,
            triggered_signals=best.triggered_signals,
            char_count=best.char_count,
            word_count=best.word_count,
            extraction_method=self._determine_method(best.source),
            candidates_count=len(all_candidates),
            raw_post_id=raw_post_id,
        )

    def _extract_from_body(self, body: str) -> list[HookCandidate]:
        """
        Extract and evaluate hook candidates from the post body.
        Evaluates:
        - Each of the first N sentences individually
        - Combinations of consecutive sentences (e.g., sentences 1+2)
        """
        sentences   = self._splitter.split(body)
        candidates: list[HookCandidate] = []

        if not sentences:
            return candidates

        # Evaluate individual sentences from the hook zone
        hook_zone = sentences[:self._max_sentences]

        for i, sentence in enumerate(hook_zone):
            candidate = self._evaluate_candidate(
                text=sentence,
                source=f"body_sentence_{i + 1}",
                sentence_index=i,
            )
            if candidate:
                candidates.append(candidate)

        # Evaluate sentence combinations (sentence 1+2, 1+2+3)
        for combo_size in range(2, min(len(hook_zone) + 1, self._max_sentences + 1)):
            combo_text = " ".join(hook_zone[:combo_size])
            if len(combo_text) <= self._max_chars:
                candidate = self._evaluate_candidate(
                    text=combo_text,
                    source=f"body_sentences_1_to_{combo_size}",
                    sentence_index=0,
                    sentence_count=combo_size,
                )
                if candidate:
                    candidates.append(candidate)

        return candidates

    def _evaluate_candidate(
        self,
        text:           str,
        source:         str,
        sentence_index: int,
        sentence_count: int = 1,
    ) -> Optional[HookCandidate]:
        """
        Evaluate a text string as a hook candidate.

        Validates length constraints, then scores against hook signal patterns.
        Returns None if the text fails validation.
        """
        normalized = normalize_whitespace(text)
        is_valid, reason = is_valid_hook_text(
            normalized,
            min_chars=self._min_chars,
            max_chars=self._max_chars,
        )

        if not is_valid:
            return None

        # Score against hook signals
        signal_score      = 0.0
        triggered_signals: list[str] = []

        for signal_name, pattern, bonus in _HOOK_SIGNALS:
            if pattern.search(normalized):
                signal_score += bonus
                triggered_signals.append(signal_name)

        # Apply penalties
        for penalty_name, pattern, penalty in _HOOK_PENALTIES:
            if pattern.search(normalized):
                signal_score += penalty   # penalty is already negative
                triggered_signals.append(f"PENALTY:{penalty_name}")

        # Base score: all valid hooks get a small baseline
        # (even plain hooks with no patterns have some value)
        signal_score = max(0.0, signal_score + 0.05)

        # Bonus for being the very first sentence (prime hook position)
        if sentence_index == 0:
            signal_score += 0.05

        # Slight penalty for very long hooks (harder to scan)
        if len(normalized) > 200:
            signal_score -= 0.05

        return HookCandidate(
            text=normalized,
            source=source,
            sentence_index=sentence_index,
            sentence_count=sentence_count,
            signal_score=round(signal_score, 4),
            triggered_signals=triggered_signals,
        )

    def _get_first_sentence(self, body: str) -> Optional[str]:
        """Returns the first sentence of the body, or None if empty."""
        sentences = self._splitter.split(body)
        return sentences[0] if sentences else None

    def _determine_method(self, source: str) -> str:
        """Maps source string to extraction method category."""
        if source == "title":
            return "title_fallback"
        if source == "title_plus_body":
            return "combined"
        return "sentence_extraction"

    def extract_batch(
        self,
        posts: list[dict],
    ) -> list[tuple[dict, Optional[HookExtractionResult]]]:
        """
        Extract hooks from a batch of post dictionaries.
        Each dict must have: title, body, platform, id (raw_post_id).

        Returns list of (post_dict, HookExtractionResult | None) tuples.
        Continues on errors — never drops the whole batch for one failure.
        """
        results: list[tuple[dict, Optional[HookExtractionResult]]] = []

        for post in posts:
            try:
                result = self.extract(
                    title=post.get("title", ""),
                    body=post.get("body", ""),
                    platform=post.get("platform", "unknown"),
                    raw_post_id=str(post.get("id", "")),
                )
                results.append((post, result))

            except Exception as exc:
                logger.error(
                    "Hook extraction failed for post",
                    extra={
                        "raw_post_id": post.get("id"),
                        "error":       str(exc),
                    },
                )
                results.append((post, None))

        successful = sum(1 for _, r in results if r is not None)
        logger.info(
            "Batch hook extraction complete",
            extra={
                "total":      len(posts),
                "successful": successful,
                "failed":     len(posts) - successful,
            },
        )

        return results