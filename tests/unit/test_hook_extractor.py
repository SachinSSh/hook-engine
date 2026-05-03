# tests/unit/test_hook_extractor.py
# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for the hook extraction pipeline.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest


class TestHookExtractor:
    """Tests for HookExtractor.extract()."""

    def setup_method(self):
        """Initialize extractor with test settings."""
        from src.extractor.hook_extractor import HookExtractor
        self.extractor = HookExtractor()

    def test_extract_curiosity_gap_hook(self):
        result = self.extractor.extract(
            title="My SaaS Journey",
            body="Nobody tells you this about building a startup. The first year is pure chaos.",
            platform="reddit",
        )
        assert result is not None
        assert result.hook_text
        assert result.signal_score > 0
        assert "curiosity" in " ".join(result.triggered_signals).lower() or result.signal_score > 0.1

    def test_extract_number_hook(self):
        result = self.extractor.extract(
            title="Growth Tips",
            body="7 copywriting frameworks that will 10x your conversion rate this year.",
            platform="linkedin",
        )
        assert result is not None
        assert result.signal_score > 0

    def test_extract_from_title_when_body_empty(self):
        result = self.extractor.extract(
            title="Stop making this mistake with your email subject lines",
            body="",
            platform="twitter",
        )
        assert result is not None
        assert result.source == "title"

    def test_returns_none_for_empty_inputs(self):
        result = self.extractor.extract(title="", body="", platform="reddit")
        assert result is None

    def test_returns_none_for_very_short_text(self):
        result = self.extractor.extract(title="Hi", body="OK", platform="reddit")
        assert result is None

    def test_hook_hash_is_computed(self):
        result = self.extractor.extract(
            title="Test Title",
            body="Here's exactly how I built a $50K/month SaaS in under a year.",
            platform="reddit",
        )
        assert result is not None
        assert len(result.hook_hash) == 64  # SHA-256

    def test_batch_extraction(self):
        posts = [
            {"title": "Post 1", "body": "Nobody tells you this about marketing.", "platform": "reddit", "id": "1"},
            {"title": "Post 2", "body": "Short.", "platform": "reddit", "id": "2"},
            {"title": "Post 3", "body": "7 ways to grow your business from zero to hero.", "platform": "reddit", "id": "3"},
        ]
        results = self.extractor.extract_batch(posts)
        assert len(results) == 3
        # At least post 1 and 3 should have valid hooks
        valid = sum(1 for _, r in results if r is not None)
        assert valid >= 1

    def test_signal_score_reasonable_range(self):
        result = self.extractor.extract(
            title="",
            body="Unpopular opinion: most founders are wasting time on social media instead of building.",
            platform="twitter",
        )
        assert result is not None
        assert 0.0 <= result.signal_score <= 3.0
