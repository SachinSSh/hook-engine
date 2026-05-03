# src/sources/twitter_source.py
# ─────────────────────────────────────────────────────────────────────────────
# Twitter/X viral post discovery using Twitter API v2.
# Uses the Bearer Token (App-Only Auth) — no user auth required.
# Discovers high-engagement tweets from configured topics and search queries.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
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

logger = logging.getLogger("hook_mining.sources.twitter")

# ── Twitter API v2 constants ──────────────────────────────────────────────────

_TWITTER_API_BASE    = "https://api.twitter.com"
_RECENT_SEARCH_PATH  = "/2/tweets/search/recent"
_TWEET_FIELDS        = (
    "id,text,author_id,created_at,public_metrics,"
    "lang,conversation_id,entities"
)
_EXPANSIONS          = "author_id"
_USER_FIELDS         = "username,name,public_metrics"
_MAX_RESULTS_PER_REQ = 100    # Twitter API v2 max per request

# Search queries that surface high-engagement marketing / growth content
_SEARCH_QUERIES: list[str] = [
    "copywriting tips -is:retweet lang:en",
    "marketing strategy -is:retweet lang:en",
    "startup growth -is:retweet lang:en",
    "content strategy -is:retweet lang:en",
    "entrepreneurship tips -is:retweet lang:en",
    "SaaS growth -is:retweet lang:en",
    "personal branding -is:retweet lang:en",
]


