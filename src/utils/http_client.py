# src/utils/http_client.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared async HTTP client for the Hook Mining Engine.
# Used by: all source managers, LinkedIn API, Twitter API, any external HTTP call.
# Built on httpx with retry logic, timeouts, and connection pooling.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

import httpx
from httpx import AsyncClient, HTTPStatusError, Request, Response

from config.settings import get_settings

logger = logging.getLogger("hook_mining.crawler")

# ── User-Agent pool ───────────────────────────────────────────────────────────
# Rotated across requests to reduce bot detection fingerprinting.
# These are real browser user agents — not spoofed identities.

_USER_AGENTS: list[str] = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",

    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_3_1) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.3.1 Safari/605.1.15",

    "Mozilla/5.0 (X11; Linux x86_64; rv:123.0) Gecko/20100101 Firefox/123.0",

    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",

    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) "
    "Gecko/20100101 Firefox/122.0",
]


def get_random_user_agent() -> str:
    return random.choice(_USER_AGENTS)


# ── Retry configuration ───────────────────────────────────────────────────────

class RetryConfig:
    """Controls retry behavior for failed HTTP requests."""
    MAX_RETRIES: int         = 3
    BASE_BACKOFF: float      = 1.0    # seconds
    MAX_BACKOFF: float       = 30.0   # seconds
    JITTER_FACTOR: float     = 0.1    # ±10% jitter on backoff
    RETRYABLE_STATUS_CODES: set[int] = {429, 500, 502, 503, 504}


def _compute_backoff(attempt: int) -> float:
    """
    Exponential backoff with jitter.
    attempt=0 → ~1s, attempt=1 → ~2s, attempt=2 → ~4s (+ jitter)
    """
    backoff = min(
        RetryConfig.BASE_BACKOFF * (2 ** attempt),
        RetryConfig.MAX_BACKOFF,
    )
    jitter = backoff * RetryConfig.JITTER_FACTOR * random.uniform(-1, 1)
    return max(0.1, backoff + jitter)


# ── Event hooks ───────────────────────────────────────────────────────────────

def _log_request(request: Request) -> None:
    logger.debug(
        "HTTP request",
        extra={
            "method": request.method,
            "url":    str(request.url),
        },
    )


def _log_response(response: Response) -> None:
    logger.debug(
        "HTTP response",
        extra={
            "status_code": response.status_code,
            "url":         str(response.url),
            "elapsed_ms":  response.elapsed.total_seconds() * 1000
                           if response.elapsed else None,
        },
    )


# ── Client factory ────────────────────────────────────────────────────────────

def build_http_client(
    base_url: str            = "",
    headers: dict[str, str]  = None,
    timeout: float           = None,
    follow_redirects: bool   = True,
) -> AsyncClient:
    """
    Build a configured httpx AsyncClient.

    Args:
        base_url:         Optional base URL prefix for all requests.
        headers:          Additional headers merged with defaults.
        timeout:          Request timeout in seconds (overrides settings default).
        follow_redirects: Whether to follow HTTP 301/302 redirects.

    Returns:
        Configured httpx.AsyncClient — caller is responsible for closing it.
    """
    settings = get_settings()

    default_headers = {
        "User-Agent":      get_random_user_agent(),
        "Accept":          "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection":      "keep-alive",
    }

    if headers:
        default_headers.update(headers)

    return AsyncClient(
        base_url=base_url,
        headers=default_headers,
        timeout=httpx.Timeout(
            connect=10.0,
            read=timeout or settings.CRAWL_REQUEST_TIMEOUT,
            write=10.0,
            pool=5.0,
        ),
        limits=httpx.Limits(
            max_connections=settings.HTTP_MAX_CONNECTIONS,
            max_keepalive_connections=settings.HTTP_MAX_KEEPALIVE,
            keepalive_expiry=30.0,
        ),
        follow_redirects=follow_redirects,
        http2=True,                 # Prefer HTTP/2 where available
        event_hooks={
            "request":  [_log_request],
            "response": [_log_response],
        },
    )


# ── Retry-aware GET wrapper ───────────────────────────────────────────────────

async def http_get_with_retry(
    url: str,
    client: AsyncClient,
    params: dict[str, Any]  = None,
    headers: dict[str, str] = None,
    expected_status: int    = 200,
) -> Response:
    """
    Perform a GET request with automatic retry on transient failures.

    Retries on:
    - Network errors (connection refused, timeout, DNS failure)
    - HTTP 429 (rate limited) — with Retry-After header respect
    - HTTP 5xx (server errors)

    Does NOT retry on:
    - HTTP 4xx (except 429) — client errors should not be retried
    - Successful responses

    Args:
        url:             Full URL to request.
        client:          An active httpx.AsyncClient instance.
        params:          Query parameters dict.
        headers:         Additional per-request headers.
        expected_status: Raise an error if final response is not this status code.

    Returns:
        httpx.Response

    Raises:
        httpx.HTTPStatusError: if response status doesn't match expected_status
                                after all retries.
        httpx.RequestError:    on network-level failure after all retries.
    """
    last_exception: Exception | None = None

    for attempt in range(RetryConfig.MAX_RETRIES + 1):
        try:
            response = await client.get(
                url,
                params=params,
                headers=headers or {},
            )

            # Handle rate limiting: respect Retry-After header
            if response.status_code == 429:
                retry_after = float(response.headers.get("Retry-After", 60))
                logger.warning(
                    "Rate limited (429). Waiting before retry.",
                    extra={
                        "url":         url,
                        "retry_after": retry_after,
                        "attempt":     attempt,
                    },
                )
                await asyncio.sleep(retry_after)
                continue

            # Retry on 5xx server errors
            if response.status_code in RetryConfig.RETRYABLE_STATUS_CODES:
                backoff = _compute_backoff(attempt)
                logger.warning(
                    "Retryable HTTP error",
                    extra={
                        "status_code": response.status_code,
                        "url":         url,
                        "attempt":     attempt,
                        "backoff_s":   backoff,
                    },
                )
                await asyncio.sleep(backoff)
                last_exception = HTTPStatusError(
                    message=f"HTTP {response.status_code}",
                    request=response.request,
                    response=response,
                )
                continue

            # Validate expected status
            if response.status_code != expected_status:
                response.raise_for_status()

            return response

        except httpx.TimeoutException as exc:
            backoff = _compute_backoff(attempt)
            logger.warning(
                "HTTP request timed out",
                extra={"url": url, "attempt": attempt, "backoff_s": backoff},
            )
            last_exception = exc
            if attempt < RetryConfig.MAX_RETRIES:
                await asyncio.sleep(backoff)

        except httpx.ConnectError as exc:
            backoff = _compute_backoff(attempt)
            logger.warning(
                "HTTP connection error",
                extra={"url": url, "attempt": attempt, "error": str(exc)},
            )
            last_exception = exc
            if attempt < RetryConfig.MAX_RETRIES:
                await asyncio.sleep(backoff)

        except httpx.RequestError as exc:
            logger.error(
                "Unretryable HTTP request error",
                extra={"url": url, "error": str(exc)},
            )
            raise

    logger.error(
        "HTTP request failed after all retries",
        extra={"url": url, "max_retries": RetryConfig.MAX_RETRIES},
    )
    raise last_exception or RuntimeError(f"HTTP GET failed for URL: {url}")