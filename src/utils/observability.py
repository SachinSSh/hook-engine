# src/utils/observability.py
# ─────────────────────────────────────────────────────────────────────────────
# Prometheus metrics registry for the Hook Mining Engine.
# All metrics in this project are registered here — never create metrics
# in individual modules to avoid duplicate registration errors.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from threading import Lock

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    Info,
    Summary,
    start_http_server,
)

from config.settings import get_settings

logger = logging.getLogger("hook_mining.pipeline")

# ── Custom registry (avoids conflicts with default global registry) ────────────
REGISTRY = CollectorRegistry(auto_describe=True)
_server_started = False
_server_lock    = Lock()


# ─────────────────────────────────────────────────────────────────────────────
# ── CRAWLER METRICS ──────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

POSTS_CRAWLED_TOTAL = Counter(
    name="hme_posts_crawled_total",
    documentation="Total number of raw posts successfully crawled.",
    labelnames=["platform"],
    registry=REGISTRY,
)

POSTS_SKIPPED_DEDUP_TOTAL = Counter(
    name="hme_posts_skipped_dedup_total",
    documentation="Posts skipped by deduplication bloom filter (already seen).",
    labelnames=["platform"],
    registry=REGISTRY,
)

POSTS_FAILED_TOTAL = Counter(
    name="hme_posts_failed_total",
    documentation="Posts that failed to crawl after all retries.",
    labelnames=["platform", "error_type"],
    registry=REGISTRY,
)

CRAWL_DURATION_SECONDS = Histogram(
    name="hme_crawl_duration_seconds",
    documentation="Time taken to complete a full crawl run for a source.",
    labelnames=["platform"],
    buckets=[30, 60, 120, 300, 600, 900, 1800, 3600],
    registry=REGISTRY,
)

CRAWL_REQUESTS_IN_FLIGHT = Gauge(
    name="hme_crawl_requests_in_flight",
    documentation="Number of concurrent HTTP crawl requests currently in flight.",
    labelnames=["platform"],
    registry=REGISTRY,
)

HTTP_REQUESTS_TOTAL = Counter(
    name="hme_http_requests_total",
    documentation="Total HTTP requests made by the crawler.",
    labelnames=["platform", "status_code"],
    registry=REGISTRY,
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    name="hme_http_request_duration_seconds",
    documentation="HTTP request latency in seconds.",
    labelnames=["platform"],
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0],
    registry=REGISTRY,
)


# ─────────────────────────────────────────────────────────────────────────────
# ── EXTRACTION METRICS ───────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

HOOKS_EXTRACTED_TOTAL = Counter(
    name="hme_hooks_extracted_total",
    documentation="Total hooks successfully extracted from raw posts.",
    labelnames=["platform"],
    registry=REGISTRY,
)

HOOKS_REJECTED_TOTAL = Counter(
    name="hme_hooks_rejected_total",
    documentation="Hooks rejected during extraction (validation failure).",
    labelnames=["platform", "rejection_reason"],
    registry=REGISTRY,
)

HOOKS_BELOW_VIRALITY_THRESHOLD = Counter(
    name="hme_hooks_below_virality_threshold_total",
    documentation="Hooks dropped because virality score was below threshold.",
    labelnames=["platform"],
    registry=REGISTRY,
)

VIRALITY_SCORE_DISTRIBUTION = Histogram(
    name="hme_virality_score_distribution",
    documentation="Distribution of computed virality scores (0–100).",
    labelnames=["platform"],
    buckets=[10, 20, 30, 40, 50, 60, 70, 80, 90, 100],
    registry=REGISTRY,
)

EXTRACTION_DURATION_SECONDS = Histogram(
    name="hme_extraction_duration_seconds",
    documentation="Time to extract and score hooks from a batch of posts.",
    labelnames=["platform"],
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0],
    registry=REGISTRY,
)


# ─────────────────────────────────────────────────────────────────────────────
# ── CLASSIFICATION METRICS ───────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

HOOKS_CLASSIFIED_TOTAL = Counter(
    name="hme_hooks_classified_total",
    documentation="Total hooks classified by GPT-4o-mini.",
    labelnames=["hook_type"],
    registry=REGISTRY,
)

