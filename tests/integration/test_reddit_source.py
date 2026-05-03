# tests/integration/test_reddit_source.py
# ─────────────────────────────────────────────────────────────────────────────
# Integration tests for the Reddit data source.
# Requires REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in .env.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest


@pytest.mark.integration
@pytest.mark.skipif(
    True,  # Skip by default — requires real Reddit credentials
    reason="Requires real Reddit API credentials",
)
class TestRedditSource:
    """Integration tests for RedditSource (requires live API)."""

    @pytest.mark.asyncio
    async def test_discover_viral_posts(self):
        from config.settings import get_settings
        from src.sources.reddit_source import RedditSource

        settings = get_settings()
        source = RedditSource(settings)

        candidates = await source.discover_viral_posts(limit=5)
        assert len(candidates) > 0

        for candidate in candidates:
            assert candidate.url
            assert candidate.platform.value == "reddit"
            assert candidate.engagement_metrics.primary_metric >= 0

    @pytest.mark.asyncio
    async def test_health_check(self):
        from config.settings import get_settings
        from src.sources.reddit_source import RedditSource

        settings = get_settings()
        source = RedditSource(settings)

        is_healthy = await source.health_check()
        assert isinstance(is_healthy, bool)
