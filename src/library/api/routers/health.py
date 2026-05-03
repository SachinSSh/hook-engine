# src/library/api/routers/health.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI router for health check and readiness endpoints.
#
# Endpoints:
#   GET /health   Liveness probe — is the process alive?
#   GET /ready    Readiness probe — are all dependencies connected?
#   GET /info     Application metadata (version, environment, platform status)
#
# These endpoints are used by:
# - Kubernetes liveness/readiness probes
# - Docker Compose healthcheck directives
# - Load balancer health checks
# - Alertmanager rules (alert on /health failure)
# - Grafana uptime panel
#
# /health must ALWAYS respond 200 if the process is running.
# /ready returns 503 if any critical dependency (DB, Redis) is unreachable.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from config.settings import get_settings
from src.utils.db import check_db_health
from src.utils.redis_client import check_redis_health
from src.crawler.dedup_filter import get_dedup_filter

router = APIRouter()

# Record server start time for uptime calculation
_SERVER_START_TIME = time.monotonic()
_SERVER_START_DT   = datetime.now(tz=timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# GET /health  (Liveness probe)
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/health",
    summary="Liveness probe",
    description=(
        "Always returns 200 if the process is alive. "
        "Used by Kubernetes liveness probe — a failure here triggers pod restart."
    ),
    tags=["Health"],
)
async def health() -> JSONResponse:
    """
    Simple liveness check.

    This endpoint ONLY verifies the Python process is running and the
    FastAPI app is accepting connections. It does NOT check DB or Redis.

    Kubernetes will restart the pod if this returns non-200.
    Use /ready to check dependency health.
    """
    uptime_seconds = time.monotonic() - _SERVER_START_TIME

    return JSONResponse(
        status_code=200,
        content={
            "status":          "ok",
            "uptime_seconds":  round(uptime_seconds, 1),
            "timestamp":       datetime.now(tz=timezone.utc).isoformat(),
        },
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /ready  (Readiness probe)
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/ready",
    summary="Readiness probe",
    description=(
        "Returns 200 when all critical dependencies are reachable. "
        "Returns 503 if database or Redis is unreachable. "
        "Used by Kubernetes readiness probe — a failure removes the pod from "
        "the load balancer until dependencies recover."
    ),
    tags=["Health"],
)
async def ready() -> JSONResponse:
    """
    Checks connectivity to all critical dependencies:
    - PostgreSQL (required)
    - Redis (required)
    - Bloom filter (informational — degraded state is acceptable)

    Returns 503 if PostgreSQL or Redis is unreachable.
    The calling system (K8s, load balancer) should stop routing
    traffic to this instance until /ready returns 200.
    """
    # Run all checks concurrently for minimal latency impact
    import asyncio

    db_task    = asyncio.create_task(check_db_health())
    redis_task = asyncio.create_task(check_redis_health())

    db_health, redis_health = await asyncio.gather(db_task, redis_task)

    # Bloom filter check (non-critical — degraded is acceptable)
    bloom_health: dict = {"status": "unknown"}
    try:
        bloom_filter = get_dedup_filter()
        bloom_health = await bloom_filter.health_check()
    except Exception as exc:
        bloom_health = {"status": "error", "error": str(exc)}

    # Determine overall readiness
    is_db_ok    = db_health.get("status")    == "ok"
    is_redis_ok = redis_health.get("status") == "ok"
    is_ready    = is_db_ok and is_redis_ok

    status_code = 200 if is_ready else 503
    overall     = "ready" if is_ready else "not_ready"

    response_body = {
        "status":     overall,
        "timestamp":  datetime.now(tz=timezone.utc).isoformat(),
        "checks": {
            "database": {
                "status": db_health.get("status"),
                "detail": db_health.get("detail"),
                "critical": True,
            },
            "redis": {
                "status": redis_health.get("status"),
                "detail": redis_health.get("detail"),
                "critical": True,
            },
            "bloom_filter": {
                "status":           bloom_health.get("status"),
                "saturation_pct":   bloom_health.get("saturation_pct"),
                "approx_item_count": bloom_health.get("approx_item_count"),
                "critical":         False,
            },
        },
    }

    return JSONResponse(status_code=status_code, content=response_body)


# ─────────────────────────────────────────────────────────────────────────────
# GET /info  (Application metadata)
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/info",
    summary="Application metadata",
    description="Returns app version, environment, enabled platforms, and configuration summary.",
    tags=["Health"],
)
async def info() -> dict:
    """
    Non-sensitive application metadata.

    Returns:
    - Application name and version
    - Environment (development / staging / production)
    - Enabled platforms
    - Key configuration values (thresholds, model names)
    - Server start time and uptime
    """
    settings       = get_settings()
    uptime_seconds = time.monotonic() - _SERVER_START_TIME

    return {
        "app_name":    settings.APP_NAME,
        "version":     settings.APP_VERSION,
        "environment": settings.ENVIRONMENT.value,
        "started_at":  _SERVER_START_DT.isoformat(),
        "uptime_seconds": round(uptime_seconds, 1),
        "configuration": {
            "platforms_enabled":         settings.PLATFORMS_ENABLED,
            "weekly_target_post_count":  settings.WEEKLY_TARGET_POST_COUNT,
            "virality_threshold_score":  settings.VIRALITY_THRESHOLD_SCORE,
            "openai_model":              settings.OPENAI_MODEL,
            "llm_provider":              settings.LLM_PROVIDER.value,
            "llm_model":                 settings.active_llm_model,
            "embedding_model":           settings.EMBEDDING_MODEL,
            "embedding_dimension":       settings.EMBEDDING_DIMENSION,
            "trend_rising_threshold":    settings.TREND_RISING_THRESHOLD,
            "trend_lookback_weeks":      settings.TREND_LOOKBACK_WEEKS,
            "hook_max_sentences":        settings.HOOK_MAX_SENTENCES,
        },
    }