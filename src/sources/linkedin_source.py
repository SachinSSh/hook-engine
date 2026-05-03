# src/sources/linkedin_source.py
# ─────────────────────────────────────────────────────────────────────────────
# LinkedIn viral post discovery via RapidAPI LinkedIn Data API.
# Searches for high-engagement posts from configured hashtags and topics.
# Only public post data (text, reactions, comments) is collected.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Any

from src.sources.base_source import (
    BaseSource,
    EngagementMetrics,
    RawPostCandidate,
)
from src.utils.http_client import build_http_client, http_get_with_retry
from src.utils.observability import POSTS_CRAWLED_TOTAL, POSTS_FAILED_TOTAL
from config.settings import Platform

logger = logging.getLogger("hook_mining.sources.linkedin")

# ── RapidAPI LinkedIn endpoint ────────────────────────────────────────────────

_RAPIDAPI_BASE_URL          = "https://linkedin-data-api.p.rapidapi.com"
_HASHTAG_FEED_ENDPOINT      = "/get-hashtag-feed"
_POST_DETAILS_ENDPOINT      = "/get-post-details"

# LinkedIn hashtags that consistently produce high-engagement marketing content
_DEFAULT_HASHTAGS: list[str] = [
    "marketing", "entrepreneurship", "startup", "growthhacking",
    "copywriting", "contentmarketing", "saas", "productivity",
    "leadership", "branding", "sales", "digitalmarketing",
]


