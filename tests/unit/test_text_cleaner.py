# tests/unit/test_text_cleaner.py
# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for text cleaning utilities.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest

from src.extractor.text_cleaner import clean_for_extraction
from src.utils.text_utils import normalize_whitespace, compute_text_hash, is_valid_hook_text


class TestCleanForExtraction:
    """Tests for text_cleaner.clean_for_extraction()."""

    def test_strips_html(self):
        result = clean_for_extraction("<p>Hello <b>world</b></p>")
        assert "<" not in result
        assert "Hello" in result

    def test_normalizes_whitespace(self):
        result = clean_for_extraction("Hello   world\n\n  foo")
        assert "  " not in result

    def test_handles_empty_string(self):
        result = clean_for_extraction("")
        assert result == ""

    def test_handles_none_gracefully(self):
        result = clean_for_extraction(None)
        assert result == ""


class TestNormalizeWhitespace:
    """Tests for text_utils.normalize_whitespace()."""

    def test_collapses_spaces(self):
        assert normalize_whitespace("hello   world") == "hello world"

    def test_strips_leading_trailing(self):
        assert normalize_whitespace("  hello  ") == "hello"

    def test_handles_newlines(self):
        result = normalize_whitespace("hello\n\nworld")
        assert "\n\n" not in result


class TestComputeTextHash:
    """Tests for text_utils.compute_text_hash()."""

    def test_returns_sha256(self):
        h = compute_text_hash("test")
        assert len(h) == 64
        assert all(c in "0123456789abcdef" for c in h)

    def test_consistent_hash(self):
        h1 = compute_text_hash("hello world")
        h2 = compute_text_hash("hello world")
        assert h1 == h2

    def test_different_inputs_different_hashes(self):
        h1 = compute_text_hash("hello")
        h2 = compute_text_hash("world")
        assert h1 != h2


class TestIsValidHookText:
    """Tests for text_utils.is_valid_hook_text()."""

    def test_valid_hook(self):
        is_valid, reason = is_valid_hook_text("Here's how to grow your newsletter fast", min_chars=10, max_chars=280)
        assert is_valid

    def test_too_short(self):
        is_valid, reason = is_valid_hook_text("Hi", min_chars=10, max_chars=280)
        assert not is_valid

    def test_too_long(self):
        long_text = "x" * 300
        is_valid, reason = is_valid_hook_text(long_text, min_chars=10, max_chars=280)
        assert not is_valid
