# src/library/api/schemas/hook_schema.py
# ─────────────────────────────────────────────────────────────────────────────
# Pydantic request/response schemas for all hook-related API endpoints.
#
# Separation of concerns:
# - SQLAlchemy models (models/hook.py) define the database schema
# - Pydantic schemas (this file) define the API contract
# - We never expose SQLAlchemy model instances directly in responses
#
# Schema hierarchy:
# HookBase           → shared fields
# HookResponse       → standard list/detail response
# HookDetailResponse → extended response with classifier reasoning
# SemanticSearchRequest  → POST /hooks/search request body
# SemanticSearchResponse → POST /hooks/search response
# HookListResponse   → paginated list response
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ─────────────────────────────────────────────────────────────────────────────
# ── Base Hook Schema ──────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class HookBase(BaseModel):
    """
    Shared fields for all hook response schemas.
    All fields map directly to Hook model columns.
    """
    model_config = ConfigDict(from_attributes=True)

    id:                     uuid.UUID
    hook_text:              str
    hook_type:              Optional[str]  = None
    emotional_trigger:      Optional[str]  = None
    value_promise:          Optional[str]  = None
    platform:               str
    virality_score:         float
    classifier_confidence:  float
    hook_signal_score:      float
    char_count:             int
    word_count:             int
    is_trending:            bool
    is_emerging:            bool
    week_number:            int
    crawl_year:             int
    published_at:           datetime
    crawled_at:             datetime


# ─────────────────────────────────────────────────────────────────────────────
# ── Standard Hook Response (used in list views) ───────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class HookResponse(HookBase):
    """
    Standard hook representation for list endpoints.
    Excludes verbose fields (reasoning, raw metrics) for performance.

    Returned by:
    - GET /v1/hooks  (list)
    - POST /v1/hooks/search  (search results)
    - GET /v1/patterns/{type}/examples
    """
    post_url:  str
    post_title: str
    author:    str
    cluster_id: Optional[str] = None

    @classmethod
    def from_orm(cls, hook) -> "HookResponse":
        return cls.model_validate(hook)

    @property
    def score_band(self) -> str:
        """Human-readable score band (exceptional/very_high/high/etc.)"""
        if self.virality_score >= 90:
            return "exceptional"
        if self.virality_score >= 80:
            return "very_high"
        if self.virality_score >= 70:
            return "high"
        if self.virality_score >= 60:
            return "above_threshold"
        return "moderate"


# ─────────────────────────────────────────────────────────────────────────────
# ── Detail Hook Response (single hook view) ───────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class HookDetailResponse(HookBase):
    """
    Extended hook response for the single-hook detail endpoint.
    Adds classifier reasoning, engagement metrics, and extraction metadata.

    Returned by:
    - GET /v1/hooks/{hook_id}
    """
    post_url:               str
    post_title:             str
    author:                 str
    classifier_reasoning:   Optional[str]  = None
    extraction_source:      str
    engagement_metrics:     dict           = Field(default_factory=dict)
    raw_post_id:            uuid.UUID
    crawl_run_id:           Optional[uuid.UUID] = None
    cluster_id:             Optional[str]  = None
    is_classified:          bool           = False
    is_embedded:            bool           = False

    @classmethod
    def from_orm(cls, hook) -> "HookDetailResponse":
        data = cls.model_validate(hook)
        data.is_classified = hook.hook_type is not None
        data.is_embedded   = hook.embedding is not None
        return data


# ─────────────────────────────────────────────────────────────────────────────
# ── Paginated List Response ───────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class HookListResponse(BaseModel):
    """
    Paginated list response for GET /v1/hooks.

    Standard envelope:
    {
        "items": [...],
        "total": 847,
        "page": 1,
        "page_size": 20,
        "total_pages": 43,
        "has_next": true,
        "has_prev": false
    }
    """
    items:       list[HookResponse]
    total:       int
    page:        int
    page_size:   int
    total_pages: int
    has_next:    bool
    has_prev:    bool


# ─────────────────────────────────────────────────────────────────────────────
# ── Semantic Search Request / Response ───────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class SemanticSearchRequest(BaseModel):
    """
    Request body for POST /v1/hooks/search.

    The query text is embedded and compared against all hooks
    using pgvector cosine similarity.
    """
    query: str = Field(
        ...,
        min_length=5,
        max_length=500,
        description="Text to find semantically similar hooks for",
        examples=["I went from broke to $50K MRR in 12 months"],
    )

    top_k: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Number of similar hooks to return",
    )

    min_virality_score: float = Field(
        default=60.0,
        ge=0.0,
        le=100.0,
        description="Minimum virality score for returned hooks",
    )

    platform: Optional[str] = Field(
        default=None,
        description="Optionally restrict results to a specific platform",
    )

    hook_type: Optional[str] = Field(
        default=None,
        description="Optionally restrict results to a specific hook type",
    )

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        valid = {"reddit", "hackernews", "linkedin", "twitter"}
        if v.lower() not in valid:
            raise ValueError(f"Invalid platform. Must be one of: {sorted(valid)}")
        return v.lower()

    @field_validator("hook_type")
    @classmethod
    def validate_hook_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        from src.classifier.pattern_taxonomy import HookPattern
        valid = {p.value for p in HookPattern}
        if v.lower() not in valid:
            raise ValueError(f"Invalid hook_type. Must be one of: {sorted(valid)}")
        return v.lower()


class SemanticSearchResult(BaseModel):
    """A single semantic search result with its similarity score."""
    hook:             HookResponse
    similarity_score: float = Field(
        ..., ge=0.0, le=1.0,
        description="Cosine similarity score (1.0 = identical meaning)",
    )


class SemanticSearchResponse(BaseModel):
    """Response for POST /v1/hooks/search."""
    query:         str
    total_results: int
    results:       list[SemanticSearchResult]