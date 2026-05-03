# src/sources/base_source.py
# ─────────────────────────────────────────────────────────────────────────────
# Abstract base class that all source managers must implement.
# Defines the contract: every source discovers viral posts the same way —
# returns a list of RawPostCandidate dataclasses. The crawl engine
# doesn't care whether it's Reddit, HackerNews, or LinkedIn.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from config.settings import Platform, get_settings

logger = logging.getLogger("hook_mining.sources")


# ── Engagement metrics (platform-agnostic) ────────────────────────────────────

@dataclass(frozen=True, slots=True)
class EngagementMetrics:
    """
    Normalized engagement data from any platform.
    Platform-specific fields that don't apply are set to 0.

    Field mapping by platform:
    ┌────────────────┬────────────────┬──────────────┬──────────────┐
    │                │ Reddit         │ LinkedIn     │ HackerNews   │
    ├────────────────┼────────────────┼──────────────┼──────────────┤
    │ primary_metric │ upvotes        │ reactions    │ points       │
    │ comment_count  │ num_comments   │ comments     │ num_comments │
    │ share_count    │ 0 (no shares)  │ reposts      │ 0            │
    │ view_count     │ 0              │ impressions  │ 0            │
    └────────────────┴────────────────┴──────────────┴──────────────┘
    """
    primary_metric: int    = 0    # Core engagement signal (upvotes / likes / points)
    comment_count:  int    = 0    # Replies / comments
    share_count:    int    = 0    # Reposts / shares / crossPosts
    view_count:     int    = 0    # Impressions / views (when available)
    ratio:          float  = 0.0  # Platform-specific ratio (Reddit upvote ratio, etc.)

    def total_engagement(self) -> int:
        """Sum of all available engagement signals."""
        return self.primary_metric + self.comment_count + self.share_count

    def to_dict(self) -> dict:
        return {
            "primary_metric": self.primary_metric,
            "comment_count":  self.comment_count,
            "share_count":    self.share_count,
            "view_count":     self.view_count,
            "ratio":          self.ratio,
        }


# ── Raw post candidate ────────────────────────────────────────────────────────

@dataclass(slots=True)
class RawPostCandidate:
    """
    A viral post discovered by a source manager, before crawling.

    This is the output of BaseSource.discover_viral_posts().
    It contains enough metadata to:
    1. Decide whether to crawl the URL (dedup check)
    2. Compute an initial virality score
    3. Pass to Scrapy for full body extraction

    Note: 'body' may be empty here — it gets filled by the Scrapy spider
    after fetching the full page. Some sources (Reddit, HN) return the
    body directly in their API response; others (LinkedIn) require crawling.
    """
    url:                str
    title:              str
    platform:           Platform
    engagement_metrics: EngagementMetrics
    published_at:       datetime
    author:             str              = ""
    body:               str              = ""   # May be populated by API or left for crawler
    post_id:            str              = ""   # Platform-native ID (Reddit post ID, HN item ID)
    subreddit:          Optional[str]    = None # Reddit-specific
    tags:               list[str]        = field(default_factory=list)
    language:           str              = "en"
    is_self_post:       bool             = True  # Text post vs link post

    def __post_init__(self):
        # Validate required fields
        if not self.url:
            raise ValueError("RawPostCandidate.url cannot be empty")
        if not self.title:
            raise ValueError("RawPostCandidate.title cannot be empty")
        if not isinstance(self.platform, Platform):
            raise TypeError(f"platform must be a Platform enum, got {type(self.platform)}")

    @property
    def has_body(self) -> bool:
        return bool(self.body and self.body.strip())

    def to_dict(self) -> dict:
        return {
            "url":                self.url,
            "title":              self.title,
            "platform":           self.platform.value,
            "engagement_metrics": self.engagement_metrics.to_dict(),
            "published_at":       self.published_at.isoformat(),
            "author":             self.author,
            "body":               self.body,
            "post_id":            self.post_id,
            "subreddit":          self.subreddit,
            "tags":               self.tags,
            "language":           self.language,
            "is_self_post":       self.is_self_post,
        }


# ── Source discovery result ───────────────────────────────────────────────────

