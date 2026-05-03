# src/crawler/scrapy_project/hook_miner/settings.py
# ─────────────────────────────────────────────────────────────────────────────
# Scrapy settings for the Hook Mining Engine spider project.
#
# These settings are used when running spiders via:
#   scrapy crawl content_spider -s LOG_LEVEL=INFO
# Or programmatically via CrawlerProcess in the crawl_task.
#
# Most values are pulled from the central config/settings.py at runtime
# so that environment-specific tuning happens in .env, not here.
# ─────────────────────────────────────────────────────────────────────────────

BOT_NAME = "hook_miner"

SPIDER_MODULES = ["hook_miner.spiders"]
NEWSPIDER_MODULE = "hook_miner.spiders"

# ── Crawl behavior ───────────────────────────────────────────────────────────

# Respect robots.txt by default — override per-spider if needed
ROBOTSTXT_OBEY = True

# Concurrency: requests in flight per domain and total
CONCURRENT_REQUESTS = 32
CONCURRENT_REQUESTS_PER_DOMAIN = 8

# Polite crawling — delay between requests to the same domain
DOWNLOAD_DELAY = 0.5
RANDOMIZE_DOWNLOAD_DELAY = True

# Download timeout (seconds)
DOWNLOAD_TIMEOUT = 30

# Retry configuration
RETRY_ENABLED = True
RETRY_TIMES = 3
RETRY_HTTP_CODES = [500, 502, 503, 504, 408, 429]

# ── HTTP settings ────────────────────────────────────────────────────────────

# Rotate User-Agent to avoid detection
# The actual UA rotation is handled by our custom middleware,
# but we set a sensible default here as a fallback
USER_AGENT = "HookMiningEngine/1.0 (+https://github.com/your-org/hook-mining-engine)"

# Accept compressed responses (saves bandwidth)
COMPRESSION_ENABLED = True

# Default request headers
DEFAULT_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

# ── Middleware ────────────────────────────────────────────────────────────────

DOWNLOADER_MIDDLEWARES = {
    # Disable default UA middleware — we handle it ourselves
    "scrapy.downloadermiddlewares.useragent.UserAgentMiddleware": None,
    # Custom UA rotation middleware
    "hook_miner.middlewares.RotateUserAgentMiddleware": 400,
    # Custom retry middleware with exponential backoff
    "hook_miner.middlewares.ExponentialBackoffRetryMiddleware": 550,
}

SPIDER_MIDDLEWARES = {
    # Depth limit: don't follow links beyond depth 1
    # (we only want the target URL content, not the whole site)
    "scrapy.spidermiddlewares.depth.DepthMiddleware": 100,
}

# ── Item pipeline ────────────────────────────────────────────────────────────

ITEM_PIPELINES = {
    "hook_miner.pipelines.CleanTextPipeline": 100,
    "hook_miner.pipelines.ValidateContentPipeline": 200,
    "hook_miner.pipelines.StoreContentPipeline": 300,
}

# ── Depth limit ──────────────────────────────────────────────────────────────
# We only crawl the target URL — never follow outbound links
DEPTH_LIMIT = 1

# ── AutoThrottle ─────────────────────────────────────────────────────────────
# Dynamically adjusts download delay based on server response times
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 1.0
AUTOTHROTTLE_MAX_DELAY = 10.0
AUTOTHROTTLE_TARGET_CONCURRENCY = 4.0
AUTOTHROTTLE_DEBUG = False

# ── Caching ──────────────────────────────────────────────────────────────────
# HTTP cache for development (reduces repeated requests during testing)
HTTPCACHE_ENABLED = False
HTTPCACHE_EXPIRATION_SECS = 3600
HTTPCACHE_DIR = "httpcache"
HTTPCACHE_IGNORE_HTTP_CODES = [403, 429, 500, 502, 503]
HTTPCACHE_STORAGE = "scrapy.extensions.httpcache.FilesystemCacheStorage"

# ── Logging ──────────────────────────────────────────────────────────────────
LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"

# ── Feed exports (disabled — we use custom pipelines) ────────────────────────
FEEDS = {}

# ── Telnet console (disabled in production) ──────────────────────────────────
TELNETCONSOLE_ENABLED = False

# ── DNS resolver ─────────────────────────────────────────────────────────────
DNS_RESOLVER = "scrapy.resolver.CachingThreadedResolver"

# Set settings whose default value is deprecated to a future-proof value
REQUEST_FINGERPRINTER_IMPLEMENTATION = "2.7"
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"
FEED_EXPORT_ENCODING = "utf-8"
