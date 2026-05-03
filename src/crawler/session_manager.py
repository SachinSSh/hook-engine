# src/crawler/session_manager.py
# ─────────────────────────────────────────────────────────────────────────────
# Session pool manager for the Hook Mining Engine crawler.
#
# A "session" represents a simulated user with:
# - A unique User-Agent string
# - A consistent set of HTTP headers (Accept, Accept-Language, etc.)
# - Optional proxy assignment
# - Cookie jar (for sites that track session state)
# - Health tracking (marks sessions as degraded after repeated failures)
#
# The SessionPool rotates sessions across requests to:
# 1. Avoid bot detection based on repeated User-Agent fingerprints
# 2. Distribute requests across proxies (if configured)
# 3. Isolate failed sessions so they don't contaminate healthy ones
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
from uuid import uuid4

logger = logging.getLogger("hook_mining.crawler")


# ── Session status ────────────────────────────────────────────────────────────

class SessionStatus(str, Enum):
    HEALTHY   = "healthy"    # Session is working normally
    DEGRADED  = "degraded"   # Session is experiencing some failures
    BLOCKED   = "blocked"    # Session appears to be blocked by target site
    RETIRED   = "retired"    # Session has been permanently removed from pool


# ── Browser profiles ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class BrowserProfile:
    """
    A browser fingerprint profile.
    Multiple sessions can share a profile type but will have unique cookies/state.
    """
    name:           str
    user_agent:     str
    accept_language: str
    accept:         str
    platform:       str    # navigator.platform equivalent
    sec_ch_ua:      str    # Chrome brand hint


_BROWSER_PROFILES: list[BrowserProfile] = [
    BrowserProfile(
        name="chrome_windows",
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
        accept_language="en-US,en;q=0.9",
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        platform="Win32",
        sec_ch_ua='"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
    ),
    BrowserProfile(
        name="chrome_mac",
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/121.0.0.0 Safari/537.36"
        ),
        accept_language="en-US,en;q=0.9",
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        platform="MacIntel",
        sec_ch_ua='"Chromium";v="121", "Not(A:Brand";v="24", "Google Chrome";v="121"',
    ),
    BrowserProfile(
        name="firefox_linux",
        user_agent=(
            "Mozilla/5.0 (X11; Linux x86_64; rv:123.0) "
            "Gecko/20100101 Firefox/123.0"
        ),
        accept_language="en-US,en;q=0.5",
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        platform="Linux x86_64",
        sec_ch_ua="",   # Firefox doesn't send Sec-CH-UA
    ),
    BrowserProfile(
        name="safari_mac",
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_3_1) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Version/17.3.1 Safari/605.1.15"
        ),
        accept_language="en-US,en;q=0.9",
        accept="text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        platform="MacIntel",
        sec_ch_ua="",   # Safari doesn't send Sec-CH-UA
    ),
]


# ── Session dataclass ─────────────────────────────────────────────────────────

