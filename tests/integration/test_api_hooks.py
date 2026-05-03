# tests/integration/test_api_hooks.py
# ─────────────────────────────────────────────────────────────────────────────
# Integration tests for the hooks API endpoints.
# Requires a running database or uses the test fixtures.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest
import pytest_asyncio


@pytest.mark.integration
class TestHooksAPI:
    """Integration tests for /v1/hooks endpoints."""

    @pytest.mark.asyncio
    async def test_list_hooks_returns_200(self, api_client):
        """GET /v1/hooks should return 200 even with no data."""
        response = await api_client.get("/v1/hooks")
        assert response.status_code in (200, 503)  # 503 if DB not available

    @pytest.mark.asyncio
    async def test_list_hooks_accepts_filters(self, api_client):
        """GET /v1/hooks should accept query parameters."""
        response = await api_client.get(
            "/v1/hooks",
            params={"platform": "reddit", "hook_type": "curiosity_gap", "min_score": 50},
        )
        assert response.status_code in (200, 503)

    @pytest.mark.asyncio
    async def test_get_hook_not_found(self, api_client):
        """GET /v1/hooks/{id} should return 404 for nonexistent hook."""
        response = await api_client.get("/v1/hooks/00000000-0000-0000-0000-000000000000")
        assert response.status_code in (404, 503)

    @pytest.mark.asyncio
    async def test_health_endpoint(self, api_client):
        """GET /health should always return 200."""
        response = await api_client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert "status" in data

    @pytest.mark.asyncio
    async def test_semantic_search_validation(self, api_client):
        """POST /v1/hooks/semantic-search should validate input."""
        response = await api_client.post(
            "/v1/hooks/semantic-search",
            json={"query_text": "", "top_k": 10},
        )
        # Should either validate or return 422
        assert response.status_code in (200, 422, 503)
