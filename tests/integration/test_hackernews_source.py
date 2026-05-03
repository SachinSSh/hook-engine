# tests/integration/test_hackernews_source.py
# ─────────────────────────────────────────────────────────────────────────────
# Integration tests for the HackerNews data source.
# Uses the public Algolia HN API — no credentials required.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest


@pytest.mark.integration
@pytest.mark.skipif(
    True,  # Skip by default — requires network access
    reason="Requires network access to HN Algolia API",
)
class TestHackerNewsSource:
    """Integration tests for HackerNewsSource (requires network)."""

    @pytest.mark.asyncio
    async def test_discover_viral_posts(self):
        from config.settings import get_settings
        from src.sources.hackernews_source import HackerNewsSource

        settings = get_settings()
        source = HackerNewsSource(settings)

        candidates = await source.discover_viral_posts(limit=5)
        assert len(candidates) > 0

        for candidate in candidates:
            assert candidate.url
            assert candidate.platform.value == "hackernews"
            assert candidate.engagement_metrics.primary_metric >= 0

    @pytest.mark.asyncio
    async def test_health_check(self):
        from config.settings import get_settings
        from src.sources.hackernews_source import HackerNewsSource

        settings = get_settings()
        source = HackerNewsSource(settings)

        is_healthy = await source.health_check()
        assert isinstance(is_healthy, bool)
