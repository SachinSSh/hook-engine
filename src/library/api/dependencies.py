# src/library/api/dependencies.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI dependency injection functions for the Hook Mining Engine API.
#
# FastAPI's Depends() system is used throughout all routers.
# This file centralizes ALL reusable dependencies:
# - Database session injection
# - Repository factory functions
# - Pagination parameter parsing
# - API key authentication
# - Rate limiting (per-client request throttling)
# - Current week/year helpers
#
# Every router imports from here — no direct imports of db.py in routers.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime, timezone
from typing import Annotated, Optional

from fastapi import Depends, Header, HTTPException, Query, Request
from fastapi.security import APIKeyHeader
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from src.utils.db import db_dependency
from src.utils.redis_client import get_redis_client

logger = logging.getLogger("hook_mining.library")

# ── Type aliases for cleaner router signatures ────────────────────────────────
DBSession = Annotated[AsyncSession, Depends(db_dependency)]


# ─────────────────────────────────────────────────────────────────────────────
# ── Database Session ──────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

async def get_session(
    session: DBSession,
) -> AsyncSession:
    """
    Provides an async database session to route handlers.

    Usage in router:
        @router.get("/hooks")
        async def list_hooks(db: AsyncSession = Depends(get_session)):
            ...

    The session is automatically committed on success and rolled back
    on any exception by the db_dependency context manager.
    """
    return session


# ─────────────────────────────────────────────────────────────────────────────
# ── Repository dependencies ───────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def get_hook_repository(
    session: AsyncSession = Depends(get_session),
):
    """Injects a HookRepository instance with the current session."""
    from src.library.repositories.hook_repo import HookRepository
    return HookRepository(session)


def get_pattern_repository(
    session: AsyncSession = Depends(get_session),
):
    """Injects a PatternRepository instance with the current session."""
    from src.library.repositories.pattern_repo import PatternRepository
    return PatternRepository(session)


def get_raw_post_repository(
    session: AsyncSession = Depends(get_session),
):
    """Injects a RawPostRepository instance with the current session."""
    from src.library.repositories.raw_post_repo import RawPostRepository
    return RawPostRepository(session)


# ── Typed aliases for clean router signatures ─────────────────────────────────
from src.library.repositories.hook_repo    import HookRepository
from src.library.repositories.pattern_repo import PatternRepository
from src.library.repositories.raw_post_repo import RawPostRepository

HookRepo    = Annotated[HookRepository,    Depends(get_hook_repository)]
PatternRepo = Annotated[PatternRepository, Depends(get_pattern_repository)]
RawPostRepo = Annotated[RawPostRepository, Depends(get_raw_post_repository)]


# ─────────────────────────────────────────────────────────────────────────────
# ── Pagination ────────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PaginationParams:
    """
    Standard pagination parameters used by all list endpoints.

    Usage:
        @router.get("/hooks")
        async def list_hooks(pagination: PaginationParams = Depends()):
            page      = pagination.page
            page_size = pagination.page_size
            offset    = pagination.offset
    """

    def __init__(
        self,
        page: int = Query(
            default=1,
            ge=1,
            le=10000,
            description="Page number (1-indexed)",
        ),
        page_size: int = Query(
            default=20,
            ge=1,
            le=100,
            description="Number of results per page (max 100)",
        ),
    ):
        self.page      = page
        self.page_size = page_size
        self.offset    = (page - 1) * page_size

    @property
    def limit(self) -> int:
        return self.page_size


Pagination = Annotated[PaginationParams, Depends(PaginationParams)]


# ─────────────────────────────────────────────────────────────────────────────
# ── Pagination response wrapper ───────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def make_paginated_response(
    items:      list,
    total:      int,
    page:       int,
    page_size:  int,
    serializer: callable,
) -> dict:
    """
    Wraps a list of items in a standard paginated response envelope.

    All list endpoints return this structure:
    {
        "items": [...],
        "total": 847,
        "page":  1,
        "page_size": 20,
        "total_pages": 43,
        "has_next": true,
        "has_prev": false
    }
    """
    total_pages = max(1, (total + page_size - 1) // page_size)

    return {
        "items":       [serializer(item) for item in items],
        "total":       total,
        "page":        page,
        "page_size":   page_size,
        "total_pages": total_pages,
        "has_next":    page < total_pages,
        "has_prev":    page > 1,
    }


# ─────────────────────────────────────────────────────────────────────────────
# ── Week / Year helpers ───────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def get_current_week() -> tuple[int, int]:
    """
    Returns the current ISO (week_number, year) tuple.

    Used as a default for week_number/year parameters in API endpoints.
    ISO week starts on Monday — matches the Celery beat crawl schedule.
    """
    now = datetime.now(tz=timezone.utc)
    iso_calendar = now.isocalendar()
    return iso_calendar.week, iso_calendar.year


def current_week_dependency() -> dict[str, int]:
    """FastAPI Depends() wrapper for current week."""
    week, year = get_current_week()
    return {"week_number": week, "year": year}


CurrentWeek = Annotated[dict, Depends(current_week_dependency)]


# ─────────────────────────────────────────────────────────────────────────────
# ── API Key Authentication ────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

_API_KEY_HEADER = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,    # We handle the error ourselves for better messages
)


