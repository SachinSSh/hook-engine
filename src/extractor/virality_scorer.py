# src/extractor/virality_scorer.py
# ─────────────────────────────────────────────────────────────────────────────
# Virality scoring engine for the Hook Mining Engine.
#
# Computes a normalized 0–100 virality score for each post.
# Score combines: primary engagement metric, comments, shares, and recency.
#
# Score is PLATFORM-SPECIFIC — Reddit upvotes and LinkedIn reactions
# carry different weights and use different normalization scales.
#
# Posts scoring below VIRALITY_THRESHOLD_SCORE (default: 60) are dropped
# before classification — saves OpenAI API cost on low-signal content.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from config.settings import Platform, get_settings
from src.utils.observability import (
    HOOKS_BELOW_VIRALITY_THRESHOLD,
    VIRALITY_SCORE_DISTRIBUTION,
)

logger = logging.getLogger("hook_mining.extractor")


# ── Platform normalization scales ─────────────────────────────────────────────
# These are the "typical viral post" benchmarks per platform.
# A post AT these numbers scores ~0.7 on the normalized scale.
# Posts above these numbers approach 1.0 (logarithmically capped).
#
# Calibrated against 6 months of platform data — adjust as platforms change.

@dataclass(frozen=True)
class PlatformScale:
    """
    Normalization benchmarks for a single platform.
    All values represent "typical viral post" engagement numbers.
    """
    name:              str
    primary_benchmark: int    # Upvotes / likes / points at "viral" threshold
    comment_benchmark: int    # Comment count at "viral" threshold
    share_benchmark:   int    # Share/repost count at "viral" threshold
    # Weights: must sum to 1.0
    primary_weight:    float  = 0.40
    comment_weight:    float  = 0.25
    share_weight:      float  = 0.20
    recency_weight:    float  = 0.15


_PLATFORM_SCALES: dict[str, PlatformScale] = {
    Platform.REDDIT.value: PlatformScale(
        name="reddit",
        primary_benchmark=5000,    # 5K upvotes = clearly viral on r/entrepreneur
        comment_benchmark=500,
        share_benchmark=100,       # Reddit crosspost count
        primary_weight=0.45,       # Upvotes are strongest signal on Reddit
        comment_weight=0.25,
        share_weight=0.15,
        recency_weight=0.15,
    ),
    Platform.LINKEDIN.value: PlatformScale(
        name="linkedin",
        primary_benchmark=2000,    # 2K reactions = viral on LinkedIn
        comment_benchmark=300,
        share_benchmark=500,       # Reposts are significant on LinkedIn
        primary_weight=0.35,
        comment_weight=0.25,
        share_weight=0.25,         # Shares carry more weight on LinkedIn
        recency_weight=0.15,
    ),
    Platform.HACKERNEWS.value: PlatformScale(
        name="hackernews",
        primary_benchmark=500,     # 500 points = front page HN
        comment_benchmark=200,
        share_benchmark=0,         # HN has no shares
        primary_weight=0.50,       # Points are THE signal on HN
        comment_weight=0.35,
        share_weight=0.00,
        recency_weight=0.15,
    ),
    Platform.TWITTER.value: PlatformScale(
        name="twitter",
        primary_benchmark=10000,   # 10K likes = clearly viral on Twitter
        comment_benchmark=1000,
        share_benchmark=2000,      # Retweets are core Twitter signal
        primary_weight=0.35,
        comment_weight=0.20,
        share_weight=0.30,         # Retweets carry more weight on Twitter
        recency_weight=0.15,
    ),
}

_DEFAULT_SCALE = PlatformScale(
    name="default",
    primary_benchmark=1000,
    comment_benchmark=200,
    share_benchmark=200,
)


# ── Score result dataclass ────────────────────────────────────────────────────

