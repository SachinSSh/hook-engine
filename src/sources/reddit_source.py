# src/sources/reddit_source.py
# ─────────────────────────────────────────────────────────────────────────────
# Reddit data source using PRAW (Python Reddit API Wrapper).
# Discovers the most viral posts from configured subreddits over the past week.
# Uses OAuth2 client credentials flow — no user login required.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional

import praw
import praw.exceptions
from praw.models import Submission

from config.settings import Platform, get_settings
from src.sources.base_source import (
    BaseSource,
    EngagementMetrics,
    RawPostCandidate,
)
from src.utils.observability import POSTS_CRAWLED_TOTAL, POSTS_FAILED_TOTAL

logger = logging.getLogger("hook_mining.sources.reddit")


class RedditSource(BaseSource):
    """
    Reddit viral post discovery using PRAW.

    Strategy:
    - Queries configured subreddits for "top" posts of the past week
    - Filters by minimum upvote threshold
    - Collects post title + selftext (body) directly from API
      (no additional HTTP crawl needed for text posts)
    - Link posts (is_self=False) return URL only — body filled by Scrapy spider

    Rate limits:
    - Reddit API: 100 requests/minute for OAuth2 apps
    - PRAW handles rate limiting automatically via built-in sleep
    - We stay well under limit by batching subreddit queries
    """

    def __init__(self):
        super().__init__()
        self._praw_client: Optional[praw.Reddit] = None

    @property
    def platform(self) -> Platform:
        return Platform.REDDIT

    # ── PRAW client factory ───────────────────────────────────────────────────

    def _get_praw_client(self) -> praw.Reddit:
        """
        Returns a lazily-initialized PRAW Reddit instance.
        PRAW client is synchronous — we run it in a thread pool executor
        to avoid blocking the event loop.
        """
        if self._praw_client is None:
            self._praw_client = praw.Reddit(
                client_id=self.settings.REDDIT_CLIENT_ID,
                client_secret=self.settings.REDDIT_CLIENT_SECRET,
                user_agent=self.settings.REDDIT_USER_AGENT,
                # Read-only mode: no user auth required for public posts
                ratelimit_seconds=300,   # Wait up to 5 min if rate limited
                timeout=30,
            )
            # Verify read-only mode
            self._praw_client.read_only = True
            logger.info("PRAW Reddit client initialized (read-only)")
        return self._praw_client

    # ── Credential validation ─────────────────────────────────────────────────

    async def validate_credentials(self) -> None:
        """
        Validates Reddit API credentials by attempting to access Reddit's
        API server info endpoint. Raises on any authentication failure.
        """
        if not self.settings.REDDIT_CLIENT_ID:
            raise ValueError(
                "REDDIT_CLIENT_ID is not set. "
                "Register an app at reddit.com/prefs/apps"
            )
        if not self.settings.REDDIT_CLIENT_SECRET:
            raise ValueError(
                "REDDIT_CLIENT_SECRET is not set."
            )
        if not self.settings.REDDIT_USER_AGENT:
            raise ValueError(
                "REDDIT_USER_AGENT is not set. "
                "Reddit requires a descriptive user agent string."
            )

        # Try a lightweight API call to verify credentials work
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                self._test_connection,
            )
        except praw.exceptions.ResponseException as exc:
            raise PermissionError(
                f"Reddit API rejected credentials: {exc}"
            )

    def _test_connection(self) -> None:
        """Synchronous credential test — run in thread pool."""
        client = self._get_praw_client()
        # Accessing .id on any subreddit makes a lightweight API call
        _ = client.subreddit(self.settings.REDDIT_SUBREDDITS[0]).id

    # ── Health check ─────────────────────────────────────────────────────────

    async def health_check(self) -> bool:
        """
        Checks Reddit API availability.
        Returns True if the API responds within timeout.
        """
        try:
            loop = asyncio.get_event_loop()
            await asyncio.wait_for(
                loop.run_in_executor(None, self._test_connection),
                timeout=10.0,
            )
            return True
        except Exception as exc:
            logger.warning(
                "Reddit health check failed",
                extra={"error": str(exc)},
            )
            return False

    # ── Main discovery method ─────────────────────────────────────────────────

    async def discover_viral_posts(
        self,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Discovers viral Reddit posts from configured subreddits.

        Distributes the `limit` evenly across configured subreddits.
        For example, 250 posts across 8 subreddits = ~31 posts per subreddit.

        Posts are sorted by upvotes descending before returning.
        """
        self._log_discovery_start(limit)
        start_time = time.monotonic()

        subreddits     = self.settings.REDDIT_SUBREDDITS
        per_subreddit  = max(10, limit // len(subreddits))
        all_candidates: list[RawPostCandidate] = []

        loop = asyncio.get_event_loop()

        for subreddit_name in subreddits:
            try:
                candidates = await loop.run_in_executor(
                    None,
                    self._fetch_subreddit_top,
                    subreddit_name,
                    per_subreddit,
                )
                all_candidates.extend(candidates)

                logger.debug(
                    "Fetched subreddit top posts",
                    extra={
                        "subreddit": subreddit_name,
                        "count":     len(candidates),
                    },
                )

                # Brief pause between subreddits — be a polite API consumer
                await asyncio.sleep(0.5)

            except praw.exceptions.APIException as exc:
                logger.error(
                    "Reddit API error for subreddit",
                    extra={
                        "subreddit": subreddit_name,
                        "error":     str(exc),
                    },
                )
                POSTS_FAILED_TOTAL.labels(
                    platform=self.platform.value,
                    error_type="api_error",
                ).inc()

            except Exception as exc:
                logger.exception(
                    "Unexpected error fetching subreddit",
                    extra={
                        "subreddit": subreddit_name,
                        "error":     str(exc),
                    },
                )

        # Deduplicate by URL (same post may appear in multi-subreddits via crossposts)
        seen_urls    = set()
        unique_posts = []
        for candidate in all_candidates:
            if candidate.url not in seen_urls:
                seen_urls.add(candidate.url)
                unique_posts.append(candidate)

        # Sort by primary engagement metric descending (most viral first)
        unique_posts.sort(
            key=lambda p: p.engagement_metrics.primary_metric,
            reverse=True,
        )

        # Apply the overall limit
        final_posts = unique_posts[:limit]

        duration = time.monotonic() - start_time
        self._log_discovery_complete(len(final_posts), limit, duration)

        POSTS_CRAWLED_TOTAL.labels(platform=self.platform.value).inc(len(final_posts))

        return final_posts

    # ── Synchronous subreddit fetch (runs in thread pool) ─────────────────────

    def _fetch_subreddit_top(
        self,
        subreddit_name: str,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Fetches top posts from a single subreddit for the past week.
        This is synchronous (PRAW is sync) — always run via run_in_executor.
        """
        client    = self._get_praw_client()
        subreddit = client.subreddit(subreddit_name)
        candidates: list[RawPostCandidate] = []

        # Fetch more than needed to account for min_upvote filtering
        fetch_limit = min(limit * 3, 100)  # Reddit caps at 100 per request

        for submission in subreddit.top(
            time_filter="week",
            limit=fetch_limit,
        ):
            candidate = self._submission_to_candidate(submission, subreddit_name)
            if candidate is not None:
                candidates.append(candidate)
                if len(candidates) >= limit:
                    break

        return candidates

    def _submission_to_candidate(
        self,
        submission: Submission,
        subreddit_name: str,
    ) -> Optional[RawPostCandidate]:
        """
        Converts a PRAW Submission object to a RawPostCandidate.
        Returns None if the post doesn't meet minimum quality thresholds.
        """
        # Filter out low-engagement posts
        if submission.score < self.settings.REDDIT_MIN_UPVOTES:
            return None

        # Filter out deleted/removed posts
        if submission.selftext in ("[deleted]", "[removed]", ""):
            if submission.is_self:
                # Self post with no body — no hook to extract
                return None

        # Filter out posts that are just images/videos with no text
        if not submission.is_self and not submission.title:
            return None

        # Build engagement metrics
        metrics = EngagementMetrics(
            primary_metric=max(0, submission.score),
            comment_count=max(0, submission.num_comments),
            share_count=0,      # Reddit doesn't expose share counts
            view_count=0,       # Not available in standard API
            ratio=submission.upvote_ratio,
        )

        # Determine the canonical URL
        if submission.is_self:
            url = f"https://www.reddit.com{submission.permalink}"
        else:
            url = submission.url  # External URL for link posts

        # For self posts, body is available immediately from the API
        # For link posts, body stays empty — Scrapy will crawl the URL
        body = submission.selftext if submission.is_self else ""

        # Convert UNIX timestamp to aware datetime
        published_at = datetime.fromtimestamp(
            submission.created_utc,
            tz=timezone.utc,
        )

        return RawPostCandidate(
            url=url,
            title=submission.title,
            platform=Platform.REDDIT,
            engagement_metrics=metrics,
            published_at=published_at,
            author=str(submission.author) if submission.author else "[deleted]",
            body=body,
            post_id=submission.id,
            subreddit=subreddit_name,
            tags=[subreddit_name],
            language="en",
            is_self_post=submission.is_self,
        )