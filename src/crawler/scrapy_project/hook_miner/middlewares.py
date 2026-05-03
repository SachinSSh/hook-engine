# src/crawler/scrapy_project/hook_miner/middlewares.py
# ─────────────────────────────────────────────────────────────────────────────
# Custom Scrapy downloader middlewares for the Hook Mining Engine.
#
# Middlewares:
#   RotateUserAgentMiddleware          — Rotates User-Agent per request
#   ExponentialBackoffRetryMiddleware  — Retries with exponential backoff
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import random
import time
from typing import Optional

from scrapy import signals
from scrapy.downloadermiddlewares.retry import RetryMiddleware
from scrapy.http import Request, Response
from scrapy.utils.response import response_status_message

logger = logging.getLogger("hook_mining.crawler.middlewares")

# ── User-Agent pool ──────────────────────────────────────────────────────────
# Diverse set of real browser User-Agents to rotate through.
# Reduces the chance of being blocked by sites that fingerprint UAs.

_USER_AGENTS: list[str] = [
    # Chrome (Windows)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    # Chrome (Mac)
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    # Firefox (Windows)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    # Firefox (Mac)
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:121.0) Gecko/20100101 Firefox/121.0",
    # Safari (Mac)
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    # Edge (Windows)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Edg/120.0.0.0",
    # Chrome (Linux)
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
]


class RotateUserAgentMiddleware:
    """
    Rotates User-Agent header on every outgoing request.

    Picks a random UA from the pool. This prevents sites from
    fingerprinting us by a single static User-Agent string.

    Enabled in settings.py at priority 400 (before download handlers).
    """

    @classmethod
    def from_crawler(cls, crawler):
        middleware = cls()
        crawler.signals.connect(middleware.spider_opened, signal=signals.spider_opened)
        return middleware

    def spider_opened(self, spider):
        logger.info(
            "RotateUserAgentMiddleware enabled",
            extra={"ua_pool_size": len(_USER_AGENTS)},
        )

    def process_request(self, request: Request, spider) -> None:
        """Assign a random User-Agent to each request."""
        request.headers["User-Agent"] = random.choice(_USER_AGENTS)


class ExponentialBackoffRetryMiddleware(RetryMiddleware):
    """
    Extends Scrapy's built-in RetryMiddleware with exponential backoff.

    Standard RetryMiddleware retries immediately — this adds a delay:
      Attempt 1: immediate
      Attempt 2: 2 seconds
      Attempt 3: 4 seconds
      Attempt 4: 8 seconds (if configured)

    This is critical for respecting rate limits (429 responses)
    and avoiding aggressive retry floods on overloaded servers.
    """

    def __init__(self, settings):
        super().__init__(settings)
        self.base_delay: float = settings.getfloat("RETRY_BACKOFF_BASE", 2.0)
        self.max_delay:  float = settings.getfloat("RETRY_BACKOFF_MAX", 30.0)

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler.settings)

    def _retry(
        self,
        request: Request,
        reason: str,
        spider,
    ) -> Optional[Request]:
        """Override to add exponential backoff delay before retry."""
        retry_req = super()._retry(request, reason, spider)

        if retry_req is not None:
            # Calculate retry count from meta
            retry_count = request.meta.get("retry_times", 0)
            delay = min(
                self.base_delay ** retry_count,
                self.max_delay,
            )
            # Add jitter to prevent thundering herd
            delay += random.uniform(0, delay * 0.3)

            retry_req.meta["download_delay"] = delay

            logger.info(
                "Retrying with exponential backoff",
                extra={
                    "url":         request.url[:100],
                    "retry_count": retry_count + 1,
                    "delay_secs":  f"{delay:.1f}",
                    "reason":      str(reason)[:200],
                },
            )

        return retry_req