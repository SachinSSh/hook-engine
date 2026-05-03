# src/classifier/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Hook classification package.
#
# Provides GPT-4o-mini-powered hook pattern classification and
# semantic cluster analysis for emerging pattern discovery.
#
# Key modules:
#   pattern_taxonomy   — 12 canonical hook patterns + metadata
#   cluster_analyzer   — pgvector-based semantic clustering
#   prompts/           — LLM prompt templates
# ─────────────────────────────────────────────────────────────────────────────

from src.classifier.pattern_taxonomy import HookPattern, get_pattern_metadata

__all__ = [
    "HookPattern",
    "get_pattern_metadata",
]