@dataclass
class SourceDiscoveryResult:
    """
    The complete result of one source's discovery run.
    Wraps the list of candidates with metadata about the run itself.
    """
    platform:        Platform
    candidates:      list[RawPostCandidate]
    requested_limit: int
    duration_seconds: float
    errors:          list[str]  = field(default_factory=list)

    @property
    def success_count(self) -> int:
        return len(self.candidates)

    @property
    def had_errors(self) -> bool:
        return len(self.errors) > 0

    @property
    def fulfillment_rate(self) -> float:
        """What fraction of the requested limit was actually discovered."""
        if self.requested_limit == 0:
            return 0.0
        return min(1.0, self.success_count / self.requested_limit)


# ── Abstract base class ───────────────────────────────────────────────────────

class BaseSource(ABC):
    """
    Abstract base class for all Hook Mining Engine data sources.

    Every platform (Reddit, HackerNews, LinkedIn, Twitter) implements this.
    The crawl pipeline only calls discover_viral_posts() — it doesn't
    care which platform it's talking to.

    Subclass responsibilities:
    1. Implement discover_viral_posts() — returns list[RawPostCandidate]
    2. Implement validate_credentials() — raises if API keys are missing/invalid
    3. Implement health_check() — returns True if API is reachable

    All authentication, API-specific logic, and rate limiting lives
    in the subclass, NOT in the pipeline.
    """

    def __init__(self):
        self.settings = get_settings()
        self.logger   = logging.getLogger(
            f"hook_mining.sources.{self.platform.value}"
        )
        self._initialized = False

    @property
    @abstractmethod
    def platform(self) -> Platform:
        """
        The platform this source discovers posts from.
        Must return a Platform enum value.
        """
        ...

    @abstractmethod
    async def discover_viral_posts(
        self,
        limit: int,
    ) -> list[RawPostCandidate]:
        """
        Discover the most viral posts from this platform.

        This is the primary method called by the pipeline.
        Must return up to `limit` RawPostCandidate objects.
        Must NOT raise on partial failures — return what was successfully
        discovered and log errors internally.

        Args:
            limit: Maximum number of posts to discover. The source
                   should make a best-effort to reach this count but
                   is not required to hit it exactly.

        Returns:
            List of RawPostCandidate objects, sorted by virality
            (most viral first) where possible.
        """
        ...

    @abstractmethod
    async def validate_credentials(self) -> None:
        """
        Validate that API credentials for this source are configured
        and working. Called once at startup.

        Raises:
            ValueError: If credentials are missing from settings.
            PermissionError: If credentials are present but API rejects them.
            ConnectionError: If the API is unreachable.
        """
        ...

    @abstractmethod
    async def health_check(self) -> bool:
        """
        Check whether this source's API is currently reachable.
        Used by the /health endpoint and by the pipeline before starting a crawl.

        Returns:
            True if the API is reachable and responsive.
            False if the API is down or returning errors.
        """
        ...

    # ── Shared helpers available to all subclasses ────────────────────────────

    def _is_enabled(self) -> bool:
        """Returns True if this platform is in the PLATFORMS_ENABLED setting."""
        return self.platform.value in self.settings.PLATFORMS_ENABLED

    def _get_post_limit(self) -> int:
        """
        Returns the configured post limit for this platform.
        Falls back to WEEKLY_TARGET_POST_COUNT / number_of_platforms.
        """
        limits = {
            Platform.REDDIT:     self.settings.REDDIT_POST_LIMIT,
            Platform.HACKERNEWS: self.settings.HACKERNEWS_POST_LIMIT,
            Platform.LINKEDIN:   self.settings.LINKEDIN_POST_LIMIT,
            Platform.TWITTER:    self.settings.TWITTER_POST_LIMIT,
        }
        return limits.get(self.platform, 250)

    def _log_discovery_start(self, limit: int) -> None:
        self.logger.info(
            "Starting viral post discovery",
            extra={"platform": self.platform.value, "requested_limit": limit},
        )

    def _log_discovery_complete(
        self,
        found: int,
        limit: int,
        duration: float,
    ) -> None:
        self.logger.info(
            "Viral post discovery complete",
            extra={
                "platform":         self.platform.value,
                "found":            found,
                "requested_limit":  limit,
                "fulfillment_rate": f"{(found/limit)*100:.1f}%" if limit else "0%",
                "duration_s":       f"{duration:.2f}",
            },
        )

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} platform={self.platform.value}>"