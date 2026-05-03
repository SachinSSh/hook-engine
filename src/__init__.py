# src/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Root package for the Hook Mining Engine application.
#
# Subpackages:
#   src.classifier   — GPT-4o-mini hook classification + pattern taxonomy
#   src.crawler      — URL deduplication (bloom filter) + Scrapy spiders
#   src.extractor    — Hook extraction, scoring, embedding generation
#   src.library      — API, models, repositories, schemas, dashboard
#   src.pipeline     — Celery task orchestration (crawl → extract → classify → trend)
#   src.sources      — Platform-specific data source integrations
#   src.utils        — Shared utilities (db, redis, http, text, observability)
# ─────────────────────────────────────────────────────────────────────────────
