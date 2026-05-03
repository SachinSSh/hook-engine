# src/library/api/main.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI application entrypoint for the Hook Mining Engine API.
#
# Responsibilities:
# - Creates the FastAPI app instance with full configuration
# - Registers all routers (hooks, patterns, crawl_runs, health)
# - Manages application lifespan (startup/shutdown events)
# - Configures middleware (CORS, request ID, request timing)
# - Registers global exception handlers
# - Exposes OpenAPI documentation at /docs
#
# Start the server:
#   uvicorn src.library.api.main:app --reload --port 8000
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from config.settings import get_settings
from src.utils.db import check_db_health, close_db_connections
from src.utils.observability import (
    API_REQUEST_DURATION_SECONDS,
    API_REQUESTS_TOTAL,
    start_metrics_server,
)
from src.utils.redis_client import check_redis_health, close_redis_connections

logger = logging.getLogger("hook_mining.library")

# ── Lifespan context manager ──────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager — replaces deprecated @app.on_event.

    Startup:
    - Validate settings (fails fast if config is wrong)
    - Start Prometheus metrics server
    - Verify DB + Redis connectivity
    - Log startup summary

    Shutdown:
    - Close DB connection pool (flushes any pending writes)
    - Close Redis connections
    - Log shutdown confirmation
    """
    settings = get_settings()

    # ── STARTUP ───────────────────────────────────────────────────────────────
    logger.info(
        "Hook Mining Engine API starting up",
        extra={
            "app_name":    settings.APP_NAME,
            "version":     settings.APP_VERSION,
            "environment": settings.ENVIRONMENT.value,
        },
    )

    # Start Prometheus metrics server (only in non-test environments)
    if settings.ENVIRONMENT.value != "test":
        try:
            start_metrics_server()
        except Exception as exc:
            logger.warning(
                "Prometheus metrics server failed to start",
                extra={"error": str(exc)},
            )

    # Verify connectivity to dependencies
    db_health    = await check_db_health()
    redis_health = await check_redis_health()

    if db_health["status"] != "ok":
        logger.error(
            "Database not reachable on startup",
            extra={"detail": db_health.get("detail")},
        )

    if redis_health["status"] != "ok":
        logger.error(
            "Redis not reachable on startup",
            extra={"detail": redis_health.get("detail")},
        )

    logger.info(
        "Startup complete",
        extra={
            "db_status":    db_health["status"],
            "redis_status": redis_health["status"],
        },
    )

    # Hand control to the application
    yield

    # ── SHUTDOWN ──────────────────────────────────────────────────────────────
    logger.info("Hook Mining Engine API shutting down...")

    await close_db_connections()
    await close_redis_connections()

    logger.info("Shutdown complete — all connections closed.")


# ── App factory ───────────────────────────────────────────────────────────────

def create_app() -> FastAPI:
    """
    FastAPI application factory.

    Using a factory function (instead of module-level app) enables:
    - Testing with different configurations
    - Clean imports without triggering side effects
    - Multiple app instances if needed (e.g., admin API separate from public API)
    """
    settings = get_settings()

    app = FastAPI(
        title="Hook Mining Engine API",
        description=(
            "Weekly-updated library of viral social media hook patterns. "
            "Crawls 1,000+ posts/week, extracts hooks, classifies patterns, "
            "and surfaces emerging trends via REST API."
        ),
        version=settings.APP_VERSION,
        docs_url="/docs"         if not settings.is_production else None,
        redoc_url="/redoc"       if not settings.is_production else None,
        openapi_url="/openapi.json" if not settings.is_production else None,
        lifespan=lifespan,
        # Custom 422 validation error responses
        responses={
            422: {
                "description": "Validation Error",
                "content": {
                    "application/json": {
                        "example": {
                            "error": "validation_error",
                            "detail": [{"loc": ["query", "platform"], "msg": "invalid value"}],
                        }
                    }
                },
            }
        },
    )

    # ── Middleware ────────────────────────────────────────────────────────────
    _register_middleware(app, settings)

    # ── Routers ───────────────────────────────────────────────────────────────
    _register_routers(app)

    # ── Exception handlers ────────────────────────────────────────────────────
    _register_exception_handlers(app)

    return app


def _register_middleware(app: FastAPI, settings: Any) -> None:
    """Register all middleware in the correct order (outermost first)."""

    # ── CORS ─────────────────────────────────────────────────────────────────
    # In development: allow all origins (dashboard at :8501, local testing)
    # In production: restrict to known frontend origins
    cors_origins = (
        ["*"]
        if settings.is_development
        else [
            "https://yourdomain.com",       # Replace with actual production domain
            "https://dashboard.yourdomain.com",
        ]
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "X-Response-Time"],
    )

    # ── Request ID + Timing middleware ────────────────────────────────────────
    app.add_middleware(RequestMetricsMiddleware)


def _register_routers(app: FastAPI) -> None:
    """Register all API routers with their prefixes."""
    from src.library.api.routers.health      import router as health_router
    from src.library.api.routers.hooks       import router as hooks_router
    from src.library.api.routers.patterns    import router as patterns_router
    from src.library.api.routers.crawl_runs  import router as crawl_runs_router

    # Health check — no versioning prefix (must be at root for load balancer checks)
    app.include_router(health_router, tags=["Health"])

    # Versioned API endpoints
    app.include_router(hooks_router,      prefix="/v1", tags=["Hooks"])
    app.include_router(patterns_router,   prefix="/v1", tags=["Patterns"])
    app.include_router(crawl_runs_router, prefix="/v1", tags=["Crawl Runs"])


def _register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers for consistent error responses."""

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request,
        exc:     StarletteHTTPException,
    ) -> JSONResponse:
        """Handle all HTTP exceptions with consistent JSON format."""
        request_id = getattr(request.state, "request_id", "unknown")

        logger.warning(
            "HTTP exception",
            extra={
                "status_code": exc.status_code,
                "detail":      str(exc.detail),
                "path":        request.url.path,
                "request_id":  request_id,
            },
        )

        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error":      _status_to_error_code(exc.status_code),
                "message":    exc.detail,
                "request_id": request_id,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request,
        exc:     RequestValidationError,
    ) -> JSONResponse:
        """Handle FastAPI request validation errors (422 responses)."""
        request_id = getattr(request.state, "request_id", "unknown")

        logger.info(
            "Request validation error",
            extra={
                "path":       request.url.path,
                "errors":     str(exc.errors())[:500],
                "request_id": request_id,
            },
        )

        return JSONResponse(
            status_code=422,
            content={
                "error":      "validation_error",
                "message":    "Request validation failed",
                "detail":     exc.errors(),
                "request_id": request_id,
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request,
        exc:     Exception,
    ) -> JSONResponse:
        """Catch-all for unhandled exceptions — returns 500 with request ID."""
        request_id = getattr(request.state, "request_id", "unknown")

        logger.exception(
            "Unhandled exception",
            extra={
                "path":       request.url.path,
                "error":      str(exc),
                "request_id": request_id,
            },
        )

        return JSONResponse(
            status_code=500,
            content={
                "error":      "internal_server_error",
                "message":    "An unexpected error occurred.",
                "request_id": request_id,
            },
        )


def _status_to_error_code(status_code: int) -> str:
    """Maps HTTP status codes to machine-readable error code strings."""
    mapping = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        422: "validation_error",
        429: "rate_limited",
        500: "internal_server_error",
        502: "bad_gateway",
        503: "service_unavailable",
    }
    return mapping.get(status_code, f"http_{status_code}")


