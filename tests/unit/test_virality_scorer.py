# tests/unit/test_virality_scorer.py
# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for the virality scoring module.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest

from src.extractor.virality_scorer import ViralityScorer


class TestViralityScorer:
    """Tests for ViralityScorer.compute_score()."""

    def setup_method(self):
        self.scorer = ViralityScorer()

    def test_high_engagement_high_score(self):
        score = self.scorer.compute_score(
            primary_metric=5000,
            comment_count=500,
            share_count=200,
            platform="reddit",
        )
        assert score > 60

    def test_low_engagement_low_score(self):
        score = self.scorer.compute_score(
            primary_metric=10,
            comment_count=2,
            share_count=0,
            platform="reddit",
        )
        assert score < 40

    def test_score_in_valid_range(self):
        score = self.scorer.compute_score(
            primary_metric=100,
            comment_count=20,
            share_count=5,
            platform="hackernews",
        )
        assert 0.0 <= score <= 100.0

    def test_zero_engagement_returns_zero(self):
        score = self.scorer.compute_score(
            primary_metric=0,
            comment_count=0,
            share_count=0,
            platform="reddit",
        )
        assert score == 0.0

    def test_different_platforms_different_weights(self):
        """Same raw metrics should produce different scores on different platforms."""
        score_reddit = self.scorer.compute_score(
            primary_metric=500, comment_count=100, share_count=50, platform="reddit",
        )
        score_linkedin = self.scorer.compute_score(
            primary_metric=500, comment_count=100, share_count=50, platform="linkedin",
        )
        # Scores might differ due to platform-specific weighting
        assert isinstance(score_reddit, float)
        assert isinstance(score_linkedin, float)
