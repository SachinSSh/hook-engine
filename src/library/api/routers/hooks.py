# src/library/api/routers/hooks.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI router for all hook-related endpoints.
#
# Endpoints:
#   GET  /v1/hooks                  List hooks with filters + pagination
#   GET  /v1/hooks/{hook_id}        Single hook detail
#   POST /v1/hooks/search           Semantic vector similarity search
#   GET  /v1/hooks/export           Download filtered hooks as CSV
#   GET  /v1/hooks/trending         Trending hooks this week (shortcut)
#
# All endpoints are read-only — hooks are written exclusively by the pipeline.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import csv
import io
import uuid
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from src.library.api.dependencies import (
    HookRepo,
    Pagination,
    RateLimited,
    ValidHookType,
    ValidPlatform,
    make_paginated_response,
)
from src.library.api.schemas.hook_schema import (
    HookDetailResponse,
    HookListResponse,
    HookResponse,
    SemanticSearchRequest,
    SemanticSearchResponse,
    SemanticSearchResult,
)

router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/hooks
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/hooks",
    response_model=HookListResponse,
    summary="List hooks with optional filters",
    description=(
        "Returns a paginated list of hooks from the library. "
        "All filters are optional and combined with AND logic. "
        "Results are sorted by virality_score descending."
    ),
)
async def list_hooks(
    repo:               HookRepo,
    pagination:         Pagination,
    platform:           ValidPlatform                   = None,
    hook_type:          ValidHookType                   = None,
    min_score:          Optional[float]                 = Query(
        default=None, ge=0.0, le=100.0,
        description="Minimum virality score (0–100)",
    ),
    max_score:          Optional[float]                 = Query(
        default=None, ge=0.0, le=100.0,
        description="Maximum virality score (0–100)",
    ),
    week_number:        Optional[int]                   = Query(
        default=None, ge=1, le=53,
        description="ISO week number to filter by",
    ),
    year:               Optional[int]                   = Query(
        default=None, ge=2024, le=2100,
        description="Year to filter by",
    ),
    is_trending:        Optional[bool]                  = Query(
        default=None,
        description="Filter to only trending hooks",
    ),
    is_emerging:        Optional[bool]                  = Query(
        default=None,
        description="Filter to only emerging cluster hooks",
    ),
    emotional_trigger:  Optional[str]                   = Query(
        default=None,
        description="Filter by emotional trigger type",
    ),
    value_promise:      Optional[str]                   = Query(
        default=None,
        description="Filter by value promise type",
    ),
) -> HookListResponse:
    """
    List hooks from the library with full filter support.

    Examples:
    - Top Reddit curiosity_gap hooks this week with score ≥ 75:
      GET /v1/hooks?platform=reddit&hook_type=curiosity_gap&min_score=75

    - All trending hooks across all platforms:
      GET /v1/hooks?is_trending=true

    - LinkedIn transformation hooks from week 18 of 2025:
      GET /v1/hooks?platform=linkedin&hook_type=transformation&week_number=18&year=2025
    """
    hooks, total = await repo.search_by_filters(
        platform=platform,
        hook_type=hook_type,
        min_score=min_score,
        max_score=max_score,
        week_number=week_number,
        year=year,
        is_trending=is_trending,
        is_emerging=is_emerging,
        emotional_trigger=emotional_trigger,
        value_promise=value_promise,
        page=pagination.page,
        page_size=pagination.page_size,
    )

    return HookListResponse(
        **make_paginated_response(
            items=hooks,
            total=total,
            page=pagination.page,
            page_size=pagination.page_size,
            serializer=HookResponse.from_orm,
        )
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/hooks/trending
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/hooks/trending",
    response_model=list[HookResponse],
    summary="Get this week's trending hooks",
    description=(
        "Returns the highest-scoring hooks whose pattern type is "
        "flagged as trending this week (>30% frequency increase vs rolling avg)."
    ),
)
async def get_trending_hooks(
    repo:        HookRepo,
    platform:    ValidPlatform  = None,
    week_number: Optional[int]  = Query(default=None, ge=1, le=53),
    year:        Optional[int]  = Query(default=None, ge=2024),
    limit:       int            = Query(default=20, ge=1, le=100),
) -> list[HookResponse]:
    """
    Returns the top trending hooks for the current or specified week.
    Hooks are sorted by virality_score descending.
    """
    hooks = await repo.get_trending_hooks(
        week_number=week_number,
        year=year,
        platform=platform,
        limit=limit,
    )

    return [HookResponse.from_orm(hook) for hook in hooks]


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/hooks/{hook_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/hooks/{hook_id}",
    response_model=HookDetailResponse,
    summary="Get a single hook by ID",
    description="Returns full detail for a single hook including classifier reasoning.",
)
async def get_hook(
    hook_id: uuid.UUID,
    repo:    HookRepo,
) -> HookDetailResponse:
    """
    Fetch a hook by its UUID.
    Returns 404 if the hook doesn't exist or has been soft-deleted.
    """
    hook = await repo.get_by_id(hook_id)

    if hook is None:
        raise HTTPException(
            status_code=404,
            detail=f"Hook with id '{hook_id}' not found.",
        )

    return HookDetailResponse.from_orm(hook)