class TwitterSource(BaseSource):
    """
    Twitter/X viral tweet discovery via Twitter API v2 Recent Search.

    Strategy:
    - Runs multiple search queries for marketing/growth topics
    - Filters by minimum likes + retweets
    - Returns tweet text as both title and body (tweets are inherently short)
    - Uses App-Only Bearer Token auth (no user OAuth flow)

    API limits (Free tier):
    - 500,000 tweets/month read cap
    - 1 request / 15 seconds for recent search
    - We stay well within limits with our weekly crawl schedule

    API limits (Basic tier, $100/month):
    - No monthly cap concerns
    - Higher rate limits

    Requires: Twitter Developer Account + App with Read permissions
    """

    @property
    def platform(self) -> Platform:
        return Platform.TWITTER

    def _get_auth_headers(self) -> dict[str, str]:
        """Returns Twitter API v2 Bearer Token authentication header."""
        return {
            "Authorization": f"Bearer {self.settings.TWITTER_BEARER_TOKEN}",
        }

    # ── Credential validation ─────────────────────────────────────────────────

    async def validate_credentials(self) -> None:
        """Validates Twitter Bearer Token is set and accepted by the API."""
        if not self.settings.TWITTER_BEARER_TOKEN:
            raise ValueError(
                "TWITTER_BEARER_TOKEN is not set. "
                "Create a Twitter Developer app at developer.twitter.com"
            )

        try:
            is_up = await self.health_check()
            if not is_up:
                raise PermissionError(
                    "Twitter API rejected the Bearer Token. "
                    "Verify the token at developer.twitter.com/en/portal/dashboard"
                )
        except PermissionError:
            raise
        except Exception as exc:
            raise ConnectionError(f"Could not reach Twitter API: {exc}")

    # ── Health check ─────────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """Checks Twitter API v2 availability with a minimal query."""
        try:
            async with build_http_client(
                base_url=_TWITTER_API_BASE,
                headers=self._get_auth_headers(),
                timeout=10.0,
            ) as client:
                response = await http_get_with_retry(
                    url=_RECENT_SEARCH_PATH,
                    client=client,
                    params={
                        "query":      "marketing lang:en -is:retweet",
                        "max_results": 10,
                        "tweet.fields": "id,text",
                    },
                    expected_status=200,
                )
                return response.status_code == 200

        except Exception as exc:
            logger.warning(
                "Twitter health check failed",
                extra={"error": str(exc)},
            )
            return False

    # ── Main discovery method ─────────────────────────────────────────────────

    async def discover_viral_posts(
        self,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Discovers viral tweets from the past 7 days using multiple search queries.
        Filters by minimum likes and retweet thresholds.
        """
        self._log_discovery_start(limit)
        start_time = time.monotonic()

        per_query      = max(10, limit // len(_SEARCH_QUERIES))
        all_candidates: list[RawPostCandidate] = []

        async with build_http_client(
            base_url=_TWITTER_API_BASE,
            headers=self._get_auth_headers(),
            timeout=30.0,
        ) as client:

            for query in _SEARCH_QUERIES:
                if len(all_candidates) >= limit * 2:
                    # Have enough candidates — stop fetching
                    break

                try:
                    candidates = await self._fetch_query_results(
                        client=client,
                        query=query,
                        limit=per_query * 3,  # Fetch 3x to account for filtering
                    )
                    all_candidates.extend(candidates)

                    logger.debug(
                        "Fetched Twitter query results",
                        extra={
                            "query":            query[:50],
                            "results":          len(candidates),
                            "total_so_far":     len(all_candidates),
                        },
                    )

                    # Twitter API rate limit: ~1 req/15s on free tier
                    # On Basic+ tier this can be reduced significantly
                    await asyncio.sleep(15)

                except Exception as exc:
                    logger.error(
                        "Twitter query failed",
                        extra={"query": query[:50], "error": str(exc)},
                    )
                    POSTS_FAILED_TOTAL.labels(
                        platform=self.platform.value,
                        error_type="query_error",
                    ).inc()

        # Deduplicate by tweet ID
        seen_ids     = set()
        unique_posts: list[RawPostCandidate] = []
        for candidate in all_candidates:
            if candidate.post_id not in seen_ids:
                seen_ids.add(candidate.post_id)
                unique_posts.append(candidate)

        # Sort by total engagement (likes + retweets) descending
        unique_posts.sort(
            key=lambda p: p.engagement_metrics.total_engagement(),
            reverse=True,
        )
        final_posts = unique_posts[:limit]

        duration = time.monotonic() - start_time
        self._log_discovery_complete(len(final_posts), limit, duration)
        POSTS_CRAWLED_TOTAL.labels(platform=self.platform.value).inc(len(final_posts))

        return final_posts

    # ── Query fetcher ─────────────────────────────────────────────────────────

    async def _fetch_query_results(
        self,
        client: Any,
        query: str,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Fetches tweets for a single search query.
        Handles pagination via next_token.
        """
        candidates:  list[RawPostCandidate] = []
        next_token:  str | None             = None
        fetched:     int                    = 0

        # Twitter API v2 time window: past 7 days
        start_time = (
            datetime.now(tz=timezone.utc) - timedelta(days=7)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")

        while fetched < limit:
            params: dict[str, Any] = {
                "query":         query,
                "max_results":   min(_MAX_RESULTS_PER_REQ, limit - fetched),
                "tweet.fields":  _TWEET_FIELDS,
                "expansions":    _EXPANSIONS,
                "user.fields":   _USER_FIELDS,
                "start_time":    start_time,
                "sort_order":    "relevancy",
            }
            if next_token:
                params["next_token"] = next_token

            try:
                response = await http_get_with_retry(
                    url=_RECENT_SEARCH_PATH,
                    client=client,
                    params=params,
                )

                data   = response.json()
                tweets = data.get("data", [])
                users  = {
                    u["id"]: u
                    for u in data.get("includes", {}).get("users", [])
                }
                meta   = data.get("meta", {})

                if not tweets:
                    break

                for tweet in tweets:
                    candidate = self._tweet_to_candidate(
                        tweet=tweet,
                        users=users,
                    )
                    if candidate is not None:
                        candidates.append(candidate)

                fetched    += len(tweets)
                next_token  = meta.get("next_token")

                if not next_token:
                    break

            except Exception as exc:
                logger.warning(
                    "Error fetching Twitter page",
                    extra={"query": query[:50], "error": str(exc)},
                )
                break

        return candidates

    # ── Tweet parser ──────────────────────────────────────────────────────────

    def _tweet_to_candidate(
        self,
        tweet: dict[str, Any],
        users: dict[str, Any],
    ) -> RawPostCandidate | None:
        """
        Converts a Twitter API v2 tweet object to a RawPostCandidate.
        Returns None if tweet doesn't meet engagement thresholds.
        """
        metrics     = tweet.get("public_metrics", {})
        like_count  = metrics.get("like_count", 0)
        rt_count    = metrics.get("retweet_count", 0)
        reply_count = metrics.get("reply_count", 0)
        quote_count = metrics.get("quote_count", 0)

        # Apply minimum engagement filters
        if like_count < self.settings.TWITTER_MIN_LIKES:
            return None
        if rt_count < self.settings.TWITTER_MIN_RETWEETS:
            return None

        text = (tweet.get("text") or "").strip()
        if not text:
            return None

        # Skip very short tweets (not enough hook content)
        if len(text) < 30:
            return None

        tweet_id = tweet.get("id", "")
        author_id = tweet.get("author_id", "")
        author   = users.get(author_id, {})
        username = author.get("username") or author.get("name") or "unknown"

        tweet_url = f"https://twitter.com/{username}/status/{tweet_id}"

        lang = tweet.get("lang", "en")
        if lang not in ("en", "und"):
            return None     # Skip non-English tweets

        # Parse created_at
        created_at_str = tweet.get("created_at", "")
        try:
            published_at = datetime.fromisoformat(
                created_at_str.replace("Z", "+00:00")
            )
        except (ValueError, AttributeError):
            published_at = datetime.now(tz=timezone.utc)

        engagement = EngagementMetrics(
            primary_metric=max(0, like_count),
            comment_count=max(0, reply_count),
            share_count=max(0, rt_count + quote_count),
            view_count=max(0, metrics.get("impression_count", 0)),
            ratio=0.0,
        )

        return RawPostCandidate(
            url=tweet_url,
            title=text[:100],   # Tweet text = title (tweets are inherently hooks)
            platform=Platform.TWITTER,
            engagement_metrics=engagement,
            published_at=published_at,
            author=username,
            body=text,          # Full tweet text as body
            post_id=tweet_id,
            subreddit=None,
            tags=[],
            language=lang,
            is_self_post=True,
        )