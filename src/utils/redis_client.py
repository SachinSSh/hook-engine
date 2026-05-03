# src/utils/redis_client.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared async Redis client for the Hook Mining Engine.
# Used by: dedup bloom filter, Celery broker, result cache, rate limiter.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
from redis.asyncio import Redis
from redis.asyncio.connection import ConnectionPool
from redis.exceptions import ConnectionError, RedisError, TimeoutError

from config.settings import get_settings

logger = logging.getLogger("hook_mining.pipeline")

# ── Module-level singletons ───────────────────────────────────────────────────

_redis_pool: ConnectionPool | None = None
_redis_client: Redis | None = None


# ── Pool factory ─────────────────────────────────────────────────────────────

def _build_pool() -> ConnectionPool:
    """
    Build a Redis connection pool.

    pool_size controls the maximum number of simultaneous Redis connections.
    decode_responses=False is intentional — we handle encoding explicitly
    where needed (bloom filter uses raw bytes, cache uses strings).
    """
    settings = get_settings()

    pool = aioredis.ConnectionPool.from_url(
        str(settings.REDIS_URL),
        max_connections=settings.REDIS_POOL_SIZE,
        socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        socket_connect_timeout=5.0,
        retry_on_timeout=True,
        health_check_interval=30,    # Ping idle connections every 30s
        decode_responses=False,       # Raw bytes — explicit decode where needed
    )

    logger.info(
        "Redis connection pool created",
        extra={"pool_size": settings.REDIS_POOL_SIZE},
    )

    return pool


# ── Client accessor ───────────────────────────────────────────────────────────

def get_redis_client() -> Redis:
    """
    Returns the module-level Redis client.
    Creates the pool and client on first call.

    Thread-safe: lru_cache is not used here because Redis pools
    are process-level singletons managed manually.
    """
    global _redis_pool, _redis_client

    if _redis_client is None:
        _redis_pool   = _build_pool()
        _redis_client = aioredis.Redis(connection_pool=_redis_pool)

    return _redis_client


# ── Namespaced key helpers ────────────────────────────────────────────────────
# All Redis keys use namespaced prefixes to prevent collision between subsystems.

class RedisKeys:
    """
    Centralized Redis key namespace definitions.
    ALL Redis key strings in this project come from here — never hardcoded.
    """

    # Bloom filter: tracks seen post URLs (deduplication)
    BLOOM_FILTER_CRAWL    = "hme:bloom:crawl"

    # Weekly crawl run lock: prevents duplicate crawl runs
    CRAWL_LOCK_PREFIX     = "hme:lock:crawl:{platform}:{week}"

    # Rate limiter: token bucket per domain
    RATE_LIMIT_PREFIX     = "hme:ratelimit:{domain}"

    # Classification result cache: avoid re-classifying the same hook text
    CLASSIFIER_CACHE      = "hme:cache:classify:{hook_hash}"

    # Embedding cache: avoid re-embedding the same hook text
    EMBEDDING_CACHE       = "hme:cache:embed:{hook_hash}"

    # Trend computation lock: only one trend job at a time
    TREND_LOCK            = "hme:lock:trend:{week}"

    # API result cache: short-lived cache for frequent API queries
    API_CACHE_PREFIX      = "hme:api:{endpoint_hash}"

    @staticmethod
    def crawl_lock(platform: str, week: str) -> str:
        return f"hme:lock:crawl:{platform}:{week}"

    @staticmethod
    def rate_limit(domain: str) -> str:
        return f"hme:ratelimit:{domain}"

    @staticmethod
    def classifier_cache(hook_hash: str) -> str:
        return f"hme:cache:classify:{hook_hash}"

    @staticmethod
    def embedding_cache(hook_hash: str) -> str:
        return f"hme:cache:embed:{hook_hash}"

    @staticmethod
    def api_cache(endpoint_hash: str) -> str:
        return f"hme:api:{endpoint_hash}"


# ── Cache helpers ─────────────────────────────────────────────────────────────

