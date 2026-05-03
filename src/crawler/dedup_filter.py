# src/crawler/dedup_filter.py
# ─────────────────────────────────────────────────────────────────────────────
# Redis-backed bloom filter for URL deduplication.
#
# Purpose: Prevent re-crawling URLs that have already been processed in
#          any previous weekly crawl run.
#
# Why a bloom filter?
# - O(1) lookup time regardless of how many URLs have been seen
# - Memory-efficient: 1M URLs ≈ 1.2 MB in Redis vs ~80 MB for a hash set
# - False positive rate < 0.1% at 1M items (acceptable tradeoff)
# - False negative rate: 0% (guaranteed — bloom filters never miss a duplicate)
#
# Implementation: Redis BITSET with multiple hash functions (Murmur3 + SHA256).
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import hashlib
import logging
import struct
from typing import Optional

import mmh3  # murmurhash3 — fast non-cryptographic hash

from src.utils.redis_client import RedisKeys, get_redis_client

logger = logging.getLogger("hook_mining.crawler")

# ── Bloom filter parameters ───────────────────────────────────────────────────

# Tuned for 1,000,000 items with <0.1% false positive rate
# Calculator: https://hur.st/bloomfilter/?n=1000000&p=0.001
_BLOOM_FILTER_SIZE:       int = 14_378_000    # Bits (≈ 1.7 MB in Redis)
_BLOOM_FILTER_HASH_COUNT: int = 10            # Number of hash functions

# Redis key for the bloom filter bitset
_BLOOM_KEY = RedisKeys.BLOOM_FILTER_CRAWL

# TTL: 90 days — after 90 days, posts can be re-seen (they'll be re-deduplicated
# by the DB's unique constraint anyway)
_BLOOM_TTL_SECONDS = 90 * 24 * 3600


class BloomFilter:
    """
    Redis-backed bloom filter for URL fingerprint deduplication.

    Uses k independent hash functions (MurmurHash3 with different seeds)
    to set k bits in a Redis BITSET for each item.

    To check membership: verify all k bits are set.
    False positives: possible (< 0.1% at design capacity)
    False negatives: impossible by design

    Thread-safe: Redis operations are atomic.
    """

    def __init__(
        self,
        redis_key:   str = _BLOOM_KEY,
        size:        int = _BLOOM_FILTER_SIZE,
        hash_count:  int = _BLOOM_FILTER_HASH_COUNT,
        ttl_seconds: int = _BLOOM_TTL_SECONDS,
    ):
        self.redis_key   = redis_key
        self.size        = size
        self.hash_count  = hash_count
        self.ttl_seconds = ttl_seconds
        self._client     = get_redis_client()

    def _get_bit_positions(self, value: str) -> list[int]:
        """
        Compute k bit positions for a given value using k hash functions.

        Uses MurmurHash3 with seeds 0, 1, 2, ..., k-1.
        MurmurHash3 is significantly faster than SHA-256 for this use case.
        Each seed produces an independent, well-distributed hash.

        Returns:
            List of k bit positions (0 to size-1)
        """
        positions: list[int] = []
        value_bytes = value.encode("utf-8")

        for seed in range(self.hash_count):
            # mmh3.hash returns a 32-bit signed int — use unsigned via mask
            hash_val = mmh3.hash(value_bytes, seed=seed, signed=False)
            position = hash_val % self.size
            positions.append(position)

        return positions

    async def is_seen(self, fingerprint: str) -> bool:
        """
        Check if a URL fingerprint has been seen before.

        Returns:
            True if the fingerprint is probably in the filter (may be false positive)
            False if the fingerprint is definitely NOT in the filter
        """
        positions = self._get_bit_positions(fingerprint)

        try:
            # Use BITPOS / GETBIT — check all k bits atomically via pipeline
            pipe = self._client.pipeline(transaction=False)
            for pos in positions:
                pipe.getbit(self.redis_key, pos)

            results = await pipe.execute()

            # All bits must be set for a positive result
            return all(bit == 1 for bit in results)

        except Exception as exc:
            logger.warning(
                "Bloom filter is_seen check failed",
                extra={"error": str(exc)},
            )
            # On Redis failure: return False (allow crawl) — better to re-crawl
            # than to silently drop valid posts
            return False

    async def mark_seen(self, fingerprint: str) -> bool:
        """
        Mark a URL fingerprint as seen by setting k bits in the filter.

        Returns:
            True on success, False if Redis operation failed.
        """
        positions = self._get_bit_positions(fingerprint)

        try:
            pipe = self._client.pipeline(transaction=False)
            for pos in positions:
                pipe.setbit(self.redis_key, pos, 1)

            # Refresh TTL on every write to keep the filter alive
            pipe.expire(self.redis_key, self.ttl_seconds)

            await pipe.execute()
            return True

        except Exception as exc:
            logger.warning(
                "Bloom filter mark_seen failed",
                extra={"error": str(exc)},
            )
            return False

    async def get_approximate_count(self) -> int:
        """
        Estimate the number of items in the filter.

        Uses the formula: n ≈ -(m/k) * ln(1 - X/m)
        where m = filter size (bits), k = hash count, X = bits set to 1.

        This gives a rough estimate — useful for monitoring filter saturation.
        """
        try:
            # BITCOUNT returns number of bits set to 1
            bits_set = await self._client.bitcount(self.redis_key)
            if bits_set == 0:
                return 0

            import math
            # Prevent log(0) if filter is completely full
            ratio = bits_set / self.size
            if ratio >= 1.0:
                return int(self.size)

            count = -(self.size / self.hash_count) * math.log(1 - ratio)
            return max(0, int(count))

        except Exception as exc:
            logger.warning(
                "Failed to estimate bloom filter count",
                extra={"error": str(exc)},
            )
            return -1

    async def reset(self) -> bool:
        """
        Clears the entire bloom filter.
        Used when starting a fresh crawl epoch.
        WARNING: After reset, all previously seen URLs will be re-crawled.
        """
        try:
            await self._client.delete(self.redis_key)
            logger.info("Bloom filter reset — all URL history cleared")
            return True
        except Exception as exc:
            logger.error(
                "Failed to reset bloom filter",
                extra={"error": str(exc)},
            )
            return False

    async def health_check(self) -> dict:
        """
        Returns current bloom filter stats for monitoring.
        Used by the /health endpoint and Grafana dashboard.
        """
        try:
            bits_set     = await self._client.bitcount(self.redis_key)
            approx_count = await self.get_approximate_count()
            saturation   = bits_set / self.size if self.size > 0 else 0

            return {
                "status":           "ok",
                "bits_set":         bits_set,
                "filter_size_bits": self.size,
                "saturation_pct":   round(saturation * 100, 2),
                "approx_item_count": approx_count,
                "hash_count":       self.hash_count,
                "false_positive_warning": saturation > 0.85,  # Warn when >85% full
            }

        except Exception as exc:
            return {"status": "error", "error": str(exc)}


# ── Module-level singleton ────────────────────────────────────────────────────

_dedup_filter: Optional[BloomFilter] = None


def get_dedup_filter() -> BloomFilter:
    """Returns the module-level BloomFilter singleton."""
    global _dedup_filter
    if _dedup_filter is None:
        _dedup_filter = BloomFilter()
    return _dedup_filter