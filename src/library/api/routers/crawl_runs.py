# src/library/api/routers/crawl_runs.py
# ─────────────────────────────────────────────────────────────────────────────
# FastAPI router for crawl run monitoring endpoints.
#
# Endpoints:
#   GET /v1/crawl-runs              List recent crawl runs
#   GET /v1/crawl-runs/{run_id}     Single crawl run detail
#   GET /v1/crawl-runs/{run_id}/stats  Aggregated stats for one run
#   GET /v1/crawl-runs/weekly-summary  Aggregate stats for a whole week
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from src.library.api.dependencies import PatternRepo
from src.library.api.schemas.crawl_run_schema import (
    CrawlRunDetailResponse,
    CrawlRunListResponse,
    CrawlRunResponse,
    WeeklySummaryResponse,
)

router = APIRouter()


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/crawl-runs
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/crawl-runs",
    response_model=CrawlRunListResponse,
    summary="List recent crawl runs",
    description=(
        "Returns recent pipeline execution records. "
        "Each record shows what was crawled, how many hooks were extracted, "
        "API costs, and whether the run succeeded."
    ),
)
async def list_crawl_runs(
    repo:     PatternRepo,
    platform: Optional[str] = Query(
        default=None,
        description="Filter by platform: reddit | hackernews | linkedin | twitter",
    ),
    status:   Optional[str] = Query(
        default=None,
        description="Filter by status: pending | running | completed | failed | partial",
    ),
    limit:    int            = Query(
        default=20, ge=1, le=100,
        description="Maximum number of runs to return",
    ),
) -> CrawlRunListResponse:
    """
    Returns recent crawl run records for pipeline monitoring.

    Use this to verify:
    - Did this week's crawl complete successfully?
    - How many posts/hooks were processed?
    - Were there any failures?
    - What did the OpenAI classification cost?
    """
    runs = await repo.get_recent_crawl_runs(
        platform=platform,
        status=status,
        limit=limit,
    )

    return CrawlRunListResponse(
        runs=[CrawlRunResponse.from_orm(run) for run in runs],
        total=len(runs),
    )


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/crawl-runs/weekly-summary
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/crawl-runs/weekly-summary",
    response_model=WeeklySummaryResponse,
    summary="Get aggregated stats for a whole week",
    description=(
        "Returns aggregated statistics across ALL crawl runs for a given week. "
        "Includes total posts, hooks, tokens used, and estimated cost."
    ),
)
async def get_weekly_summary(
    repo:        PatternRepo,
    week_number: int = Query(..., ge=1, le=53, description="ISO week number"),
    year:        int = Query(..., ge=2024,      description="4-digit year"),
) -> WeeklySummaryResponse:
    """
    Aggregated pipeline stats for a complete week across all platforms.

    Returns:
    - total_posts_crawled: Combined posts from all platform crawls
    - total_hooks_extracted: Hooks that passed extraction + virality filter
    - total_hooks_classified: Hooks classified by GPT-4o-mini
    - total_tokens_used: OpenAI API tokens consumed
    - total_cost_usd: Estimated API cost for the week
    - total_runs: Number of individual crawl runs (one per platform)
    """
    summary = await repo.get_run_stats_summary(
        week_number=week_number,
        year=year,
    )

    if not summary:
        raise HTTPException(
            status_code=404,
            detail=f"No crawl run data found for week {week_number}/{year}.",
        )

    return WeeklySummaryResponse(**summary)


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/crawl-runs/{run_id}
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/crawl-runs/{run_id}",
    response_model=CrawlRunDetailResponse,
    summary="Get single crawl run detail",
    description="Returns full detail for a single crawl run including per-stage timing.",
)
async def get_crawl_run(
    run_id: uuid.UUID,
    repo:   PatternRepo,
) -> CrawlRunDetailResponse:
    """
    Full detail view for a single crawl run.

    Includes:
    - Volume counters (posts discovered → crawled → extracted → classified)
    - Per-stage timing breakdown (discovery, crawl, extract, classify, embed)
    - Cost tracking (tokens used, estimated USD cost)
    - Error message if the run failed
    - Configuration snapshot at run time
    """
    run = await repo.get_crawl_run_by_id(run_id)

    if run is None:
        raise HTTPException(
            status_code=404,
            detail=f"Crawl run '{run_id}' not found.",
        )

    return CrawlRunDetailResponse.from_orm(run)


# ─────────────────────────────────────────────────────────────────────────────
# GET /v1/crawl-runs/{run_id}/stats
# ─────────────────────────────────────────────────────────────────────────────

@router.get(
    "/crawl-runs/{run_id}/stats",
    summary="Get computed stats for a crawl run",
    description=(
        "Returns computed statistics for a crawl run: "
        "success rate, extraction rate, classification rate, cost per hook."
    ),
)
async def get_crawl_run_stats(
    run_id: uuid.UUID,
    repo:   PatternRepo,
) -> dict:
    """
    Computed efficiency metrics for a single crawl run.

    Derived metrics:
    - success_rate: % of attempted posts that were successfully crawled
    - extraction_rate: % of crawled posts that yielded a valid hook
    - classification_rate: % of extracted hooks that were classified
    - dedup_rate: % of discovered posts skipped by bloom filter
    - cost_per_hook: OpenAI cost in USD per classified hook
    """
    run = await repo.get_crawl_run_by_id(run_id)

    if run is None:
        raise HTTPException(
            status_code=404,
            detail=f"Crawl run '{run_id}' not found.",
        )

    cost_per_hook = (
        round(run.openai_cost_usd / run.hooks_classified, 6)
        if run.hooks_classified > 0
        else 0.0
    )

    dedup_rate = (
        round((run.posts_skipped_dedup / run.posts_discovered) * 100, 2)
        if run.posts_discovered > 0
        else 0.0
    )

    classification_rate = (
        round((run.hooks_classified / run.hooks_extracted) * 100, 2)
        if run.hooks_extracted > 0
        else 0.0
    )

    return {
        "run_id":              str(run.id),
        "platform":            run.platform,
        "status":              run.status,
        "success_rate_pct":    run.success_rate,
        "extraction_rate_pct": run.extraction_rate,
        "classification_rate_pct": classification_rate,
        "dedup_rate_pct":      dedup_rate,
        "cost_per_hook_usd":   cost_per_hook,
        "total_cost_usd":      run.openai_cost_usd,
        "duration_seconds":    run.duration_seconds,
        "stage_durations":     run.stage_durations,
    }