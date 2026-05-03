# src/classifier/trend_detector.py
# ─────────────────────────────────────────────────────────────────────────────
# Weekly trend detection for hook pattern frequency changes.
#
# Compares this week's hook pattern distribution against a rolling average
# of the past N weeks to detect:
# 1. Rising patterns (frequency increase > TREND_RISING_THRESHOLD)
# 2. Declining patterns (frequency decrease > threshold)
# 3. Stable patterns (within normal variation band)
#
# Output: TrendReport written to hook_patterns table and used by:
# - The dashboard's "Trending Patterns" page
# - The /patterns/trending API endpoint
# - Alerting (if a major shift happens)
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from config.settings import get_settings
from src.classifier.pattern_taxonomy import HookPattern
from src.utils.db import get_db_session
from src.utils.observability import TRENDING_PATTERNS_COUNT

logger = logging.getLogger("hook_mining.classifier")


# ── Trend result dataclasses ──────────────────────────────────────────────────

@dataclass
class PatternTrendData:
    """
    Trend data for a single hook pattern type in a single week.
    """
    hook_type:          str
    week_number:        int
    hook_count:         int              # Absolute count this week
    percentage_share:   float            # This pattern's % of all hooks this week
    avg_virality_score: float            # Average virality score for this pattern
    prev_avg_share:     float            # Rolling average share from lookback period
    change_pct:         float            # % change vs rolling average
    trend_direction:    str              # "rising" | "declining" | "stable" | "new"
    is_trending:        bool             # True if abs(change_pct) >= threshold


@dataclass
class TrendReport:
    """
    Complete trend analysis report for one week.
    Written to the hook_patterns table.
    """
    week_number:        int
    year:               int
    total_hooks:        int
    pattern_trends:     list[PatternTrendData]
    trending_up:        list[str]        # Pattern names rising this week
    trending_down:      list[str]        # Pattern names declining this week
    new_patterns:       list[str]        # Patterns not seen in prior weeks
    generated_at:       datetime         = field(default_factory=lambda: datetime.now(tz=timezone.utc))
    lookback_weeks:     int              = 4

    @property
    def top_rising_pattern(self) -> Optional[str]:
        """Returns the pattern with the highest positive change %."""
        if not self.trending_up:
            return None
        rising = [p for p in self.pattern_trends if p.hook_type in self.trending_up]
        if not rising:
            return None
        return max(rising, key=lambda p: p.change_pct).hook_type

    @property
    def summary_dict(self) -> dict:
        return {
            "week_number":     self.week_number,
            "year":            self.year,
            "total_hooks":     self.total_hooks,
            "trending_up":     self.trending_up,
            "trending_down":   self.trending_down,
            "new_patterns":    self.new_patterns,
            "top_rising":      self.top_rising_pattern,
            "generated_at":    self.generated_at.isoformat(),
        }


# ── Trend Detector ────────────────────────────────────────────────────────────

