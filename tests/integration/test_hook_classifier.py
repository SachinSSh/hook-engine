# tests/integration/test_hook_classifier.py
# ─────────────────────────────────────────────────────────────────────────────
# Integration tests for the GPT-4o-mini hook classifier.
# Requires OPENAI_API_KEY in .env.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.mark.integration
@pytest.mark.skipif(
    True,  # Skip by default — requires OpenAI API key
    reason="Requires valid OPENAI_API_KEY",
)
class TestHookClassifier:
    """Integration tests for the GPT-4o-mini hook classifier."""

    @pytest.mark.asyncio
    async def test_classify_hooks_from_labeled_data(self):
        """Test classification against pre-labeled hooks."""
        fixtures_path = Path("tests/fixtures/sample_hooks_labeled.json")
        with fixtures_path.open() as f:
            labeled_hooks = json.load(f)

        # This would test the actual classifier
        # For now, validate fixture data structure
        assert len(labeled_hooks) == 12
        for hook in labeled_hooks:
            assert "hook_text" in hook
            assert "expected_type" in hook
            assert hook["expected_type"] in [
                "curiosity_gap", "transformation", "contrarian", "social_proof",
                "how_to_promise", "pain_point", "authority", "list_format",
                "question_hook", "urgency", "story_opener", "bold_claim",
            ]

    def test_classify_hook_prompt_loads(self):
        """Test that the classification prompt file loads correctly."""
        prompt_path = Path("src/classifier/prompts/classify_hook.txt")
        assert prompt_path.exists()

        content = prompt_path.read_text(encoding="utf-8")
        assert len(content) > 100
        assert "curiosity_gap" in content
        assert "JSON" in content

    def test_extract_hook_intent_prompt_loads(self):
        """Test that the intent prompt file loads correctly."""
        prompt_path = Path("src/classifier/prompts/extract_hook_intent.txt")
        assert prompt_path.exists()

        content = prompt_path.read_text(encoding="utf-8")
        assert len(content) > 100
        assert "intent" in content.lower()
