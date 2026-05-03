# src/crawler/scrapy_project/hook_miner/spiders/reddit_spider.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy spider for crawling external URLs from Reddit link posts.
#
# Reddit self-posts already have body text from PRAW.
# This spider handles link posts where the URL points to an external
# article/blog that needs to be fetched for hook extraction.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from typing import Any, Generator

import scrapy
from scrapy.http import HtmlResponse, Response

from hook_miner.items import CrawledContentItem

logger = logging.getLogger("hook_mining.crawler.spiders.reddit")


class RedditSpider(scrapy.Spider):
    """
    Crawls external URLs from Reddit link posts.

    Receives URLs that were discovered by RedditSource but have
    is_self_post=False — meaning the post links to an external page.

    The spider fetches the page and extracts the main article content
    using content-area selectors common to blogs and news sites.
    """

    name = "reddit_spider"

    custom_settings = {
        "DOWNLOAD_DELAY": 1.5,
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
                    "subreddit":   target.get("subreddit", ""),
                },
                dont_filter=True,
            )

    def parse(self, response: Response) -> Generator[CrawledContentItem, None, None]:
        if response.status >= 400:
            logger.warning(f"HTTP {response.status} for {response.url[:100]}")
            return

        title = response.css("title::text").get("").strip()

        # Extract article content using common selectors
        body_text = ""
        for selector in ["article", '[role="main"]', ".post-content",
                         ".entry-content", ".article-body", "main"]:
            content = response.css(f"{selector} p::text").getall()
            if content and len(" ".join(content).strip()) > 100:
                body_text = " ".join(t.strip() for t in content if t.strip())
                break

        if not body_text:
            body_text = " ".join(
                t.strip() for t in response.css("p::text").getall() if t.strip()
            )

        if body_text:
            yield CrawledContentItem(
                url=response.url,
                raw_post_id=response.meta.get("raw_post_id", ""),
                title=title,
                body_text=body_text,
                body_html="",
                word_count=len(body_text.split()),
                crawl_status=response.status,
                content_type=response.headers.get("Content-Type", b"").decode("utf-8", errors="ignore"),
                meta={"subreddit": response.meta.get("subreddit", "")},
            )

    def handle_error(self, failure) -> None:
        logger.error(
            "Reddit spider request failed",
            extra={"url": failure.request.url[:100], "error": str(failure.value)[:200]},
        )
