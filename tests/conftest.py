# tests/conftest.py
# ─────────────────────────────────────────────────────────────────────────────
# Shared pytest fixtures for the Hook Mining Engine test suite.
#
# Provides:
#   - In-memory async database sessions (SQLite + aiosqlite)
#   - Pre-populated test data factories
#   - Mocked Redis client
#   - FastAPI test client
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="session")
def event_loop():
    """Create an event loop for the test session."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture
async def db_engine():
    """Create an in-memory SQLite async engine for testing."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
    )

    # Import Base and create all tables
    from src.library.models.base import Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    """Provide a transactional async database session for tests."""
    async_session_factory = sessionmaker(
        db_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with async_session_factory() as session:
        yield session
        await session.rollback()


@pytest_asyncio.fixture
async def api_client():
    """Create an async test client for the FastAPI app."""
    from src.library.api.main import create_app

    app = create_app()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


# ── Test data factories ──────────────────────────────────────────────────────


@pytest.fixture
def sample_hook_dict() -> dict:
    """Returns a sample hook dictionary for testing."""
    return {
        "id":                    uuid.uuid4(),
        "hook_text":             "Nobody tells you this about building a SaaS in 2025",
        "hook_hash":             "abc123def456",
        "hook_type":             "curiosity_gap",
        "platform":              "reddit",
        "post_url":              "https://reddit.com/r/startups/comments/test123",
        "post_title":            "My SaaS journey",
        "author":                "test_user",
        "raw_post_id":           uuid.uuid4(),
        "virality_score":        75.5,
        "classifier_confidence": 0.92,
        "emotional_trigger":     "curiosity",
        "value_promise":         "insider_knowledge",
        "published_at":          datetime.now(tz=timezone.utc),
        "crawled_at":            datetime.now(tz=timezone.utc),
        "week_number":           18,
        "crawl_year":            2025,
        "is_trending":           True,
        "is_emerging":           False,
        "engagement_metrics":    {"primary_metric": 500, "comment_count": 120},
    }


@pytest.fixture
def sample_raw_post_dict() -> dict:
    """Returns a sample raw post dictionary for testing."""
    return {
        "url":                "https://reddit.com/r/marketing/comments/test456",
        "url_fingerprint":    "sha256_fingerprint_here",
        "title":              "How I grew my newsletter to 10K subscribers",
        "body":               "In 2023, I started a newsletter from scratch. Here's exactly what I did...",
        "platform":           "reddit",
        "author":             "newsletter_guru",
        "published_at":       datetime.now(tz=timezone.utc),
        "crawled_at":         datetime.now(tz=timezone.utc),
        "primary_metric":     350,
        "engagement_metrics": {"upvotes": 350, "comments": 85},
        "is_self_post":       True,
        "processing_state":   "raw",
        "tags":               ["marketing", "newsletter"],
        "language":           "en",
    }
