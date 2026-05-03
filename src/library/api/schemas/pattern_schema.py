# src/library/api/schemas/pattern_schema.py
# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schemas for hook pattern analytics API endpoints.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict

from src.library.api.schemas.hook_schema import HookResponse


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern Response (from hook_patterns table row) ───────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PatternResponse(BaseModel):
    """
    Weekly statistics for one hook pattern type.
    Combines data from hook_patterns table + PatternMetadata taxonomy.
    """
    model_config = ConfigDict(from_attributes=True)

    hook_type:            str
    display_name:         str
    description:          str
    psychological_engine: str
    best_platforms:       list[str]

    # Volume stats (from hook_patterns table)
    hook_count:           int
    percentage_share:     float
    avg_virality_score:   float
    max_virality_score:   float
    avg_confidence:       float

    # Trend stats
    prev_avg_share:       float
    change_pct:           float
    trend_direction:      str
    is_trending:          bool

    # Platform breakdown
    platform_breakdown:   dict

    # Week context
    week_number:          Optional[int] = None
    year:                 Optional[int] = None

    @classmethod
    def from_orm_with_meta(cls, pattern_row: Any, meta: Any) -> "PatternResponse":
        """
        Build a PatternResponse from a HookPattern model row + PatternMetadata.
        """
        return cls(
            hook_type=pattern_row.hook_type,
            display_name=meta.display_name,
            description=meta.description,
            psychological_engine=meta.psychological_engine,
            best_platforms=meta.best_platforms,
            hook_count=pattern_row.hook_count,
            percentage_share=pattern_row.percentage_share,
            avg_virality_score=pattern_row.avg_virality_score,
            max_virality_score=pattern_row.max_virality_score,
            avg_confidence=pattern_row.avg_confidence,
            prev_avg_share=pattern_row.prev_avg_share,
            change_pct=pattern_row.change_pct,
            trend_direction=pattern_row.trend_direction,
            is_trending=pattern_row.is_trending,
            platform_breakdown=pattern_row.platform_breakdown or {},
            week_number=pattern_row.week_number,
            year=pattern_row.year,
        )

    @classmethod
    def empty(cls, hook_type: str, meta: Any) -> "PatternResponse":
        """Returns an empty PatternResponse for a pattern with no data this week."""
        return cls(
            hook_type=hook_type,
            display_name=meta.display_name,
            description=meta.description,
            psychological_engine=meta.psychological_engine,
            best_platforms=meta.best_platforms,
            hook_count=0,
            percentage_share=0.0,
            avg_virality_score=0.0,
            max_virality_score=0.0,
            avg_confidence=0.0,
            prev_avg_share=0.0,
            change_pct=0.0,
            trend_direction="absent",
            is_trending=False,
            platform_breakdown={},
            week_number=None,
            year=None,
        )


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern List Response ─────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PatternListResponse(BaseModel):
    """Response for GET /v1/patterns."""
    patterns:        list[PatternResponse]
    week_number:     Optional[int]
    year:            Optional[int]
    total_patterns:  int
    trending_count:  int


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern Trending Response ─────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PatternTrendingResponse(BaseModel):
    """
    Response for GET /v1/patterns/trending.
    Separates rising and declining patterns for easy dashboard consumption.
    """
    week_number:    Optional[int]
    year:           Optional[int]
    rising:         list[PatternResponse]
    declining:      list[PatternResponse]
    new_this_week:  list[PatternResponse]
    total_trending: int


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern Detail Response (with examples) ───────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PatternDetailResponse(BaseModel):
    """
    Response for GET /v1/patterns/{hook_type}/examples.
    Full pattern metadata + real top-performing examples.
    """
    hook_type:            str
    display_name:         str
    description:          str
    psychological_engine: str
    when_to_use:          str
    example_phrases:      list[str]
    best_platforms:       list[str]
    avg_engagement_boost: str
    top_examples:         list[HookResponse]
    examples_count:       int
    week_number:          Optional[int] = None


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern History Response ──────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class PatternHistoryResponse(BaseModel):
    """
    Response for GET /v1/patterns/{hook_type}/history.
    Week-by-week time series data for a single pattern type.
    """
    hook_type:             str
    display_name:          str
    lookback_weeks:        int
    data_points:           list[dict]    # [{week_number, year, hook_count, ...}]
    total_weeks_with_data: int