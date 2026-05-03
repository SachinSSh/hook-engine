# src/crawler/scrapy_project/hook_miner/items.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy item definitions for crawled content.
#
# Items flow through the pipeline:
#   Spider → CleanTextPipeline → ValidateContentPipeline → StoreContentPipeline
# ─────────────────────────────────────────────────────────────────────────────

import scrapy


class CrawledContentItem(scrapy.Item):
    """
    Represents the extracted content from a crawled external URL.

    This is used for link posts (Reddit external links, HN external URLs)
    where the post body isn't available from the API and must be crawled.

    Fields:
        url:             The crawled URL (canonical)
        raw_post_id:     UUID of the RawPost record this content belongs to
        title:           Page title extracted from <title> or <h1>
        body_text:       Extracted article/page body text (cleaned)
        body_html:       Raw HTML of the content area (for re-processing)
        word_count:      Word count of extracted body_text
        crawl_status:    HTTP status code of the crawl response
        content_type:    Response Content-Type header
        meta:            Additional metadata (og:tags, description, etc.)
    """
    url           = scrapy.Field()
    raw_post_id   = scrapy.Field()
    title         = scrapy.Field()
    body_text     = scrapy.Field()
    body_html     = scrapy.Field()
    word_count    = scrapy.Field()
    crawl_status  = scrapy.Field()
    content_type  = scrapy.Field()
    meta          = scrapy.Field()