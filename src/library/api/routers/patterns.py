# src/library/api/routers/patterns.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI router for hook pattern analytics endpoints.
#
# Endpoints:
#   GET /v1/patterns                      All patterns + stats for a week
#   GET /v1/patterns/trending             Rising/declining patterns this week
#   GET /v1/patterns/{hook_type}/examples Top hooks for a specific pattern
#   GET /v1/patterns/{hook_type}/history  Week-by-week history for one pattern
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from src.classifier.pattern_taxonomy import HookPattern, get_pattern_metadata
from src.library.api.dependencies import (
    CurrentWeek,
    HookRepo,
    PatternRepo,
    ValidHookType,
)
from src.library.api.schemas.hook_schema import HookResponse
from src.library.api.schemas.pattern_schema import (
    PatternDetailResponse,
    PatternHistoryResponse,
    PatternListResponse,
    PatternResponse,
    PatternTrendingResponse,
)

router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/patterns
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/patterns",
    response_model=PatternListResponse,
    summary="Get all hook patterns with weekly stats",
    description=(
        "Returns all 12 hook pattern types with their statistics "
        "for the specified week. Defaults to the most recent week. "
        "Includes hook count, average virality score, and trend direction."
    ),
)
async def list_patterns(
    repo:        PatternRepo,
    week_number: Optional[int] = Query(
        default=None, ge=1, le=53,
        description="ISO week number. Defaults to most recent week with data.",
    ),
    year:        Optional[int] = Query(
        default=None, ge=2024,
        description="Year. Defaults to most recent year with data.",
    ),
) -> PatternListResponse:
    """
    Returns statistical summary for all 12 hook pattern types.

    Use this endpoint to understand:
    - Which patterns dominated this week's viral content
    - Average virality score per pattern (quality signal)
    - Which patterns are rising vs declining vs stable
    """
    patterns = await repo.get_all_patterns(
        week_number=week_number,
        year=year,
    )

    pattern_responses: list[PatternResponse] = []
    for p in patterns:
        meta = get_pattern_metadata(HookPattern(p.hook_type))
        pattern_responses.append(
            PatternResponse.from_orm_with_meta(p, meta)
        )

    # Ensure all 12 patterns are represented even if no hooks this week
    represented = {pr.hook_type for pr in pattern_responses}
    for hp in HookPattern:
        if hp.value not in represented:
            meta = get_pattern_metadata(hp)
            pattern_responses.append(
                PatternResponse.empty(hp.value, meta)
            )

    # Sort: trending first, then by hook count descending
    pattern_responses.sort(
        key=lambda p: (not p.is_trending, -p.hook_count)
    )

    return PatternListResponse(
        patterns=pattern_responses,
        week_number=week_number,
        year=year,
        total_patterns=len(pattern_responses),
        trending_count=sum(1 for p in pattern_responses if p.is_trending),
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/patterns/trending
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/patterns/trending",
    response_model=PatternTrendingResponse,
    summary="Get currently trending hook patterns",
    description=(
        "Returns patterns whose frequency changed by more than "
        "the configured threshold (default: 30%) compared to the "
        "rolling 4-week average. Separate lists for rising and declining."
    ),
)
async def get_trending_patterns(
    repo:        PatternRepo,
    week_number: Optional[int] = Query(default=None, ge=1, le=53),
    year:        Optional[int] = Query(default=None, ge=2024),
) -> PatternTrendingResponse:
    """
    Returns patterns split into rising and declining categories.

    A pattern is "rising" if its share of this week's hooks increased
    by ≥30% compared to the 4-week rolling average.

    A pattern is "declining" if it dropped by ≥30%.

    Use this to:
    - Know which hook patterns are gaining traction NOW
    - Identify patterns the market is becoming fatigued with
    - Time your content strategy around emerging trends
    """
    # Get all trending patterns
    trending_all = await repo.get_trending_patterns(
        week_number=week_number,
        year=year,
    )

    rising    = [p for p in trending_all if p.trend_direction == "rising"]
    declining = [p for p in trending_all if p.trend_direction == "declining"]
    new       = [p for p in trending_all if p.trend_direction == "new"]

    # Sort rising by change_pct descending, declining ascending
    rising.sort(key=lambda p: p.change_pct, reverse=True)
    declining.sort(key=lambda p: p.change_pct)

    def to_response(p) -> PatternResponse:
        meta = get_pattern_metadata(HookPattern(p.hook_type))
        return PatternResponse.from_orm_with_meta(p, meta)

    return PatternTrendingResponse(
        week_number=week_number,
        year=year,
        rising=[to_response(p) for p in rising],
        declining=[to_response(p) for p in declining],
        new_this_week=[to_response(p) for p in new],
        total_trending=len(trending_all),
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/patterns/{hook_type}/examples
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/patterns/{hook_type}/examples",
    response_model=PatternDetailResponse,
    summary="Get top example hooks for a pattern type",
    description=(
        "Returns the highest-virality hooks for a specific pattern type, "
        "along with the pattern's metadata (description, signals, best platforms). "
        "Optional week filter — defaults to all-time top examples."
    ),
)
async def get_pattern_examples(
    hook_type:   str,
    hook_repo:   HookRepo,
    week_number: Optional[int] = Query(
        default=None, ge=1, le=53,
        description="Limit examples to a specific week",
    ),
    limit:       int            = Query(
        default=10, ge=1, le=50,
        description="Number of example hooks to return",
    ),
) -> PatternDetailResponse:
    """
    Returns real, high-virality examples of a specific hook pattern.

    Use this to:
    - Study what top performers in a pattern category look like
    - Get inspiration for writing your own hooks
    - Understand which platforms this pattern performs best on
    """
    # Validate hook_type
    try:
        hp   = HookPattern(hook_type.lower())
        meta = get_pattern_metadata(hp)
    except ValueError:
        valid = [p.value for p in HookPattern]
        raise HTTPException(
            status_code=400,
            detail=f"Invalid hook_type '{hook_type}'. Valid types: {valid}",
        )

    top_hooks = await hook_repo.get_top_hooks_for_pattern(
        hook_type=hp.value,
        week_number=week_number,
        limit=limit,
    )

    return PatternDetailResponse(
        hook_type=hp.value,
        display_name=meta.display_name,
        description=meta.description,
        psychological_engine=meta.psychological_engine,
        when_to_use=meta.when_to_use,
        example_phrases=meta.example_phrases,
        best_platforms=meta.best_platforms,
        avg_engagement_boost=meta.avg_engagement_boost,
        top_examples=[HookResponse.from_orm(h) for h in top_hooks],
        examples_count=len(top_hooks),
        week_number=week_number,
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/patterns/{hook_type}/history
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/patterns/{hook_type}/history",
    response_model=PatternHistoryResponse,
    summary="Get week-by-week history for a pattern",
    description=(
        "Returns the weekly frequency and virality trend for a single "
        "hook pattern type over the past N weeks. "
        "Used to power sparkline charts in the dashboard."
    ),
)
async def get_pattern_history(
    hook_type:      str,
    repo:           PatternRepo,
    lookback_weeks: int = Query(
        default=12, ge=1, le=52,
        description="Number of past weeks to include in history",
    ),
) -> PatternHistoryResponse:
    """
    Returns week-by-week trend data for a single hook pattern type.

    Data points include: hook_count, percentage_share, avg_virality_score,
    change_pct, and trend_direction per week.

    Ordered oldest-to-newest for direct use in time-series charts.
    """
    try:
        hp   = HookPattern(hook_type.lower())
        meta = get_pattern_metadata(hp)
    except ValueError:
        valid = [p.value for p in HookPattern]
        raise HTTPException(
            status_code=400,
            detail=f"Invalid hook_type '{hook_type}'. Valid types: {valid}",
        )

    history = await repo.get_pattern_history(
        hook_type=hp.value,
        lookback_weeks=lookback_weeks,
    )

    return PatternHistoryResponse(
        hook_type=hp.value,
        display_name=meta.display_name,
        lookback_weeks=lookback_weeks,
        data_points=[
            {
                "week_number":       p.week_number,
                "year":              p.year,
                "hook_count":        p.hook_count,
                "percentage_share":  p.percentage_share,
                "avg_virality_score": p.avg_virality_score,
                "change_pct":        p.change_pct,
                "trend_direction":   p.trend_direction,
                "is_trending":       p.is_trending,
            }
            for p in history
        ],
        total_weeks_with_data=len(history),
    )