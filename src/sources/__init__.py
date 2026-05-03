# src/sources/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Data sources package for the Hook Mining Engine.
#
# Each source module implements the BaseSource interface to provide
# platform-specific viral post discovery. The SourceRegistry manages
# lazy initialization and health-aware source selection.
#
# Available sources:
#   RedditSource       — PRAW-based Reddit API
#   HackerNewsSource   — Algolia HN Search API (no auth)
#   LinkedInSource     — RapidAPI LinkedIn Data API
#   TwitterSource      — Twitter API v2 (Bearer Token)
# ─────────────────────────────────────────────────────────────────────────────

from src.sources.base_source import BaseSource, EngagementMetrics, RawPostCandidate
from src.sources.source_registry import SourceRegistry

__all__ = [
    "BaseSource",
    "EngagementMetrics",
    "RawPostCandidate",
    "SourceRegistry",
]
