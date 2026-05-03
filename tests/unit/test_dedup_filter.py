# tests/unit/test_dedup_filter.py
# ─────────────────────────────────────────────────────────────────────────────
# Unit tests for the Redis-backed bloom filter deduplication.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import pytest

from src.crawler.dedup_filter import BloomFilter


class TestBloomFilterBitPositions:
    """Tests for the bloom filter's hash function."""

    def setup_method(self):
        self.bf = BloomFilter.__new__(BloomFilter)
        self.bf.size = 14_378_000
        self.bf.hash_count = 10

    def test_returns_correct_number_of_positions(self):
        positions = self.bf._get_bit_positions("https://example.com/test")
        assert len(positions) == 10

    def test_positions_are_within_range(self):
        positions = self.bf._get_bit_positions("https://example.com/test")
        for pos in positions:
            assert 0 <= pos < self.bf.size

    def test_same_input_same_positions(self):
        p1 = self.bf._get_bit_positions("https://example.com/test")
        p2 = self.bf._get_bit_positions("https://example.com/test")
        assert p1 == p2

    def test_different_inputs_different_positions(self):
        p1 = self.bf._get_bit_positions("https://example.com/a")
        p2 = self.bf._get_bit_positions("https://example.com/b")
        assert p1 != p2

    def test_empty_string_works(self):
        positions = self.bf._get_bit_positions("")
        assert len(positions) == 10

    def test_unicode_input(self):
        positions = self.bf._get_bit_positions("https://example.com/日本語")
        assert len(positions) == 10