class TrendDetector:
    """
    Detects week-over-week changes in hook pattern frequency.

    The trend detection is purely statistical:
    - Computes this week's pattern distribution (% share of all hooks)
    - Computes the rolling average distribution over the past N weeks
    - Flags patterns where change exceeds TREND_RISING_THRESHOLD (default: 30%)
    - Writes results to the hook_patterns table for API consumption

    This runs once per week after all classification is complete —
    triggered by the Celery beat schedule on Monday morning.
    """

    def __init__(self):
        self.settings         = get_settings()
        self.rising_threshold = self.settings.TREND_RISING_THRESHOLD
        self.lookback_weeks   = self.settings.TREND_LOOKBACK_WEEKS

    async def compute_trends(
        self,
        week_number: int,
        year:        int,
    ) -> TrendReport:
        """
        Compute trend analysis for the given week.

        Args:
            week_number: ISO week number (1–53)
            year:        4-digit year

        Returns:
            TrendReport with full pattern trend data.
        """
        logger.info(
            "Computing hook pattern trends",
            extra={"week_number": week_number, "year": year},
        )

        async with get_db_session() as session:
            # ── Get this week's distribution ──────────────────────────────────
            current_dist = await self._get_week_distribution(
                session=session,
                week_number=week_number,
                year=year,
            )

            # ── Get rolling average distribution ──────────────────────────────
            rolling_avg = await self._get_rolling_average(
                session=session,
                current_week=week_number,
                current_year=year,
                lookback_weeks=self.lookback_weeks,
            )

            total_hooks = sum(current_dist.values())

            # ── Compute per-pattern trends ────────────────────────────────────
            pattern_trends: list[PatternTrendData] = []
            trending_up:    list[str]              = []
            trending_down:  list[str]              = []
            new_patterns:   list[str]              = []

            for pattern in HookPattern:
                ptype = pattern.value

                current_count  = current_dist.get(ptype, {}).get("count", 0)
                current_share  = current_dist.get(ptype, {}).get("share", 0.0)
                current_avg_vs = current_dist.get(ptype, {}).get("avg_virality", 0.0)
                prior_share    = rolling_avg.get(ptype, 0.0)

                # Determine trend direction
                if current_count == 0:
                    direction    = "absent"
                    change_pct   = 0.0
                    is_trending  = False
                elif prior_share == 0.0:
                    direction    = "new"
                    change_pct   = 100.0
                    is_trending  = True
                    new_patterns.append(ptype)
                else:
                    change_pct = ((current_share - prior_share) / prior_share) * 100

                    if change_pct >= (self.rising_threshold * 100):
                        direction   = "rising"
                        is_trending = True
                        trending_up.append(ptype)
                    elif change_pct <= -(self.rising_threshold * 100):
                        direction   = "declining"
                        is_trending = True
                        trending_down.append(ptype)
                    else:
                        direction   = "stable"
                        is_trending = False

                trend_data = PatternTrendData(
                    hook_type=ptype,
                    week_number=week_number,
                    hook_count=current_count,
                    percentage_share=round(current_share * 100, 2),
                    avg_virality_score=round(current_avg_vs, 2),
                    prev_avg_share=round(prior_share * 100, 2),
                    change_pct=round(change_pct, 2),
                    trend_direction=direction,
                    is_trending=is_trending,
                )
                pattern_trends.append(trend_data)

            # Sort by absolute change magnitude
            pattern_trends.sort(key=lambda p: abs(p.change_pct), reverse=True)

            # Update Prometheus gauge
            TRENDING_PATTERNS_COUNT.set(len(trending_up) + len(new_patterns))

            # ── Persist to hook_patterns table ────────────────────────────────
            await self._persist_trend_data(
                session=session,
                pattern_trends=pattern_trends,
                week_number=week_number,
                year=year,
            )

            report = TrendReport(
                week_number=week_number,
                year=year,
                total_hooks=total_hooks,
                pattern_trends=pattern_trends,
                trending_up=trending_up,
                trending_down=trending_down,
                new_patterns=new_patterns,
                lookback_weeks=self.lookback_weeks,
            )

            logger.info(
                "Trend report generated",
                extra={
                    "week_number":   week_number,
                    "total_hooks":   total_hooks,
                    "trending_up":   trending_up,
                    "trending_down": trending_down,
                    "new_patterns":  new_patterns,
                },
            )

            return report

    async def _get_week_distribution(
        self,
        session:     AsyncSession,
        week_number: int,
        year:        int,
    ) -> dict[str, dict]:
        """
        Get this week's hook type distribution.
        Returns: {hook_type: {count, share, avg_virality}}
        """
        query = text("""
            WITH weekly_counts AS (
                SELECT
                    hook_type,
                    COUNT(*)                         AS hook_count,
                    AVG(virality_score)              AS avg_virality,
                    COUNT(*) * 1.0 / SUM(COUNT(*)) OVER () AS share
                FROM hooks
                WHERE
                    week_number = :week_number
                    AND EXTRACT(YEAR FROM crawled_at) = :year
                GROUP BY hook_type
            )
            SELECT hook_type, hook_count, avg_virality, share
            FROM weekly_counts
            ORDER BY hook_count DESC
        """)

        result = await session.execute(
            query,
            {"week_number": week_number, "year": year},
        )

        distribution = {}
        for row in result.fetchall():
            distribution[row.hook_type] = {
                "count":       int(row.hook_count),
                "share":       float(row.share),
                "avg_virality": float(row.avg_virality or 0),
            }

        return distribution

    async def _get_rolling_average(
        self,
        session:        AsyncSession,
        current_week:   int,
        current_year:   int,
        lookback_weeks: int,
    ) -> dict[str, float]:
        """
        Get rolling average share for each hook type over the past N weeks.
        Returns: {hook_type: avg_share_fraction}
        """
        min_week = max(1, current_week - lookback_weeks)

        query = text("""
            WITH weekly_totals AS (
                SELECT
                    week_number,
                    EXTRACT(YEAR FROM crawled_at) AS year,
                    COUNT(*) AS total_count
                FROM hooks
                WHERE
                    week_number BETWEEN :min_week AND :max_week
                    AND EXTRACT(YEAR FROM crawled_at) = :year
                GROUP BY week_number, EXTRACT(YEAR FROM crawled_at)
            ),
            weekly_type_counts AS (
                SELECT
                    h.week_number,
                    h.hook_type,
                    COUNT(*) AS type_count
                FROM hooks h
                WHERE
                    h.week_number BETWEEN :min_week AND :max_week
                    AND EXTRACT(YEAR FROM h.crawled_at) = :year
                GROUP BY h.week_number, h.hook_type
            )
            SELECT
                wtc.hook_type,
                AVG(wtc.type_count * 1.0 / wt.total_count) AS avg_share
            FROM weekly_type_counts wtc
            JOIN weekly_totals wt
                ON wtc.week_number = wt.week_number
            GROUP BY wtc.hook_type
        """)

        result = await session.execute(
            query,
            {
                "min_week": min_week,
                "max_week": current_week - 1,   # Exclude current week
                "year":     current_year,
            },
        )

        return {
            row.hook_type: float(row.avg_share)
            for row in result.fetchall()
        }

    async def _persist_trend_data(
        self,
        session:        AsyncSession,
        pattern_trends: list[PatternTrendData],
        week_number:    int,
        year:           int,
    ) -> None:
        """
        Write trend data to the hook_patterns table.
        Uses UPSERT to handle re-runs of the trend job.
        """
        for trend in pattern_trends:
            upsert_query = text("""
                INSERT INTO hook_patterns (
                    hook_type,
                    week_number,
                    year,
                    hook_count,
                    percentage_share,
                    avg_virality_score,
                    prev_avg_share,
                    change_pct,
                    trend_direction,
                    is_trending,
                    updated_at
                )
                VALUES (
                    :hook_type, :week_number, :year, :hook_count,
                    :percentage_share, :avg_virality_score, :prev_avg_share,
                    :change_pct, :trend_direction, :is_trending, NOW()
                )
                ON CONFLICT (hook_type, week_number, year)
                DO UPDATE SET
                    hook_count          = EXCLUDED.hook_count,
                    percentage_share    = EXCLUDED.percentage_share,
                    avg_virality_score  = EXCLUDED.avg_virality_score,
                    prev_avg_share      = EXCLUDED.prev_avg_share,
                    change_pct          = EXCLUDED.change_pct,
                    trend_direction     = EXCLUDED.trend_direction,
                    is_trending         = EXCLUDED.is_trending,
                    updated_at          = NOW()
            """)

            await session.execute(
                upsert_query,
                {
                    "hook_type":           trend.hook_type,
                    "week_number":         week_number,
                    "year":                year,
                    "hook_count":          trend.hook_count,
                    "percentage_share":    trend.percentage_share,
                    "avg_virality_score":  trend.avg_virality_score,
                    "prev_avg_share":      trend.prev_avg_share,
                    "change_pct":          trend.change_pct,
                    "trend_direction":     trend.trend_direction,
                    "is_trending":         trend.is_trending,
                },
            )

        logger.info(
            "Trend data persisted",
            extra={"patterns_written": len(pattern_trends), "week_number": week_number},
        )