async def cache_set(
    key: str,
    value: str,
    ttl_seconds: int = 3600,
) -> bool:
    """
    Set a string value in Redis with TTL.
    Returns True on success, False on error (never raises — callers can proceed).
    """
    client = get_redis_client()
    try:
        await client.setex(name=key, time=ttl_seconds, value=value)
        return True
    except RedisError as exc:
        logger.warning(
            "Redis cache_set failed",
            extra={"key": key, "error": str(exc)},
        )
        return False


async def cache_get(key: str) -> str | None:
    """
    Get a string value from Redis.
    Returns None if key doesn't exist or on error.
    Never raises — cache misses are always gracefully handled.
    """
    client = get_redis_client()
    try:
        value = await client.get(key)
        return value.decode("utf-8") if value is not None else None
    except RedisError as exc:
        logger.warning(
            "Redis cache_get failed",
            extra={"key": key, "error": str(exc)},
        )
        return None


async def cache_delete(key: str) -> bool:
    """Delete a key from Redis. Returns True if deleted, False otherwise."""
    client = get_redis_client()
    try:
        deleted = await client.delete(key)
        return bool(deleted)
    except RedisError as exc:
        logger.warning(
            "Redis cache_delete failed",
            extra={"key": key, "error": str(exc)},
        )
        return False


# ── Distributed lock ──────────────────────────────────────────────────────────

@asynccontextmanager
async def distributed_lock(
    lock_key: str,
    ttl_seconds: int = 3600,
    retry_attempts: int = 3,
):
    """
    Async context manager for a Redis-based distributed lock.
    Uses SET NX EX (atomic set-if-not-exists with TTL).

    Used by:
    - Crawl tasks: prevents two workers crawling same source simultaneously
    - Trend tasks: prevents duplicate trend computation

    Usage:
        async with distributed_lock(RedisKeys.crawl_lock("reddit", "2025-W18")):
            await run_reddit_crawl()

    Raises:
        RuntimeError: if lock cannot be acquired after retry_attempts
    """
    client = get_redis_client()
    acquired = False

    for attempt in range(retry_attempts):
        try:
            acquired = await client.set(
                name=lock_key,
                value="locked",
                ex=ttl_seconds,
                nx=True,        # Only set if NOT EXISTS
            )
            if acquired:
                logger.info(
                    "Distributed lock acquired",
                    extra={"lock_key": lock_key},
                )
                break
        except RedisError as exc:
            logger.warning(
                "Failed to acquire distributed lock",
                extra={"lock_key": lock_key, "attempt": attempt, "error": str(exc)},
            )

    if not acquired:
        raise RuntimeError(
            f"Could not acquire distributed lock '{lock_key}' "
            f"after {retry_attempts} attempts. "
            f"Another process may be running."
        )

    try:
        yield
    finally:
        if acquired:
            try:
                await client.delete(lock_key)
                logger.info(
                    "Distributed lock released",
                    extra={"lock_key": lock_key},
                )
            except RedisError as exc:
                logger.error(
                    "Failed to release distributed lock",
                    extra={"lock_key": lock_key, "error": str(exc)},
                )


# ── Health check ──────────────────────────────────────────────────────────────

async def check_redis_health() -> dict[str, str]:
    """
    Validates Redis connectivity via PING.
    Used by the /health endpoint.
    """
    client = get_redis_client()
    try:
        pong = await client.ping()
        return {"status": "ok" if pong else "error"}
    except (ConnectionError, TimeoutError, RedisError) as exc:
        logger.error("Redis health check failed", extra={"error": str(exc)})
        return {"status": "error", "detail": str(exc)}


# ── Teardown ──────────────────────────────────────────────────────────────────

async def close_redis_connections() -> None:
    """
    Gracefully closes Redis connection pool.
    Called during application shutdown.
    """
    global _redis_client, _redis_pool
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
        _redis_pool   = None
        logger.info("Redis connection pool closed.")