class LinkedInSource(BaseSource):
    """
    LinkedIn viral post discovery via RapidAPI LinkedIn Data API.

    Strategy:
    - Queries high-engagement hashtag feeds via RapidAPI
    - Filters posts by minimum reaction count
    - Returns post text directly (no additional crawl required)
    - Distributes requests across multiple hashtags to maximize diversity

    Legal note:
    Only public LinkedIn post data is collected.
    No private profiles, no DMs, no authenticated user data.
    Collecting publicly available data is a standard practice
    in content intelligence and SEO tools.

    RapidAPI plan required:
    Subscribe at: rapidapi.com/rockapis-rockapis-default/api/linkedin-data-api
    """

    @property
    def platform(self) -> Platform:
        return Platform.LINKEDIN

    # ── Credential validation ─────────────────────────────────────────────────

    async def validate_credentials(self) -> None:
        """Validates RapidAPI key is configured and accepted."""
        if not self.settings.LINKEDIN_RAPIDAPI_KEY:
            raise ValueError(
                "LINKEDIN_RAPIDAPI_KEY is not set. "
                "Subscribe at rapidapi.com and set the key in .env"
            )

        # Test credentials with a minimal API call
        try:
            is_up = await self.health_check()
            if not is_up:
                raise PermissionError(
                    "LinkedIn RapidAPI key was rejected. "
                    "Verify the key at rapidapi.com/developer/apps"
                )
        except PermissionError:
            raise
        except Exception as exc:
            raise ConnectionError(
                f"Could not reach LinkedIn RapidAPI: {exc}"
            )

    # ── Health check ─────────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """Checks RapidAPI LinkedIn endpoint availability."""
        try:
            async with build_http_client(
                base_url=_RAPIDAPI_BASE_URL,
                headers=self._get_rapidapi_headers(),
                timeout=10.0,
            ) as client:
                response = await http_get_with_retry(
                    url=_HASHTAG_FEED_ENDPOINT,
                    client=client,
                    params={"hashtag": "marketing", "start": "0"},
                    expected_status=200,
                )
                return response.status_code == 200

        except Exception as exc:
            logger.warning(
                "LinkedIn health check failed",
                extra={"error": str(exc)},
            )
            return False

    # ── Main discovery method ─────────────────────────────────────────────────

    async def discover_viral_posts(
        self,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Discovers viral LinkedIn posts from configured hashtag feeds.

        Distributes limit across _DEFAULT_HASHTAGS.
        Posts are filtered by LINKEDIN_MIN_REACTIONS threshold.
        """
        self._log_discovery_start(limit)
        start_time = time.monotonic()

        hashtags      = _DEFAULT_HASHTAGS
        per_hashtag   = max(5, limit // len(hashtags))
        all_candidates: list[RawPostCandidate] = []

        async with build_http_client(
            base_url=_RAPIDAPI_BASE_URL,
            headers=self._get_rapidapi_headers(),
            timeout=30.0,
        ) as client:

            # Process hashtags concurrently (up to 3 at a time)
            # RapidAPI plans typically allow 5-10 concurrent connections
            semaphore = asyncio.Semaphore(3)

            async def fetch_hashtag(hashtag: str) -> list[RawPostCandidate]:
                async with semaphore:
                    return await self._fetch_hashtag_posts(
                        client=client,
                        hashtag=hashtag,
                        limit=per_hashtag,
                    )

            tasks   = [fetch_hashtag(h) for h in hashtags]
            results = await asyncio.gather(*tasks, return_exceptions=True)

            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    logger.error(
                        "Failed to fetch LinkedIn hashtag",
                        extra={
                            "hashtag": hashtags[i],
                            "error":   str(result),
                        },
                    )
                    POSTS_FAILED_TOTAL.labels(
                        platform=self.platform.value,
                        error_type="hashtag_fetch_error",
                    ).inc()
                else:
                    all_candidates.extend(result)

        # Deduplicate by URL
        seen_urls    = set()
        unique_posts: list[RawPostCandidate] = []
        for candidate in all_candidates:
            if candidate.url not in seen_urls:
                seen_urls.add(candidate.url)
                unique_posts.append(candidate)

        # Sort by reaction count descending
        unique_posts.sort(
            key=lambda p: p.engagement_metrics.primary_metric,
            reverse=True,
        )
        final_posts = unique_posts[:limit]

        duration = time.monotonic() - start_time
        self._log_discovery_complete(len(final_posts), limit, duration)
        POSTS_CRAWLED_TOTAL.labels(platform=self.platform.value).inc(len(final_posts))

        return final_posts

    # ── Per-hashtag fetch ─────────────────────────────────────────────────────

    async def _fetch_hashtag_posts(
        self,
        client: Any,
        hashtag: str,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Fetches top posts for a single LinkedIn hashtag.
        Handles pagination via the 'start' parameter.
        """
        candidates:  list[RawPostCandidate] = []
        start_index: int = 0
        page_size:   int = 50   # Max per request for this API

        while len(candidates) < limit:
            try:
                response = await http_get_with_retry(
                    url=_HASHTAG_FEED_ENDPOINT,
                    client=client,
                    params={
                        "hashtag": hashtag,
                        "start":   str(start_index),
                    },
                )

                data  = response.json()
                posts = data.get("data", []) or data.get("posts", []) or []

                if not posts:
                    break

                for post_data in posts:
                    candidate = self._post_data_to_candidate(
                        post_data=post_data,
                        hashtag=hashtag,
                    )
                    if candidate is not None:
                        candidates.append(candidate)

                start_index += page_size

                # Stop if API returned fewer results than requested
                if len(posts) < page_size:
                    break

                await asyncio.sleep(0.3)  # Respect rate limits

            except Exception as exc:
                logger.warning(
                    "Error fetching LinkedIn hashtag page",
                    extra={
                        "hashtag":     hashtag,
                        "start_index": start_index,
                        "error":       str(exc),
                    },
                )
                break

        return candidates[:limit]

    # ── Post parser ───────────────────────────────────────────────────────────

    def _post_data_to_candidate(
        self,
        post_data: dict[str, Any],
        hashtag: str,
    ) -> RawPostCandidate | None:
        """
        Converts a RapidAPI LinkedIn post dict to a RawPostCandidate.
        Returns None if the post doesn't meet minimum quality thresholds.
        """
        # Extract reaction count (different API response shapes handled)
        reactions = (
            post_data.get("totalReactionCount")
            or post_data.get("likeCount")
            or post_data.get("numLikes")
            or 0
        )

        if reactions < self.settings.LINKEDIN_MIN_REACTIONS:
            return None

        # Extract post text
        text = (
            post_data.get("text")
            or post_data.get("commentary")
            or post_data.get("content", {}).get("text", "")
            or ""
        ).strip()

        if not text:
            return None

        # Extract post URL
        post_url = (
            post_data.get("url")
            or post_data.get("shareUrl")
            or post_data.get("postUrl")
            or ""
        )
        if not post_url:
            post_id = post_data.get("id") or post_data.get("urn", "")
            post_url = f"https://www.linkedin.com/feed/update/{post_id}/"

        # Extract comment count
        comment_count = (
            post_data.get("commentsCount")
            or post_data.get("numComments")
            or 0
        )

        # Extract share/repost count
        share_count = (
            post_data.get("repostsCount")
            or post_data.get("numShares")
            or 0
        )

        # Extract author
        author_data = post_data.get("author") or post_data.get("actor") or {}
        author_name = (
            author_data.get("name")
            or author_data.get("firstName", "")
            + " " + author_data.get("lastName", "")
        ).strip() or "Unknown"

        # Published time
        published_at_ms = (
            post_data.get("postedAt")
            or post_data.get("createdAt")
            or post_data.get("time")
        )
        if published_at_ms and isinstance(published_at_ms, (int, float)):
            # Handle both millisecond and second timestamps
            ts = published_at_ms / 1000 if published_at_ms > 1e10 else published_at_ms
            published_at = datetime.fromtimestamp(ts, tz=timezone.utc)
        else:
            published_at = datetime.now(tz=timezone.utc)

        metrics = EngagementMetrics(
            primary_metric=max(0, int(reactions)),
            comment_count=max(0, int(comment_count)),
            share_count=max(0, int(share_count)),
            view_count=max(0, int(post_data.get("viewCount") or 0)),
            ratio=0.0,
        )

        return RawPostCandidate(
            url=post_url,
            title=text[:100] + ("..." if len(text) > 100 else ""),  # Title = first 100 chars
            platform=Platform.LINKEDIN,
            engagement_metrics=metrics,
            published_at=published_at,
            author=author_name,
            body=text,          # LinkedIn API returns full text directly
            post_id=post_data.get("id") or post_data.get("urn", ""),
            subreddit=None,
            tags=[hashtag],
            language="en",
            is_self_post=True,  # LinkedIn posts are always text-based
        )

    # ── Header builder ────────────────────────────────────────────────────────

    def _get_rapidapi_headers(self) -> dict[str, str]:
        """Returns RapidAPI authentication headers."""
        return {
            "X-RapidAPI-Key":  self.settings.LINKEDIN_RAPIDAPI_KEY,
            "X-RapidAPI-Host": self.settings.LINKEDIN_RAPIDAPI_HOST,
        }