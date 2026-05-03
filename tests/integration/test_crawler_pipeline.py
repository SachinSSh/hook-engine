# tests/integration/test_crawler_pipeline.py
# ─────────────────────────────────────────────────────────────────────────────
# Integration tests for the crawler pipeline.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest


@pytest.mark.integration
class TestCrawlerPipeline:
    """Integration tests for the crawl → extract → classify pipeline."""

    def test_hook_extractor_full_flow(self):
        """Test that HookExtractor works end-to-end with real text."""
        from src.extractor.hook_extractor import HookExtractor

        extractor = HookExtractor()
        result = extractor.extract(
            title="How I Built a $100K Side Project in 6 Months",
            body=(
                "In June 2024, I had an idea while commuting to my 9-to-5. "
                "What if there was a tool that automated competitor analysis? "
                "I built an MVP in 2 weeks using Next.js and launched on Product Hunt. "
                "Within 3 months, I had 500 paying customers at $19/month."
            ),
            platform="reddit",
            raw_post_id="test-id-001",
        )

        assert result is not None
        assert result.hook_text
        assert result.hook_hash
        assert result.signal_score > 0
        assert result.extraction_method in ("sentence_extraction", "title_fallback", "combined")

    def test_extraction_preserves_context(self):
        """Test that extraction preserves important context signals."""
        from src.extractor.hook_extractor import HookExtractor

        extractor = HookExtractor()
        result = extractor.extract(
            title="",
            body="Nobody tells you this about fundraising: investors don't care about your product.",
            platform="twitter",
        )

        assert result is not None
        assert "nobody" in result.hook_text.lower() or result.signal_score > 0.1