# ── Request metrics middleware ────────────────────────────────────────────────

class RequestMetricsMiddleware(BaseHTTPMiddleware):
    """
    Middleware that:
    1. Assigns a unique X-Request-ID to every request
    2. Measures response time and adds X-Response-Time header
    3. Records Prometheus metrics (request count + duration by endpoint)
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        # Assign request ID (use provided one or generate new)
        request_id = (
            request.headers.get("X-Request-ID")
            or str(uuid.uuid4())[:8]
        )
        request.state.request_id = request_id

        # Record start time
        start_time = time.monotonic()

        # Process request
        response = await call_next(request)

        # Compute duration
        duration_ms = (time.monotonic() - start_time) * 1000
        duration_s  = duration_ms / 1000

        # Add response headers
        response.headers["X-Request-ID"]    = request_id
        response.headers["X-Response-Time"] = f"{duration_ms:.2f}ms"

        # Record Prometheus metrics
        endpoint = request.url.path

        API_REQUESTS_TOTAL.labels(
            method=request.method,
            endpoint=endpoint,
            status_code=str(response.status_code),
        ).inc()

        API_REQUEST_DURATION_SECONDS.labels(
            method=request.method,
            endpoint=endpoint,
        ).observe(duration_s)

        # Log slow requests (> 2 seconds)
        if duration_s > 2.0:
            logger.warning(
                "Slow API request",
                extra={
                    "path":          endpoint,
                    "method":        request.method,
                    "duration_ms":   f"{duration_ms:.0f}",
                    "status_code":   response.status_code,
                    "request_id":    request_id,
                },
            )

        return response


# ── Module-level app instance ─────────────────────────────────────────────────
# This is what uvicorn imports: uvicorn src.library.api.main:app

app = create_app()