@dataclass
class CrawlerSession:
    """
    Represents a single crawler session (simulated browser instance).

    Tracks health metrics to identify and retire degraded sessions.
    """
    session_id:       str            = field(default_factory=lambda: str(uuid4())[:8])
    profile:          BrowserProfile = field(default_factory=lambda: random.choice(_BROWSER_PROFILES))
    proxy:            Optional[str]  = None
    status:           SessionStatus  = SessionStatus.HEALTHY
    created_at:       float          = field(default_factory=time.monotonic)
    last_used_at:     float          = field(default_factory=time.monotonic)

    # Health tracking
    total_requests:    int   = 0
    successful_requests: int = 0
    failed_requests:   int   = 0
    consecutive_fails: int   = 0

    # Thresholds for status transitions
    _DEGRADED_THRESHOLD:     int   = 3    # 3 consecutive fails → degraded
    _BLOCKED_THRESHOLD:      int   = 8    # 8 consecutive fails → blocked
    _MAX_REQUESTS:           int   = 500  # Retire session after 500 requests (rotation)
    _MAX_AGE_HOURS:          float = 6.0  # Retire session after 6 hours

    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 1.0
        return self.successful_requests / self.total_requests

    @property
    def age_hours(self) -> float:
        return (time.monotonic() - self.created_at) / 3600

    @property
    def should_retire(self) -> bool:
        """Returns True if this session should be removed from the pool."""
        return (
            self.status == SessionStatus.BLOCKED
            or self.total_requests >= self._MAX_REQUESTS
            or self.age_hours >= self._MAX_AGE_HOURS
        )

    def record_success(self) -> None:
        """Record a successful request — resets failure counter."""
        self.total_requests      += 1
        self.successful_requests += 1
        self.consecutive_fails    = 0
        self.last_used_at         = time.monotonic()

        # Recover from degraded status on success
        if self.status == SessionStatus.DEGRADED:
            self.status = SessionStatus.HEALTHY

    def record_failure(self, is_block_signal: bool = False) -> None:
        """
        Record a failed request.
        Updates session status based on failure thresholds.

        Args:
            is_block_signal: True if the failure looks like an IP/session block
                             (e.g., 403 with CAPTCHA, specific block page detected)
        """
        self.total_requests   += 1
        self.failed_requests  += 1
        self.consecutive_fails += 1
        self.last_used_at      = time.monotonic()

        if is_block_signal or self.consecutive_fails >= self._BLOCKED_THRESHOLD:
            self.status = SessionStatus.BLOCKED
            logger.warning(
                "Session appears blocked — retiring",
                extra={
                    "session_id":       self.session_id,
                    "profile":          self.profile.name,
                    "consecutive_fails": self.consecutive_fails,
                },
            )
        elif self.consecutive_fails >= self._DEGRADED_THRESHOLD:
            self.status = SessionStatus.DEGRADED

    def get_headers(self) -> dict[str, str]:
        """
        Returns the full HTTP headers for this session.
        Headers are consistent across requests from the same session
        (consistent fingerprint = looks like a real browser).
        """
        headers = {
            "User-Agent":       self.profile.user_agent,
            "Accept":           self.profile.accept,
            "Accept-Language":  self.profile.accept_language,
            "Accept-Encoding":  "gzip, deflate, br",
            "Connection":       "keep-alive",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest":   "document",
            "Sec-Fetch-Mode":   "navigate",
            "Sec-Fetch-Site":   "none",
            "Sec-Fetch-User":   "?1",
        }

        if self.profile.sec_ch_ua:
            headers["Sec-CH-UA"]          = self.profile.sec_ch_ua
            headers["Sec-CH-UA-Mobile"]   = "?0"
            headers["Sec-CH-UA-Platform"] = f'"{self.profile.platform}"'

        return headers


# ── Session pool ──────────────────────────────────────────────────────────────

