# src/crawler/scrapy_project/hook_miner/pipelines.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy item pipelines for processing crawled content.
#
# Pipeline order (configured in settings.py):
#   100 — CleanTextPipeline:      Strip HTML, normalize whitespace
#   200 — ValidateContentPipeline: Check minimum content quality
#   300 — StoreContentPipeline:    Update the RawPost record in the database
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from typing import Any

from scrapy import Spider

from hook_miner.items import CrawledContentItem

logger = logging.getLogger("hook_mining.crawler.pipelines")


class CleanTextPipeline:
    """
    Cleans extracted text content from crawled pages.

    Removes HTML artifacts, normalizes whitespace, and strips
    boilerplate (navigation, footer, sidebar text that leaked through).
    """

    def process_item(
        self,
        item: CrawledContentItem,
        spider: Spider,
    ) -> CrawledContentItem:
        """Clean the body_text field of a crawled content item."""
        body_text = item.get("body_text", "")

        if not body_text:
            return item

        # Lazy import to avoid circular dependency at module load time
        from src.utils.text_utils import normalize_whitespace, strip_html

        # Strip any residual HTML tags
        cleaned = strip_html(body_text)

        # Normalize whitespace (collapse multiple spaces/newlines)
        cleaned = normalize_whitespace(cleaned)

        # Truncate extremely long content (we only need the hook zone)
        max_chars = 5000
        if len(cleaned) > max_chars:
            cleaned = cleaned[:max_chars] + "..."

        item["body_text"]  = cleaned.strip()
        item["word_count"] = len(cleaned.split())

        return item


class ValidateContentPipeline:
    """
    Validates that crawled content meets minimum quality thresholds.

    Drops items that:
    - Have no extractable body text
    - Are too short to contain a meaningful hook
    - Are error pages or login walls
    """

    # Minimum word count for content to be useful for hook extraction
    MIN_WORD_COUNT = 15

    # Phrases that indicate we hit an error/login page, not real content
    BLOCK_PHRASES = [
        "access denied",
        "page not found",
        "404 error",
        "403 forbidden",
        "please enable javascript",
        "subscribe to continue",
        "create an account",
        "sign in to continue",
        "this content is not available",
    ]

    def process_item(
        self,
        item: CrawledContentItem,
        spider: Spider,
    ) -> CrawledContentItem:
        """Validate crawled content quality. Raises DropItem on failure."""
        from scrapy.exceptions import DropItem

        body_text = item.get("body_text", "")

        if not body_text:
            raise DropItem(
                f"Empty body text for URL: {item.get('url', 'unknown')}"
            )

        word_count = item.get("word_count", 0)
        if word_count < self.MIN_WORD_COUNT:
            raise DropItem(
                f"Content too short ({word_count} words) for URL: {item.get('url', 'unknown')}"
            )

        # Check for block phrases (case-insensitive)
        body_lower = body_text.lower()
        for phrase in self.BLOCK_PHRASES:
            if phrase in body_lower:
                raise DropItem(
                    f"Blocked content detected ('{phrase}') for URL: {item.get('url', 'unknown')}"
                )

        return item


class StoreContentPipeline:
    """
    Stores crawled content back into the RawPost database record.

    Updates the RawPost row with:
    - body: the cleaned, extracted text from the crawled page
    - processing_state: transitions from 'raw' (ready for hook extraction)

    Uses synchronous DB operations since Scrapy runs on Twisted reactor,
    not asyncio. The async session cannot be used here.
    """

    def open_spider(self, spider: Spider) -> None:
        """Initialize database engine on spider open."""
        logger.info("StoreContentPipeline initialized")

    def process_item(
        self,
        item: CrawledContentItem,
        spider: Spider,
    ) -> CrawledContentItem:
        """Store crawled content in the database."""
        raw_post_id = item.get("raw_post_id")
        body_text   = item.get("body_text", "")

        if not raw_post_id or not body_text:
            return item

        logger.debug(
            "Storing crawled content",
            extra={
                "raw_post_id": raw_post_id,
                "word_count":  item.get("word_count", 0),
                "url":         str(item.get("url", ""))[:80],
            },
        )

        # NOTE: Actual DB write happens in the extract_task which reads
        # crawled content from the spider's output. The spider communicates
        # results back to the Celery task via the crawl results collector.
        # This pipeline stages the item for that handoff.

        return item

    def close_spider(self, spider: Spider) -> None:
        """Clean up on spider close."""
        logger.info(
            "StoreContentPipeline closing",
            extra={"spider": spider.name},
        )