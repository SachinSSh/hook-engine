# src/pipeline/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Pipeline package — Celery task orchestration.
#
# Manages the async data pipeline:
#   crawl → extract → classify → trend
#
# Key modules:
#   celery_app     — Celery app instance + configuration
#   beat_schedule  — Periodic task schedule (weekly crawl)
#   workflow       — Pipeline workflow composition
#   tasks/         — Individual pipeline task implementations
# ─────────────────────────────────────────────────────────────────────────────
