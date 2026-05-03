# src/sources/hackernews_source.py
# ─────────────────────────────────────────────────────────────────────────────
# HackerNews data source using the Algolia HN Search API.
# No API key required — Algolia's HN API is fully public.
# Discovers top-scoring posts from the past 7 days.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from src.sources.base_source import (
    BaseSource,
    EngagementMetrics,
    RawPostCandidate,
)
from src.utils.http_client import build_http_client, http_get_with_retry
from src.utils.observability import POSTS_CRAWLED_TOTAL, POSTS_FAILED_TOTAL
from config.settings import Platform

logger = logging.getLogger("hook_mining.sources.hackernews")

# ── HN Algolia API constants ──────────────────────────────────────────────────

_HN_ALGOLIA_BASE_URL = "https://hn.algolia.com"
_HN_SEARCH_ENDPOINT  = "/api/v1/search"
_HN_ITEM_BASE_URL    = "https://news.ycombinator.com/item?id="

# Story types we want — "show" and "ask" posts often have rich text hooks
_HN_VALID_STORY_TAGS = {"story", "show_hn", "ask_hn"}


class HackerNewsSource(BaseSource):
    """
    HackerNews viral post discovery via Algolia HN Search API.

    Strategy:
    - Queries Algolia with: tags=story, points > MIN_POINTS, last 7 days
    - Paginates through results up to the requested limit
    - HN posts have a title (the hook candidate) + optional text body
    - External link posts return URL only — body crawled by Scrapy

    No authentication required.
    API docs: https://hn.algolia.com/api
    """

    @property
    def platform(self) -> Platform:
        return Platform.HACKERNEWS

    # ── Credential validation ─────────────────────────────────────────────────

    async def validate_credentials(self) -> None:
        """
        HN Algolia API requires no credentials.
        Validates by checking the API is reachable.
        """
        # No credentials needed — just verify connectivity
        is_up = await self.health_check()
        if not is_up:
            raise ConnectionError(
                "HackerNews Algolia API is not reachable. "
                "Check network connectivity or https://status.algolia.com"
            )
        logger.info("HackerNews source: no credentials required (public API)")

    # ── Health check ─────────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """Verifies HN Algolia API is reachable with a minimal search query."""
        try:
            async with build_http_client(
                base_url=_HN_ALGOLIA_BASE_URL,
                timeout=10.0,
            ) as client:
                response = await http_get_with_retry(
                    url=_HN_SEARCH_ENDPOINT,
                    client=client,
                    params={"tags": "story", "hitsPerPage": 1},
                )
                return response.status_code == 200
        except Exception as exc:
            logger.warning(
                "HackerNews health check failed",
                extra={"error": str(exc)},
            )
            return False

    # ── Main discovery method ─────────────────────────────────────────────────

    async def discover_viral_posts(
        self,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Discovers viral HackerNews posts from the past 7 days.

        Uses Algolia's numeric filters to get posts with high point counts.
        Paginates automatically if a single page doesn't fill the limit.
        """
        self._log_discovery_start(limit)
        start_time = time.monotonic()

        # Calculate UNIX timestamp for 7 days ago
        seven_days_ago = int(
            (datetime.now(tz=timezone.utc) - timedelta(days=7)).timestamp()
        )

        candidates:    list[RawPostCandidate] = []
        page:          int = 0
        hits_per_page: int = min(50, limit)   # Algolia max is 1000, but 50 is safe

        async with build_http_client(
            base_url=_HN_ALGOLIA_BASE_URL,
            timeout=30.0,
        ) as client:

            while len(candidates) < limit:
                try:
                    params = {
                        "tags":          "story",
                        "numericFilters": (
                            f"points>={self.settings.HACKERNEWS_MIN_POINTS},"
                            f"created_at_i>{seven_days_ago}"
                        ),
                        "hitsPerPage":   hits_per_page,
                        "page":          page,
                        # Sort by points (most relevant = most viral for our use case)
                        "attributesToRetrieve": (
                            "objectID,title,url,author,points,"
                            "num_comments,created_at,story_text,_tags"
                        ),
                    }

                    response = await http_get_with_retry(
                        url=_HN_SEARCH_ENDPOINT,
                        client=client,
                        params=params,
                    )

                    data  = response.json()
                    hits  = data.get("hits", [])
                    nb_pages = data.get("nbPages", 0)

                    if not hits:
                        logger.info(
                            "No more HN results available",
                            extra={"page": page, "found_so_far": len(candidates)},
                        )
                        break

                    for hit in hits:
                        candidate = self._hit_to_candidate(hit)
                        if candidate is not None:
                            candidates.append(candidate)

                    logger.debug(
                        "Fetched HN page",
                        extra={
                            "page":       page,
                            "hits":       len(hits),
                            "total_so_far": len(candidates),
                        },
                    )

                    page += 1

                    # Don't paginate beyond what Algolia has
                    if page >= nb_pages:
                        break

                    # Be polite to the API — 200ms between pages
                    import asyncio
                    await asyncio.sleep(0.2)

                except Exception as exc:
                    logger.error(
                        "Error fetching HN page",
                        extra={"page": page, "error": str(exc)},
                    )
                    POSTS_FAILED_TOTAL.labels(
                        platform=self.platform.value,
                        error_type="fetch_error",
                    ).inc()
                    break

        # Sort by points descending and trim to limit
        candidates.sort(
            key=lambda c: c.engagement_metrics.primary_metric,
            reverse=True,
        )
        final_posts = candidates[:limit]

        duration = time.monotonic() - start_time
        self._log_discovery_complete(len(final_posts), limit, duration)
        POSTS_CRAWLED_TOTAL.labels(platform=self.platform.value).inc(len(final_posts))

        return final_posts

    # ── Hit parser ────────────────────────────────────────────────────────────

    def _hit_to_candidate(
        self,
        hit: dict[str, Any],
    ) -> RawPostCandidate | None:
        """
        Converts an Algolia search hit to a RawPostCandidate.
        Returns None if the hit doesn't meet quality thresholds.
        """
        points = hit.get("points") or 0
        if points < self.settings.HACKERNEWS_MIN_POINTS:
            return None

        title = (hit.get("title") or "").strip()
        if not title:
            return None

        object_id   = hit.get("objectID", "")
        hn_url      = f"{_HN_ITEM_BASE_URL}{object_id}"
        external_url = hit.get("url") or ""

        # For Ask HN / Show HN posts, the HN discussion URL is the canonical URL
        # For link posts, we use the external URL for crawling
        # but store the HN discussion URL as the reference
        is_self_post = not bool(external_url)
        crawl_url    = hn_url if is_self_post else external_url

        # story_text is HTML — contains the post body for Ask HN posts
        raw_body      = hit.get("story_text") or ""
        # Strip basic HTML for now — full cleaning done in text_cleaner.py
        from src.utils.text_utils import strip_html
        body = strip_html(raw_body).strip() if raw_body else ""

        # Parse created_at ISO string to aware datetime
        created_at_str = hit.get("created_at", "")
        try:
            published_at = datetime.fromisoformat(
                created_at_str.replace("Z", "+00:00")
            )
        except (ValueError, AttributeError):
            published_at = datetime.now(tz=timezone.utc)

        # Extract HN-specific tags
        tags = [
            t for t in (hit.get("_tags") or [])
            if not t.startswith("author_")
            and not t.startswith("story_")
        ]

        metrics = EngagementMetrics(
            primary_metric=max(0, points),
            comment_count=max(0, hit.get("num_comments") or 0),
            share_count=0,
            view_count=0,
            ratio=0.0,
        )

        return RawPostCandidate(
            url=crawl_url,
            title=title,
            platform=Platform.HACKERNEWS,
            engagement_metrics=metrics,
            published_at=published_at,
            author=hit.get("author") or "",
            body=body,
            post_id=object_id,
            subreddit=None,
            tags=tags,
            language="en",
            is_self_post=is_self_post,
        )