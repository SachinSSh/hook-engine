# src/crawler/scrapy_project/hook_miner/spiders/generic_url_spider.py
# ─────────────────────────────────────────────────────────────────────────────
# Generic URL spider for crawling arbitrary external URLs.
#
# Used as a fallback spider when no platform-specific spider is available.
# Handles any URL that needs content extraction for the pipeline.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from typing import Any, Generator

import scrapy
from scrapy.http import Response

from hook_miner.items import CrawledContentItem

logger = logging.getLogger("hook_mining.crawler.spiders.generic")


class GenericUrlSpider(scrapy.Spider):
    """
    Generic spider that crawls any URL to extract body text.

    This spider is the fallback when no platform-specific spider
    is registered for a given URL domain. It uses a broad set
    of content extraction heuristics.
    """

    name = "generic_url_spider"

    custom_settings = {
        "DOWNLOAD_DELAY": 2.0,
        "CONCURRENT_REQUESTS": 8,
        "DEPTH_LIMIT": 1,
        "DOWNLOAD_TIMEOUT": 30,
        "ROBOTSTXT_OBEY": True,
    }

    def __init__(
        self,
        urls: list[dict[str, str]] | None = None,
        *args: Any,
        **kwargs: Any,
    ):
        super().__init__(*args, **kwargs)
        self.target_urls = urls or []

    def start_requests(self) -> Generator[scrapy.Request, None, None]:
        for target in self.target_urls:
            url = target.get("url", "")
            if not url:
                continue
            yield scrapy.Request(
                url=url,
                callback=self.parse,
                errback=self.handle_error,
                meta={
                    "raw_post_id": target.get("raw_post_id", ""),
                },
                dont_filter=True,
            )

    def parse(self, response: Response) -> Generator[CrawledContentItem, None, None]:
        if response.status >= 400:
            logger.warning(f"HTTP {response.status} for {response.url[:100]}")
            return

        content_type = response.headers.get(
            "Content-Type", b""
        ).decode("utf-8", errors="ignore")

        if "text/html" not in content_type:
            logger.debug(f"Skipping non-HTML: {content_type} for {response.url[:80]}")
            return

        title = response.css("title::text").get("").strip()
        if not title:
            title = response.css("h1::text").get("").strip()

        # Broad content extraction strategy
        body_text = self._extract_content(response)

        if body_text and len(body_text.split()) >= 15:
            yield CrawledContentItem(
                url=response.url,
                raw_post_id=response.meta.get("raw_post_id", ""),
                title=title,
                body_text=body_text,
                body_html="",
                word_count=len(body_text.split()),
                crawl_status=response.status,
                content_type=content_type,
                meta={
                    "og_title": response.css(
                        'meta[property="og:title"]::attr(content)'
                    ).get(""),
                    "og_description": response.css(
                        'meta[property="og:description"]::attr(content)'
                    ).get(""),
                },
            )

    def _extract_content(self, response: Response) -> str:
        """Extract main text content using multiple strategies."""
        selectors = [
            "article p::text",
            '[role="main"] p::text',
            ".post-content p::text",
            ".entry-content p::text",
            ".article-body p::text",
            ".article-content p::text",
            "main p::text",
            "#content p::text",
            ".content p::text",
        ]

        for selector in selectors:
            content = response.css(selector).getall()
            if content and len(" ".join(content).strip()) > 100:
                return " ".join(t.strip() for t in content if t.strip())

        # Fallback: all <p> tags
        content = response.css("p::text").getall()
        if content:
            return " ".join(t.strip() for t in content if t.strip())

        return ""

    def handle_error(self, failure) -> None:
        logger.error(
            "Generic spider request failed",
            extra={
                "url":   failure.request.url[:100],
                "error": str(failure.value)[:200],
            },
        )