async def require_api_key(
    api_key: Optional[str] = Depends(_API_KEY_HEADER),
) -> str:
    """
    Validates the X-API-Key header.

    In development mode: API key authentication is disabled
    (all requests pass through). This allows local testing without keys.

    In production mode: X-API-Key must match a value in the configured
    API_KEYS list (comma-separated in environment).

    Usage:
        @router.post("/hooks/search")
        async def search_hooks(
            _: str = Depends(require_api_key),
            ...
        ):
    """
    settings = get_settings()

    # Auth disabled in development
    if settings.is_development:
        return "dev_mode_no_auth"

    if not api_key:
        raise HTTPException(
            status_code=401,
            detail="API key required. Provide X-API-Key header.",
        )

    # Retrieve valid API keys from settings
    # API_KEYS should be a comma-separated list in .env
    valid_keys_raw: str = getattr(settings, "API_KEYS", "")
    valid_keys = {k.strip() for k in valid_keys_raw.split(",") if k.strip()}

    if not valid_keys:
        logger.error("No API_KEYS configured in settings — all requests will be rejected")
        raise HTTPException(status_code=503, detail="Authentication not configured.")

    if api_key not in valid_keys:
        logger.warning(
            "Invalid API key attempt",
            extra={"key_prefix": api_key[:8] + "***"},
        )
        raise HTTPException(
            status_code=403,
            detail="Invalid API key.",
        )

    return api_key


# ─────────────────────────────────────────────────────────────────────────────
# ── Rate Limiting ─────────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

async def rate_limit_dependency(
    request: Request,
) -> None:
    """
    Simple Redis-based rate limiting for API endpoints.

    Limits:
    - 60 requests per minute per IP address
    - Uses sliding window counter in Redis

    Applied only to expensive endpoints (semantic search, large exports).
    Most read endpoints don't apply this dependency.

    Usage:
        @router.post("/hooks/search", dependencies=[Depends(rate_limit_dependency)])
        async def semantic_search(...):
    """
    settings = get_settings()

    # Rate limiting only enforced in production
    if settings.is_development:
        return

    client_ip = (
        request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.client.host
        or "unknown"
    )

    # Create a 1-minute window key
    minute_bucket = int(time.time() // 60)
    ip_hash       = hashlib.md5(client_ip.encode()).hexdigest()[:12]
    rate_key      = f"hme:ratelimit:api:{ip_hash}:{minute_bucket}"

    redis_client  = get_redis_client()

    try:
        # Increment counter with 70s TTL (slightly longer than 1 minute window)
        count = await redis_client.incr(rate_key)
        if count == 1:
            await redis_client.expire(rate_key, 70)

        limit = 60   # 60 requests per minute per IP

        if count > limit:
            logger.warning(
                "Rate limit exceeded",
                extra={
                    "ip_hash":  ip_hash,
                    "count":    count,
                    "limit":    limit,
                    "endpoint": request.url.path,
                },
            )
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded. Max {limit} requests per minute.",
                headers={"Retry-After": "60"},
            )

    except HTTPException:
        raise
    except Exception as exc:
        # Redis failure — allow request (don't block on rate limiter errors)
        logger.warning(
            "Rate limiter Redis error — allowing request",
            extra={"error": str(exc)},
        )


RateLimited = Depends(rate_limit_dependency)


# ─────────────────────────────────────────────────────────────────────────────
# ── Common query parameter validators ────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

def validate_platform(
    platform: Optional[str] = Query(
        default=None,
        description="Filter by platform: reddit | hackernews | linkedin | twitter",
    ),
) -> Optional[str]:
    """Validates the platform query parameter against known values."""
    if platform is None:
        return None

    valid_platforms = {"reddit", "hackernews", "linkedin", "twitter"}
    if platform.lower() not in valid_platforms:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid platform '{platform}'. "
                f"Must be one of: {sorted(valid_platforms)}"
            ),
        )
    return platform.lower()


def validate_hook_type(
    hook_type: Optional[str] = Query(
        default=None,
        description="Filter by hook pattern type",
    ),
) -> Optional[str]:
    """Validates the hook_type query parameter against the taxonomy."""
    if hook_type is None:
        return None

    from src.classifier.pattern_taxonomy import HookPattern
    valid_types = {p.value for p in HookPattern}

    if hook_type.lower() not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Invalid hook_type '{hook_type}'. "
                f"Must be one of: {sorted(valid_types)}"
            ),
        )
    return hook_type.lower()


# Typed dependency aliases
ValidPlatform = Annotated[Optional[str], Depends(validate_platform)]
ValidHookType = Annotated[Optional[str], Depends(validate_hook_type)]