class SessionPool:
    """
    Manages a pool of CrawlerSessions and handles rotation.

    Provides:
    - get_session(url): returns the best available session for a URL
    - release_session(session, success): updates session health after use
    - automatic retirement of blocked/expired sessions
    - automatic creation of replacement sessions

    Target pool size is maintained at all times.
    """

    def __init__(
        self,
        pool_size:    int               = 10,
        proxy_list:   list[str]         = None,
    ):
        self.target_pool_size = pool_size
        self.proxy_list       = proxy_list or []
        self._sessions:       list[CrawlerSession] = []
        self._initialized:    bool = False

        self._initialize_pool()

    def _initialize_pool(self) -> None:
        """Create the initial pool of sessions."""
        for _ in range(self.target_pool_size):
            self._sessions.append(self._create_session())
        self._initialized = True
        logger.info(
            "Session pool initialized",
            extra={
                "pool_size":    len(self._sessions),
                "proxy_count":  len(self.proxy_list),
            },
        )

    def _create_session(self) -> CrawlerSession:
        """
        Create a new CrawlerSession with a random browser profile.
        Assigns a proxy if proxy_list is configured (round-robin assignment).
        """
        proxy = None
        if self.proxy_list:
            # Assign proxies round-robin based on current pool size
            proxy_index = len(self._sessions) % len(self.proxy_list)
            proxy = self.proxy_list[proxy_index]

        session = CrawlerSession(
            profile=random.choice(_BROWSER_PROFILES),
            proxy=proxy,
        )

        logger.debug(
            "Created new crawler session",
            extra={
                "session_id": session.session_id,
                "profile":    session.profile.name,
                "proxy":      proxy or "none",
            },
        )
        return session

    def get_session(self, url: str = "") -> CrawlerSession:
        """
        Returns the best available session from the pool.

        Selection strategy:
        1. Filter out retired/blocked sessions → clean them from pool
        2. Prefer HEALTHY sessions over DEGRADED
        3. Among eligible sessions, pick the least recently used
           (distributes load evenly)

        If pool is running low, creates replacement sessions proactively.
        """
        # Clean up sessions that should be retired
        self._cleanup_retired_sessions()

        # Ensure pool stays at target size
        while len(self._sessions) < self.target_pool_size:
            self._sessions.append(self._create_session())

        # Separate healthy and degraded sessions
        healthy_sessions  = [
            s for s in self._sessions
            if s.status == SessionStatus.HEALTHY
        ]
        degraded_sessions = [
            s for s in self._sessions
            if s.status == SessionStatus.DEGRADED
        ]

        # Pick from healthy first, fall back to degraded
        candidates = healthy_sessions or degraded_sessions

        if not candidates:
            logger.warning(
                "All sessions are blocked/retired — creating emergency session"
            )
            emergency_session = self._create_session()
            self._sessions.append(emergency_session)
            return emergency_session

        # Least-recently-used selection
        selected = min(candidates, key=lambda s: s.last_used_at)
        return selected

    def release_session(
        self,
        session: CrawlerSession,
        success: bool,
        is_block_signal: bool = False,
    ) -> None:
        """
        Update session health after a request completes.

        Args:
            session:         The session that was used.
            success:         True if request succeeded, False if it failed.
            is_block_signal: True if the failure looks like a block/ban.
        """
        if success:
            session.record_success()
        else:
            session.record_failure(is_block_signal=is_block_signal)

    def _cleanup_retired_sessions(self) -> None:
        """Remove sessions that should no longer be used."""
        before_count   = len(self._sessions)
        self._sessions = [s for s in self._sessions if not s.should_retire]
        retired_count  = before_count - len(self._sessions)

        if retired_count > 0:
            logger.info(
                "Retired sessions removed from pool",
                extra={"retired": retired_count, "remaining": len(self._sessions)},
            )

    def get_pool_stats(self) -> dict:
        """Returns current pool health statistics for monitoring."""
        status_counts = {status.value: 0 for status in SessionStatus}
        for session in self._sessions:
            status_counts[session.status.value] += 1

        return {
            "total_sessions":   len(self._sessions),
            "target_pool_size": self.target_pool_size,
            "status_breakdown": status_counts,
            "proxy_enabled":    bool(self.proxy_list),
            "avg_success_rate": (
                sum(s.success_rate for s in self._sessions) / len(self._sessions)
                if self._sessions else 0.0
            ),
        }


# ── Module-level singleton ────────────────────────────────────────────────────

_session_pool: Optional[SessionPool] = None


def get_session_pool(
    pool_size:  int       = 10,
    proxy_list: list[str] = None,
) -> SessionPool:
    """
    Returns the module-level SessionPool singleton.
    Creates the pool on first call with provided configuration.
    """
    global _session_pool
    if _session_pool is None:
        _session_pool = SessionPool(
            pool_size=pool_size,
            proxy_list=proxy_list or [],
        )
    return _session_pool