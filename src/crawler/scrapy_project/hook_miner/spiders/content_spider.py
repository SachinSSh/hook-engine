# src/crawler/scrapy_project/hook_miner/spiders/content_spider.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy spider for crawling external link post URLs.
#
# This spider is invoked by the crawl_task when a RawPostCandidate
# is a link post (is_self_post=False) — meaning the API returned a URL
# but no body text. The spider fetches the page and extracts the main
# article content for hook extraction.
#
# The spider receives a list of (url, raw_post_id) pairs to crawl.
# For each URL, it extracts the page's main content using a combination
# of heuristics (readability-style extraction).
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from typing import Any, Generator

import scrapy
from scrapy.http import HtmlResponse, Request, Response

from hook_miner.items import CrawledContentItem

logger = logging.getLogger("hook_mining.crawler.spiders.content")


class ContentSpider(scrapy.Spider):
    """
    Crawls external URLs to extract article/page body text.

    Usage (programmatic):
        from scrapy.crawler import CrawlerProcess
        process = CrawlerProcess(settings)
        process.crawl(ContentSpider, urls=[
            {"url": "https://example.com/article", "raw_post_id": "uuid-here"},
        ])
        process.start()

    The spider:
    1. Makes an HTTP GET request to each URL
    2. Extracts the main content using CSS/XPath selectors
    3. Falls back to <body> text if no article element is found
    4. Yields a CrawledContentItem for the pipeline
    """

    name = "content_spider"

    # Custom settings for this spider
    custom_settings = {
        "DOWNLOAD_DELAY": 1.0,           # Be extra polite for external sites
        "CONCURRENT_REQUESTS": 16,        # Moderate concurrency
        "DEPTH_LIMIT": 1,                 # Never follow links
        "DOWNLOAD_TIMEOUT": 30,
    }

    def __init__(
        self,
        urls: list[dict[str, str]] | None = None,
        *args: Any,
        **kwargs: Any,
    ):
        """
        Initialize with a list of URL targets.

        Args:
            urls: List of dicts, each with:
                  - url: The URL to crawl
                  - raw_post_id: UUID of the RawPost record
        """
        super().__init__(*args, **kwargs)
        self.target_urls = urls or []

    def start_requests(self) -> Generator[Request, None, None]:
        """Generate initial requests from the provided URL list."""
        for target in self.target_urls:
            url         = target.get("url", "")
            raw_post_id = target.get("raw_post_id", "")

            if not url:
                continue

            yield scrapy.Request(
                url=url,
                callback=self.parse,
                errback=self.handle_error,
                meta={
                    "raw_post_id": raw_post_id,
                    "dont_redirect": False,
                    "handle_httpstatus_list": [403, 404, 410, 429, 500],
                },
                dont_filter=True,   # Allow revisiting URLs across crawl runs
            )

    def parse(self, response: Response) -> Generator[CrawledContentItem, None, None]:
        """
        Extract main content from the crawled page.

        Strategy (in priority order):
        1. <article> element (standard for blogs, news sites)
        2. [role="main"] element
        3. .post-content, .entry-content, .article-body (common CMS classes)
        4. <main> element
        5. Fall back to <body> with nav/header/footer stripped
        """
        raw_post_id = response.meta.get("raw_post_id", "")

        # Skip non-HTML responses
        content_type = response.headers.get("Content-Type", b"").decode("utf-8", errors="ignore")
        if "text/html" not in content_type and not isinstance(response, HtmlResponse):
            logger.info(
                "Skipping non-HTML response",
                extra={"url": response.url[:100], "content_type": content_type},
            )
            return

        # Skip error responses
        if response.status >= 400:
            logger.warning(
                "HTTP error response",
                extra={
                    "url":    response.url[:100],
                    "status": response.status,
                },
            )
            return

        # Extract page title
        title = response.css("title::text").get("").strip()
        if not title:
            title = response.css("h1::text").get("").strip()

        # Try content extraction strategies in priority order
        body_text = self._extract_article_content(response)

        if body_text:
            yield CrawledContentItem(
                url=response.url,
                raw_post_id=raw_post_id,
                title=title,
                body_text=body_text,
                body_html="",
                word_count=len(body_text.split()),
                crawl_status=response.status,
                content_type=content_type,
                meta={
                    "og_title":       response.css('meta[property="og:title"]::attr(content)').get(""),
                    "og_description": response.css('meta[property="og:description"]::attr(content)').get(""),
                    "meta_description": response.css('meta[name="description"]::attr(content)').get(""),
                },
            )

    def _extract_article_content(self, response: Response) -> str:
        """
        Try multiple strategies to extract the main page content.
        Returns cleaned text or empty string if no content found.
        """
        # Strategy 1: <article> tag
        content = response.css("article *::text").getall()
        if content and len(" ".join(content).strip()) > 100:
            return " ".join(t.strip() for t in content if t.strip())

        # Strategy 2: [role="main"]
        content = response.css('[role="main"] *::text').getall()
        if content and len(" ".join(content).strip()) > 100:
            return " ".join(t.strip() for t in content if t.strip())

        # Strategy 3: Common CMS content classes
        selectors = [
            ".post-content", ".entry-content", ".article-body",
            ".article-content", ".story-body", ".post-body",
            "#content", ".content", ".main-content",
        ]
        for selector in selectors:
            content = response.css(f"{selector} *::text").getall()
            if content and len(" ".join(content).strip()) > 100:
                return " ".join(t.strip() for t in content if t.strip())

        # Strategy 4: <main> tag
        content = response.css("main *::text").getall()
        if content and len(" ".join(content).strip()) > 100:
            return " ".join(t.strip() for t in content if t.strip())

        # Strategy 5: Fall back to body minus boilerplate
        # Remove nav, header, footer, sidebar, then get remaining text
        body = response.css("body")
        if body:
            # Get all paragraph text as a last resort
            paragraphs = response.css("p::text").getall()
            if paragraphs:
                return " ".join(t.strip() for t in paragraphs if t.strip())

        return ""

    def handle_error(self, failure) -> None:
        """Log request failures."""
        request = failure.request
        logger.error(
            "Crawl request failed",
            extra={
                "url":         request.url[:100],
                "raw_post_id": request.meta.get("raw_post_id", ""),
                "error":       str(failure.value)[:200],
            },
        )
