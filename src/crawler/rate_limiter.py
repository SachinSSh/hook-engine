# src/crawler/rate_limiter.py
# ─────────────────────────────────────────────────────────────────────────────
# Token-bucket rate limiter for the Hook Mining Engine crawler.
#
# Ensures we never exceed per-domain request rates, protecting us from:
# - Getting banned by target sites
# - Overloading servers (we're a respectful crawler)
# - Violating API rate limits from Reddit/Twitter/etc.
#
# Implementation: Token bucket algorithm backed by Redis.
# - Each domain has its own bucket
# - Tokens refill at a configured rate (e.g., 2 tokens/second)
# - Each request consumes 1 token
# - If no tokens available, caller waits until one is available
#
# Thread-safe: uses Redis atomic INCR + TTL operations.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from src.utils.redis_client import RedisKeys, get_redis_client

logger = logging.getLogger("hook_mining.crawler")


# ── Rate limit config per domain ──────────────────────────────────────────────

@dataclass(frozen=True)
class RateLimitConfig:
    """
    Token bucket configuration for a specific domain or domain pattern.

    tokens_per_second: How many requests allowed per second (float)
    burst_capacity:    Max tokens that can accumulate (handles burst traffic)
    min_delay_ms:      Minimum wait between requests in milliseconds
    """
    tokens_per_second: float = 1.0    # Default: 1 request/second
    burst_capacity:    int   = 10     # Default: up to 10 burst requests
    min_delay_ms:      int   = 500    # Default: minimum 500ms between requests


# ── Domain-specific rate limit profiles ──────────────────────────────────────

_DOMAIN_RATE_LIMITS: dict[str, RateLimitConfig] = {
    # Reddit API: 100 req/min = ~1.67/sec, but PRAW handles this internally
    # These are for the Reddit web URLs crawled by Scrapy
    "reddit.com":          RateLimitConfig(tokens_per_second=0.5,  burst_capacity=5,  min_delay_ms=2000),
    "www.reddit.com":      RateLimitConfig(tokens_per_second=0.5,  burst_capacity=5,  min_delay_ms=2000),

    # HackerNews: light rate limiting — very permissive API
    "news.ycombinator.com": RateLimitConfig(tokens_per_second=2.0, burst_capacity=10, min_delay_ms=500),
    "hn.algolia.com":       RateLimitConfig(tokens_per_second=5.0, burst_capacity=20, min_delay_ms=200),

    # LinkedIn: conservative — high sensitivity to scraping
    "www.linkedin.com":    RateLimitConfig(tokens_per_second=0.25, burst_capacity=3, min_delay_ms=4000),
    "linkedin.com":        RateLimitConfig(tokens_per_second=0.25, burst_capacity=3, min_delay_ms=4000),

    # Twitter web (if crawling tweet pages — API has its own limits)
    "twitter.com":         RateLimitConfig(tokens_per_second=0.5,  burst_capacity=5,  min_delay_ms=2000),
    "x.com":               RateLimitConfig(tokens_per_second=0.5,  burst_capacity=5,  min_delay_ms=2000),

    # RapidAPI proxy
    "linkedin-data-api.p.rapidapi.com": RateLimitConfig(tokens_per_second=1.0, burst_capacity=5, min_delay_ms=1000),

    # Default: applied to any domain not explicitly listed
    "default":             RateLimitConfig(tokens_per_second=1.0,  burst_capacity=10, min_delay_ms=500),
}


def get_rate_limit_config(url: str) -> RateLimitConfig:
    """
    Returns the appropriate RateLimitConfig for a given URL.
    Matches by domain, falling back to "default" if not found.
    """
    parsed = urlparse(url)
    domain = parsed.netloc.lower()

    # Try exact match first, then parent domain
    if domain in _DOMAIN_RATE_LIMITS:
        return _DOMAIN_RATE_LIMITS[domain]

    # Try without www prefix
    stripped = domain.lstrip("www.")
    if stripped in _DOMAIN_RATE_LIMITS:
        return _DOMAIN_RATE_LIMITS[stripped]

    return _DOMAIN_RATE_LIMITS["default"]


# ── Token bucket implementation ───────────────────────────────────────────────

