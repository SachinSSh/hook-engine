# src/crawler/scrapy_project/hook_miner/spiders/hackernews_spider.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy spider for crawling external URLs from HackerNews link posts.
#
# Most HN posts are link posts (pointing to articles, blogs, papers).
# The HackerNewsSource returns URLs — this spider fetches the actual
# page content for hook extraction.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from typing import Any, Generator

import scrapy
from scrapy.http import Response

from hook_miner.items import CrawledContentItem

logger = logging.getLogger("hook_mining.crawler.spiders.hackernews")


class HackerNewsSpider(scrapy.Spider):
    """
    Crawls external URLs from HackerNews link posts.

    HN posts often link to blog posts, research papers, and technical
    articles. This spider extracts the main text content.
    """

    name = "hackernews_spider"

    custom_settings = {
        "DOWNLOAD_DELAY": 2.0,            # Be extra polite — HN links go to small blogs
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
                    "hn_id":       target.get("hn_id", ""),
                },
                dont_filter=True,
            )

    def parse(self, response: Response) -> Generator[CrawledContentItem, None, None]:
        if response.status >= 400:
            logger.warning(f"HTTP {response.status} for {response.url[:100]}")
            return

        title = response.css("title::text").get("").strip()
        if not title:
            title = response.css("h1::text").get("").strip()

        # HN links often go to blogs — try common selectors
        body_text = ""
        for selector in ["article", '[role="main"]', ".post-content",
                         ".entry-content", ".post", ".content", "main"]:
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
                meta={"hn_id": response.meta.get("hn_id", "")},
            )

    def handle_error(self, failure) -> None:
        logger.error(
            "HackerNews spider request failed",
            extra={"url": failure.request.url[:100], "error": str(failure.value)[:200]},
        )
