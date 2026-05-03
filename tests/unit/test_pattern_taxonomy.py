# tests/unit/test_pattern_taxonomy.py
# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for the hook pattern taxonomy.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest

from src.classifier.pattern_taxonomy import HookPattern, get_pattern_metadata


class TestHookPattern:
    """Tests for the HookPattern enum."""

    def test_has_12_patterns(self):
        assert len(HookPattern) == 12

    def test_all_patterns_have_values(self):
        expected = [
            "curiosity_gap", "transformation", "contrarian", "social_proof",
            "how_to_promise", "pain_point", "authority", "list_format",
            "question_hook", "urgency", "story_opener", "bold_claim",
        ]
        actual = [p.value for p in HookPattern]
        assert sorted(actual) == sorted(expected)

    def test_pattern_from_value(self):
        p = HookPattern("curiosity_gap")
        assert p == HookPattern.CURIOSITY_GAP

    def test_invalid_pattern_raises(self):
        with pytest.raises(ValueError):
            HookPattern("not_a_pattern")


class TestGetPatternMetadata:
    """Tests for get_pattern_metadata()."""

    def test_returns_metadata_for_all_patterns(self):
        for pattern in HookPattern:
            meta = get_pattern_metadata(pattern)
            assert meta is not None
            assert hasattr(meta, "display_name")
            assert meta.display_name  # Non-empty

    def test_metadata_has_required_fields(self):
        meta = get_pattern_metadata(HookPattern.CURIOSITY_GAP)
        assert meta.display_name