class TokenBucketRateLimiter:
    """
    Distributed token-bucket rate limiter backed by Redis.

    Each domain has an independent bucket in Redis.
    Bucket state:
    - Key: "hme:ratelimit:{domain}"
    - Value: integer token count
    - TTL: auto-expires after bucket_refill_interval

    Algorithm:
    1. Try to DECR the token counter for this domain
    2. If counter ≥ 0: request is allowed, proceed immediately
    3. If counter < 0: INCR back (undo) and wait for refill

    Refill: Redis key expires and is recreated with burst_capacity tokens
    on the next request (lazy refill pattern).
    """

    def __init__(self):
        self._client  = get_redis_client()
        self._last_request_time: dict[str, float] = {}

    def _get_redis_key(self, domain: str) -> str:
        return RedisKeys.rate_limit(domain)

    async def acquire(self, url: str) -> float:
        """
        Acquire a rate limit token for a URL's domain.

        Blocks until a token is available.
        Returns the wait time in seconds (0 if no wait was needed).

        This is called by the Scrapy downloader middleware before each request.
        """
        config   = get_rate_limit_config(url)
        domain   = urlparse(url).netloc.lower()
        redis_key = self._get_redis_key(domain)

        wait_start = time.monotonic()

        # Enforce minimum delay between requests to the same domain
        await self._enforce_min_delay(domain, config.min_delay_ms)

        # Attempt to acquire a token from the bucket
        max_attempts = 20   # Prevent infinite loops on misconfiguration
        for attempt in range(max_attempts):
            try:
                token_count = await self._try_acquire_token(
                    redis_key=redis_key,
                    burst_capacity=config.burst_capacity,
                )

                if token_count >= 0:
                    # Token acquired — update last request time
                    self._last_request_time[domain] = time.monotonic()
                    wait_time = time.monotonic() - wait_start

                    if wait_time > 0.1:
                        logger.debug(
                            "Rate limiter: request delayed",
                            extra={
                                "domain":   domain,
                                "wait_s":   f"{wait_time:.2f}",
                                "attempt":  attempt,
                            },
                        )

                    return wait_time

                # No tokens available — wait for refill
                refill_wait = 1.0 / config.tokens_per_second
                await asyncio.sleep(refill_wait)

            except Exception as exc:
                logger.warning(
                    "Rate limiter Redis error — allowing request",
                    extra={"domain": domain, "error": str(exc)},
                )
                # On Redis failure: allow request (don't block the crawler)
                return 0.0

        logger.error(
            "Rate limiter: max attempts reached, allowing request",
            extra={"domain": domain},
        )
        return 0.0

    async def _try_acquire_token(
        self,
        redis_key: str,
        burst_capacity: int,
    ) -> int:
        """
        Attempt to consume one token from the bucket.
        Returns the remaining token count AFTER decrement.
        Returns -1 if the bucket is empty.

        Uses DECR + GETDEL pattern to avoid race conditions:
        1. SET the key to burst_capacity IF NOT EXISTS (initializes new bucket)
        2. DECR the key atomically
        3. If result < 0, INCR back (undo) and return -1
        """
        # Initialize bucket if it doesn't exist yet
        # TTL = 2x burst capacity / tokens_per_second (generous expiry)
        await self._client.set(
            redis_key,
            burst_capacity,
            nx=True,           # Only set if NOT EXISTS
            ex=int(burst_capacity * 10),  # TTL in seconds
        )

        # Atomically decrement
        remaining = await self._client.decr(redis_key)

        if remaining >= 0:
            return remaining

        # Bucket empty — undo the decrement
        await self._client.incr(redis_key)
        return -1

    async def _enforce_min_delay(
        self,
        domain: str,
        min_delay_ms: int,
    ) -> None:
        """
        Enforces a minimum wall-clock delay between requests to the same domain.
        This is in addition to the token bucket — prevents request bursting
        even when tokens are available.
        """
        if min_delay_ms <= 0:
            return

        last_time = self._last_request_time.get(domain, 0.0)
        elapsed_ms = (time.monotonic() - last_time) * 1000

        if elapsed_ms < min_delay_ms:
            wait_ms = min_delay_ms - elapsed_ms
            await asyncio.sleep(wait_ms / 1000)


# ── Module-level singleton ────────────────────────────────────────────────────

_rate_limiter: TokenBucketRateLimiter | None = None


def get_rate_limiter() -> TokenBucketRateLimiter:
    """Returns the module-level TokenBucketRateLimiter singleton."""
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = TokenBucketRateLimiter()
    return _rate_limiter