CLASSIFICATION_ERRORS_TOTAL = Counter(
    name="hme_classification_errors_total",
    documentation="Classification API calls that failed or returned invalid output.",
    labelnames=["error_type"],
    registry=REGISTRY,
)

CLASSIFICATION_LATENCY_SECONDS = Histogram(
    name="hme_classification_latency_seconds",
    documentation="OpenAI API call latency for hook classification.",
    buckets=[0.5, 1.0, 2.0, 3.0, 5.0, 10.0, 20.0, 30.0],
    registry=REGISTRY,
)

CLASSIFICATION_CONFIDENCE_DISTRIBUTION = Histogram(
    name="hme_classification_confidence_distribution",
    documentation="Distribution of classifier confidence scores (0.0–1.0).",
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],
    registry=REGISTRY,
)

OPENAI_TOKENS_USED_TOTAL = Counter(
    name="hme_openai_tokens_used_total",
    documentation="Total OpenAI tokens consumed (prompt + completion).",
    labelnames=["token_type"],   # "prompt" or "completion"
    registry=REGISTRY,
)

CLASSIFICATION_CACHE_HITS_TOTAL = Counter(
    name="hme_classification_cache_hits_total",
    documentation="Classification results served from Redis cache (saved API cost).",
    registry=REGISTRY,
)


# ─────────────────────────────────────────────────────────────────────────────
# ── HOOK LIBRARY METRICS ─────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

HOOKS_IN_LIBRARY_TOTAL = Gauge(
    name="hme_hooks_in_library_total",
    documentation="Current total number of hooks in the library database.",
    labelnames=["platform", "hook_type"],
    registry=REGISTRY,
)

TRENDING_PATTERNS_COUNT = Gauge(
    name="hme_trending_patterns_count",
    documentation="Number of hook patterns currently flagged as trending.",
    registry=REGISTRY,
)

WEEKLY_HOOKS_ADDED = Gauge(
    name="hme_weekly_hooks_added",
    documentation="Number of hooks added in the most recent weekly crawl.",
    labelnames=["platform"],
    registry=REGISTRY,
)


# ─────────────────────────────────────────────────────────────────────────────
# ── API METRICS ──────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

API_REQUESTS_TOTAL = Counter(
    name="hme_api_requests_total",
    documentation="Total HTTP requests handled by the FastAPI server.",
    labelnames=["method", "endpoint", "status_code"],
    registry=REGISTRY,
)

API_REQUEST_DURATION_SECONDS = Histogram(
    name="hme_api_request_duration_seconds",
    documentation="API endpoint response time in seconds.",
    labelnames=["method", "endpoint"],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
    registry=REGISTRY,
)

VECTOR_SEARCH_DURATION_SECONDS = Histogram(
    name="hme_vector_search_duration_seconds",
    documentation="pgvector cosine similarity search latency.",
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0],
    registry=REGISTRY,
)


# ─────────────────────────────────────────────────────────────────────────────
# ── APP INFO ─────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

APP_INFO = Info(
    name="hme_app",
    documentation="Hook Mining Engine application metadata.",
    registry=REGISTRY,
)


# ── Server startup ────────────────────────────────────────────────────────────

def start_metrics_server() -> None:
    """
    Start the Prometheus metrics HTTP server.
    Idempotent — safe to call multiple times; only starts once.
    Prometheus scrapes this endpoint every 15s (configured in prometheus.yml).
    """
    global _server_started
    settings = get_settings()

    with _server_lock:
        if _server_started:
            return

        try:
            start_http_server(
                port=settings.PROMETHEUS_PORT,
                registry=REGISTRY,
            )
            _server_started = True

            APP_INFO.info({
                "version":     settings.APP_VERSION,
                "environment": settings.ENVIRONMENT.value,
                "app_name":    settings.APP_NAME,
            })

            logger.info(
                "Prometheus metrics server started",
                extra={"port": settings.PROMETHEUS_PORT},
            )
        except OSError as exc:
            logger.error(
                "Failed to start Prometheus metrics server",
                extra={
                    "port":  settings.PROMETHEUS_PORT,
                    "error": str(exc),
                },
            )
            raise