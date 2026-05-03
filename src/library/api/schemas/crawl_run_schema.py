# src/library/api/schemas/crawl_run_schema.py
# ─────────────────────────────────────────────────────────────────────────────
# Pydantic schemas for crawl run monitoring API endpoints.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, computed_field


# ─────────────────────────────────────────────────────────────────────────────
# ── Base Crawl Run Schema ─────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class CrawlRunBase(BaseModel):
    """Shared fields for all crawl run schemas."""
    model_config = ConfigDict(from_attributes=True)

    id:                uuid.UUID
    platform:          str
    week_number:       int
    year:              int
    status:            str
    triggered_by:      str
    celery_task_id:    Optional[str]      = None
    started_at:        Optional[datetime] = None
    completed_at:      Optional[datetime] = None
    duration_seconds:  float


# ─────────────────────────────────────────────────────────────────────────────
# ── Standard List Response ────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class CrawlRunResponse(CrawlRunBase):
    """
    Standard crawl run representation for the list endpoint.
    Includes key volume counters but omits verbose fields.

    Returned by GET /v1/crawl-runs.
    """
    posts_crawled:       int
    hooks_extracted:     int
    hooks_classified:    int
    openai_cost_usd:     float
    error_message:       Optional[str] = None

    @computed_field
    @property
    def success_rate_pct(self) -> float:
        """Computed success rate based on model's property."""
        if not hasattr(self, "_success_rate"):
            return 0.0
        return self._success_rate

    @classmethod
    def from_orm(cls, run) -> "CrawlRunResponse":
        return cls.model_validate(run)


# ─────────────────────────────────────────────────────────────────────────────
# ── Detail Response ───────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class CrawlRunDetailResponse(CrawlRunBase):
    """
    Full crawl run detail including all counters, timing, and cost data.
    Returned by GET /v1/crawl-runs/{run_id}.
    """
    # Volume counters
    posts_discovered:       int
    posts_attempted:        int
    posts_crawled:          int
    posts_skipped_dedup:    int
    posts_failed:           int
    hooks_extracted:        int
    hooks_classified:       int
    hooks_below_threshold:  int
    hooks_embedded:         int

    # Cost
    openai_tokens_used:     int
    openai_cost_usd:        float

    # Timing breakdown
    stage_durations:        dict

    # Config snapshot
    config_snapshot:        dict

    # Error
    error_message:          Optional[str] = None

    # Timestamps
    created_at:             datetime
    updated_at:             datetime

    @computed_field
    @property
    def success_rate_pct(self) -> float:
        if self.posts_attempted == 0:
            return 0.0
        return round((self.posts_crawled / self.posts_attempted) * 100, 2)

    @computed_field
    @property
    def extraction_rate_pct(self) -> float:
        if self.posts_crawled == 0:
            return 0.0
        return round((self.hooks_extracted / self.posts_crawled) * 100, 2)

    @computed_field
    @property
    def cost_per_hook_usd(self) -> float:
        if self.hooks_classified == 0:
            return 0.0
        return round(self.openai_cost_usd / self.hooks_classified, 6)

    @classmethod
    def from_orm(cls, run) -> "CrawlRunDetailResponse":
        return cls.model_validate(run)


# ─────────────────────────────────────────────────────────────────────────────
# ── List Response Wrapper ─────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class CrawlRunListResponse(BaseModel):
    """Response envelope for GET /v1/crawl-runs."""
    runs:  list[CrawlRunResponse]
    total: int


# ─────────────────────────────────────────────────────────────────────────────
# ── Weekly Summary Response ───────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class WeeklySummaryResponse(BaseModel):
    """
    Aggregated pipeline statistics for a complete week.
    Returned by GET /v1/crawl-runs/weekly-summary.
    """
    week_number:              int
    year:                     int
    total_posts_crawled:      int
    total_hooks_extracted:    int
    total_hooks_classified:   int
    total_tokens_used:        int
    total_cost_usd:           float
    total_runs:               int

    @computed_field
    @property
    def cost_per_hook_usd(self) -> float:
        if self.total_hooks_classified == 0:
            return 0.0
        return round(self.total_cost_usd / self.total_hooks_classified, 6)

    @computed_field
    @property
    def hooks_per_post_ratio(self) -> float:
        if self.total_posts_crawled == 0:
            return 0.0
        return round(self.total_hooks_extracted / self.total_posts_crawled, 3)