# ─────────────────────────────────────────────────────────────────────────────
# POST /v1/hooks/search
# ─────────────────────────────────────────────────────────────────────────────

@router.post(
    "/hooks/search",
    response_model=SemanticSearchResponse,
    summary="Semantic similarity search",
    description=(
        "Find hooks semantically similar to your query text. "
        "Uses pgvector cosine similarity on 384-dim embeddings. "
        "Rate limited to 60 requests/minute."
    ),
    dependencies=[RateLimited],
)
async def semantic_search(
    body: SemanticSearchRequest,
    repo: HookRepo,
) -> SemanticSearchResponse:
    """
    Semantic search for hooks similar to the provided query text.

    The query text is embedded using all-MiniLM-L6-v2 and compared
    against all hook embeddings in the database using cosine similarity.

    Request body:
    ```json
    {
      "query": "I went from broke to $50K MRR in 12 months",
      "top_k": 10,
      "min_score": 60.0,
      "platform": "linkedin"
    }
    ```

    Returns hooks sorted by semantic similarity (most similar first).
    Each result includes a similarity score between 0.0 and 1.0.
    """
    from src.extractor.embedding_generator import EmbeddingGenerator

    # Generate query embedding
    generator       = EmbeddingGenerator()
    query_embedding = await generator.generate(body.query)

    if query_embedding is None:
        raise HTTPException(
            status_code=422,
            detail="Failed to generate embedding for query text. Try a longer query.",
        )

    # Run pgvector similarity search
    results = await repo.semantic_search(
        query_embedding=query_embedding,
        top_k=body.top_k,
        min_score=body.min_virality_score,
        platform=body.platform,
        hook_type=body.hook_type,
    )

    return SemanticSearchResponse(
        query=body.query,
        total_results=len(results),
        results=[
            SemanticSearchResult(
                hook=HookResponse.from_orm(hook),
                similarity_score=similarity,
            )
            for hook, similarity in results
        ],
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/hooks/export
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/hooks/export",
    summary="Export hooks as CSV",
    description=(
        "Downloads filtered hooks as a CSV file. "
        "Applies the same filters as GET /v1/hooks. "
        "Max 5,000 hooks per export."
    ),
)
async def export_hooks(
    repo:        HookRepo,
    platform:    ValidPlatform  = None,
    hook_type:   ValidHookType  = None,
    min_score:   Optional[float] = Query(default=60.0, ge=0.0, le=100.0),
    week_number: Optional[int]   = Query(default=None, ge=1, le=53),
    year:        Optional[int]   = Query(default=None, ge=2024),
    is_trending: Optional[bool]  = Query(default=None),
) -> StreamingResponse:
    """
    Export hooks matching the given filters as a UTF-8 CSV file.

    CSV columns:
    id, hook_text, hook_type, platform, virality_score, emotional_trigger,
    value_promise, classifier_confidence, post_url, author, published_at,
    week_number, is_trending, crawled_at
    """
    hooks, _ = await repo.search_by_filters(
        platform=platform,
        hook_type=hook_type,
        min_score=min_score,
        week_number=week_number,
        year=year,
        is_trending=is_trending,
        page=1,
        page_size=5000,         # Hard cap at 5K per export
    )

    # Build CSV in memory
    output  = io.StringIO()
    writer  = csv.DictWriter(
        output,
        fieldnames=[
            "id", "hook_text", "hook_type", "platform",
            "virality_score", "emotional_trigger", "value_promise",
            "classifier_confidence", "post_url", "author",
            "published_at", "week_number", "is_trending", "crawled_at",
        ],
        extrasaction="ignore",
    )
    writer.writeheader()

    for hook in hooks:
        writer.writerow({
            "id":                    str(hook.id),
            "hook_text":             hook.hook_text,
            "hook_type":             hook.hook_type or "",
            "platform":              hook.platform,
            "virality_score":        hook.virality_score,
            "emotional_trigger":     hook.emotional_trigger or "",
            "value_promise":         hook.value_promise or "",
            "classifier_confidence": hook.classifier_confidence,
            "post_url":              hook.post_url,
            "author":                hook.author,
            "published_at":          hook.published_at.isoformat() if hook.published_at else "",
            "week_number":           hook.week_number,
            "is_trending":           hook.is_trending,
            "crawled_at":            hook.crawled_at.isoformat() if hook.crawled_at else "",
        })

    output.seek(0)

    # Build filename from filters
    filename_parts = ["hooks"]
    if platform:
        filename_parts.append(platform)
    if hook_type:
        filename_parts.append(hook_type)
    if week_number:
        filename_parts.append(f"W{week_number}")
    filename = "_".join(filename_parts) + ".csv"

    return StreamingResponse(
        content=iter([output.getvalue()]),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Total-Count":       str(len(hooks)),
        },
    )