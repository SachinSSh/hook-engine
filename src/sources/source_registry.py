# src/sources/source_registry.py
# ─────────────────────────────────────────────────────────────────────────────
# Registry for all active data sources.
# The pipeline calls get_enabled_sources() to get all configured, enabled,
# and credential-validated source instances.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import logging
from typing import Type

from config.settings import Platform, get_settings
from src.sources.base_source import BaseSource

logger = logging.getLogger("hook_mining.sources")


# ── Lazy imports to avoid circular dependency on settings at module load ───────

def _get_reddit_source():
    from src.sources.reddit_source import RedditSource
    return RedditSource

def _get_hackernews_source():
    from src.sources.hackernews_source import HackerNewsSource
    return HackerNewsSource

def _get_linkedin_source():
    from src.sources.linkedin_source import LinkedInSource
    return LinkedInSource

def _get_twitter_source():
    from src.sources.twitter_source import TwitterSource
    return TwitterSource


# ── Source class registry ──────────────────────────────────────────────────────

_SOURCE_CLASS_MAP: dict[Platform, callable] = {
    Platform.REDDIT:     _get_reddit_source,
    Platform.HACKERNEWS: _get_hackernews_source,
    Platform.LINKEDIN:   _get_linkedin_source,
    Platform.TWITTER:    _get_twitter_source,
}


# ── Registry class ────────────────────────────────────────────────────────────

class SourceRegistry:
    """
    Manages instantiation and validation of all data sources.

    Responsibilities:
    1. Instantiates source classes based on PLATFORMS_ENABLED setting
    2. Validates credentials for each enabled source at startup
    3. Provides access to validated source instances for the pipeline
    4. Reports which sources are healthy / degraded

    Usage:
        registry = SourceRegistry()
        await registry.initialize()

        sources = registry.get_enabled_sources()
        for source in sources:
            candidates = await source.discover_viral_posts(limit=250)
    """

    def __init__(self):
        self.settings  = get_settings()
        self._sources: dict[Platform, BaseSource] = {}
        self._healthy:  dict[Platform, bool]       = {}
        self._initialized: bool = False

    async def initialize(self) -> None:
        """
        Initialize and validate all enabled sources.

        For each enabled platform:
        1. Instantiates the source class
        2. Calls validate_credentials() — fails fast if API keys are missing
        3. Calls health_check() — marks source as healthy/degraded
        4. Logs initialization summary

        This should be called once at application startup.
        Raises ValueError if a critical source fails credential validation.
        """
        if self._initialized:
            logger.warning("SourceRegistry.initialize() called more than once. Skipping.")
            return

        enabled_platforms = self.settings.enabled_platforms
        logger.info(
            "Initializing source registry",
            extra={"enabled_platforms": [p.value for p in enabled_platforms]},
        )

        for platform in enabled_platforms:
            await self._initialize_source(platform)

        self._initialized = True
        self._log_summary()

    async def _initialize_source(self, platform: Platform) -> None:
        """Initialize a single source — validates credentials and checks health."""
        source_class_factory = _SOURCE_CLASS_MAP.get(platform)

        if source_class_factory is None:
            logger.error(
                "No source class registered for platform",
                extra={"platform": platform.value},
            )
            self._healthy[platform] = False
            return

        try:
            SourceClass: Type[BaseSource] = source_class_factory()
            source: BaseSource = SourceClass()

            # Validate credentials — raises on misconfiguration
            await source.validate_credentials()
            logger.info(
                "Source credentials validated",
                extra={"platform": platform.value},
            )

            # Run health check — marks source status
            is_healthy = await source.health_check()
            self._sources[platform] = source
            self._healthy[platform] = is_healthy

            if not is_healthy:
                logger.warning(
                    "Source initialized but health check failed",
                    extra={"platform": platform.value},
                )

        except (ValueError, KeyError) as exc:
            # Misconfiguration — API key missing or wrong format
            logger.error(
                "Source credential validation failed",
                extra={"platform": platform.value, "error": str(exc)},
            )
            self._healthy[platform] = False

        except (ConnectionError, TimeoutError) as exc:
            # API unreachable — source still registered, marked as degraded
            logger.warning(
                "Source health check failed (API unreachable) — source will be skipped",
                extra={"platform": platform.value, "error": str(exc)},
            )
            self._healthy[platform] = False

        except Exception as exc:
            logger.exception(
                "Unexpected error initializing source",
                extra={"platform": platform.value, "error": str(exc)},
            )
            self._healthy[platform] = False

    def get_enabled_sources(
        self,
        healthy_only: bool = True,
    ) -> list[BaseSource]:
        """
        Returns list of initialized source instances.

        Args:
            healthy_only: If True (default), only return sources that
                          passed their health check. Set False to include
                          degraded sources (useful for debugging).

        Returns:
            List of BaseSource instances, ordered by platform enum value.
        """
        if not self._initialized:
            raise RuntimeError(
                "SourceRegistry not initialized. "
                "Call await registry.initialize() first."
            )

        return [
            source
            for platform, source in sorted(
                self._sources.items(),
                key=lambda x: x[0].value
            )
            if not healthy_only or self._healthy.get(platform, False)
        ]

    def get_source(self, platform: Platform) -> BaseSource | None:
        """
        Returns the source instance for a specific platform.
        Returns None if the platform is not registered or not healthy.
        """
        return self._sources.get(platform)

    def is_healthy(self, platform: Platform) -> bool:
        """Returns True if the given platform's source is healthy."""
        return self._healthy.get(platform, False)

    async def refresh_health_checks(self) -> dict[Platform, bool]:
        """
        Re-runs health checks on all registered sources.
        Called periodically by the pipeline to detect recovered/degraded sources.

        Returns:
            Dict mapping Platform → is_healthy bool.
        """
        results: dict[Platform, bool] = {}

        health_tasks = {
            platform: source.health_check()
            for platform, source in self._sources.items()
        }

        for platform, coro in health_tasks.items():
            try:
                is_healthy = await coro
                self._healthy[platform] = is_healthy
                results[platform]       = is_healthy
            except Exception as exc:
                logger.warning(
                    "Health check refresh failed",
                    extra={"platform": platform.value, "error": str(exc)},
                )
                self._healthy[platform] = False
                results[platform]       = False

        return results

    def get_health_summary(self) -> dict[str, dict]:
        """
        Returns a full health summary for all registered sources.
        Used by the /health API endpoint.
        """
        return {
            platform.value: {
                "registered": platform in self._sources,
                "healthy":    self._healthy.get(platform, False),
                "class":      type(self._sources[platform]).__name__
                              if platform in self._sources else None,
            }
            for platform in self.settings.enabled_platforms
        }

    def _log_summary(self) -> None:
        """Log initialization summary."""
        total   = len(self._sources)
        healthy = sum(1 for v in self._healthy.values() if v)

        logger.info(
            "Source registry initialized",
            extra={
                "total_sources":   total,
                "healthy_sources": healthy,
                "degraded_sources": total - healthy,
                "platforms": {
                    p.value: "✅ healthy" if self._healthy.get(p) else "⚠️  degraded"
                    for p in self._sources
                },
            },
        )


# ── Module-level singleton ────────────────────────────────────────────────────

_registry: SourceRegistry | None = None


def get_source_registry() -> SourceRegistry:
    """
    Returns the global SourceRegistry singleton.
    Must call await registry.initialize() before using.
    """
    global _registry
    if _registry is None:
        _registry = SourceRegistry()
    return _registry