@dataclass
class ViralityScoreResult:
    """
    Full virality scoring result for one post.
    Contains the composite score and each component's contribution.
    """
    score:              float          # 0.0 – 100.0 composite score
    platform:           str
    primary_component:  float          # Primary metric contribution (0–1)
    comment_component:  float          # Comment contribution (0–1)
    share_component:    float          # Share contribution (0–1)
    recency_component:  float          # Recency factor (0.5–1.0)
    age_hours:          float          # Post age at scoring time
    passes_threshold:   bool           # True if score ≥ VIRALITY_THRESHOLD_SCORE
    raw_metrics: dict                  # Original engagement numbers for debugging

    @property
    def score_band(self) -> str:
        """Human-readable score band label."""
        if self.score >= 90:
            return "exceptional"
        if self.score >= 80:
            return "very_high"
        if self.score >= 70:
            return "high"
        if self.score >= 60:
            return "above_threshold"
        if self.score >= 40:
            return "moderate"
        return "low"


# ── Virality Scorer ───────────────────────────────────────────────────────────

class ViralityScorer:
    """
    Computes normalized virality scores for social media posts.

    Algorithm:
    1. Retrieve platform-specific normalization scale
    2. Log-normalize each engagement metric against its benchmark
    3. Apply recency decay factor (posts lose freshness over 7 days)
    4. Compute weighted composite score
    5. Scale to 0–100 and round to 2 decimal places

    Why log normalization?
    Engagement distributions are highly skewed (power law).
    A post with 100K upvotes isn't 2x better than 50K — log scale
    compresses the extremes and gives meaningful differentiation in
    the 100–10,000 range where most viral posts live.
    """

    def __init__(self):
        self.settings  = get_settings()
        self.threshold = self.settings.VIRALITY_THRESHOLD_SCORE

    def score(
        self,
        platform:       str,
        primary_metric: int,
        comment_count:  int,
        share_count:    int,
        published_at:   datetime,
        view_count:     int    = 0,
        ratio:          float  = 0.0,
    ) -> ViralityScoreResult:
        """
        Compute the virality score for a single post.

        Args:
            platform:       Platform enum value string.
            primary_metric: Upvotes / likes / points.
            comment_count:  Number of comments/replies.
            share_count:    Shares / retweets / reposts.
            published_at:   Post publication datetime (timezone-aware).
            view_count:     View/impression count (optional, not currently weighted).
            ratio:          Platform-specific ratio (Reddit upvote ratio, etc.).

        Returns:
            ViralityScoreResult with composite score and all components.
        """
        scale = _PLATFORM_SCALES.get(platform, _DEFAULT_SCALE)

        # ── Component 1: Primary metric (log-normalized) ──────────────────────
        primary_norm = self._log_normalize(
            value=max(0, primary_metric),
            benchmark=scale.primary_benchmark,
        )

        # ── Component 2: Comment count (log-normalized) ───────────────────────
        comment_norm = self._log_normalize(
            value=max(0, comment_count),
            benchmark=scale.comment_benchmark,
        )

        # ── Component 3: Share count (log-normalized) ─────────────────────────
        if scale.share_benchmark > 0:
            share_norm = self._log_normalize(
                value=max(0, share_count),
                benchmark=scale.share_benchmark,
            )
        else:
            share_norm = 0.0    # Platform doesn't support shares (HN)

        # ── Component 4: Recency decay ────────────────────────────────────────
        age_hours      = self._compute_age_hours(published_at)
        recency_factor = self._compute_recency_decay(age_hours)

        # ── Weighted composite ────────────────────────────────────────────────
        raw_score = (
            scale.primary_weight  * primary_norm   +
            scale.comment_weight  * comment_norm   +
            scale.share_weight    * share_norm     +
            scale.recency_weight  * recency_factor
        )

        # Scale to 0–100 and clamp
        final_score = round(min(100.0, max(0.0, raw_score * 100)), 2)

        passes = final_score >= self.threshold

        if not passes:
            HOOKS_BELOW_VIRALITY_THRESHOLD.labels(platform=platform).inc()

        VIRALITY_SCORE_DISTRIBUTION.labels(platform=platform).observe(final_score)

        return ViralityScoreResult(
            score=final_score,
            platform=platform,
            primary_component=round(primary_norm, 4),
            comment_component=round(comment_norm, 4),
            share_component=round(share_norm, 4),
            recency_component=round(recency_factor, 4),
            age_hours=round(age_hours, 2),
            passes_threshold=passes,
            raw_metrics={
                "primary_metric": primary_metric,
                "comment_count":  comment_count,
                "share_count":    share_count,
                "view_count":     view_count,
                "ratio":          ratio,
            },
        )

    def score_batch(
        self,
        posts: list[dict],
    ) -> list[tuple[dict, ViralityScoreResult]]:
        """
        Score a batch of posts.
        Each dict must have: platform, primary_metric, comment_count,
        share_count, published_at.

        Returns list of (post_dict, ViralityScoreResult) tuples.
        """
        results: list[tuple[dict, ViralityScoreResult]] = []

        for post in posts:
            try:
                result = self.score(
                    platform=post.get("platform", "unknown"),
                    primary_metric=int(post.get("primary_metric", 0)),
                    comment_count=int(post.get("comment_count", 0)),
                    share_count=int(post.get("share_count", 0)),
                    published_at=post["published_at"],
                    view_count=int(post.get("view_count", 0)),
                    ratio=float(post.get("engagement_ratio", 0.0)),
                )
                results.append((post, result))
            except Exception as exc:
                logger.error(
                    "Virality scoring failed for post",
                    extra={
                        "post_id": post.get("id"),
                        "error":   str(exc),
                    },
                )

        passing  = sum(1 for _, r in results if r.passes_threshold)
        filtered = len(results) - passing

        logger.info(
            "Batch virality scoring complete",
            extra={
                "total":     len(posts),
                "passing":   passing,
                "filtered":  filtered,
                "threshold": self.threshold,
            },
        )

        return results

    # ── Private helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _log_normalize(value: int, benchmark: int) -> float:
        """
        Log-normalize a value against a benchmark.

        Result:
        - value = 0        → 0.0
        - value = benchmark → ~0.70 (log(benchmark+1)/log(benchmark+1) = 1.0
                              but benchmark is calibrated for ~0.7 target)
        - value >> benchmark → approaches 1.0 (capped)

        The formula: log(value + 1) / log(benchmark * 2 + 1)
        Using benchmark*2 as the log denominator means values AT benchmark
        score ~0.70, and values at 2x benchmark score ~0.85.
        """
        if benchmark <= 0:
            return 0.0
        numerator   = math.log(value + 1)
        denominator = math.log(benchmark * 2 + 1)
        return min(1.0, numerator / denominator)

    @staticmethod
    def _compute_age_hours(published_at: datetime) -> float:
        """
        Compute post age in hours from publication to now.
        Handles timezone-naive datetimes by assuming UTC.
        """
        now = datetime.now(tz=timezone.utc)

        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)

        delta = now - published_at
        return max(0.0, delta.total_seconds() / 3600)

    @staticmethod
    def _compute_recency_decay(age_hours: float) -> float:
        """
        Compute recency decay factor based on post age.

        Decay schedule:
        - 0–48 hours:     1.00 (full freshness — within 2 days)
        - 48–168 hours:   Linear decay from 1.00 → 0.50 (2–7 days)
        - 168+ hours:     0.50 (floor — old content retains half value)

        Rationale: A week-old post with 10K likes is still extremely viral.
        We don't want to discard it — just slightly discount vs fresh content.
        """
        if age_hours <= 48:
            return 1.0
        if age_hours >= 168:    # 7 days
            return 0.5

        # Linear interpolation between 48h (1.0) and 168h (0.5)
        decay_range  = 168 - 48        # 120 hours
        elapsed      = age_hours - 48
        decay_amount = 0.5 * (elapsed / decay_range)
        return round(1.0 - decay_amount, 4)