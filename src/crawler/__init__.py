# src/crawler/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Crawler package for the Hook Mining Engine.
#
# Provides URL deduplication via Redis-backed bloom filter and
# Scrapy-based web crawling for external link posts.
#
# Key modules:
#   dedup_filter     — BloomFilter for URL fingerprint deduplication
#   scrapy_project/  — Scrapy spiders for crawling external post URLs
# ─────────────────────────────────────────────────────────────────────────────

from src.crawler.dedup_filter import BloomFilter, get_dedup_filter

__all__ = [
    "BloomFilter",
    "get_dedup_filter",
]
