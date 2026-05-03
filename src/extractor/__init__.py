# src/extractor/__init__.py
# ─────────────────────────────────────────────────────────────────────────────
# Hook extraction package for the Hook Mining Engine.
#
# Provides the full extraction pipeline from raw post text to
# scored, hashed hook candidates ready for classification.
#
# Key modules:
#   hook_extractor       — Core hook extraction logic (heuristic scoring)
#   sentence_splitter    — spaCy-based sentence boundary detection
#   text_cleaner         — HTML/markdown stripping, normalization
#   virality_scorer      — Engagement-based virality scoring (0–100)
#   embedding_generator  — all-MiniLM-L6-v2 vector embeddings
# ─────────────────────────────────────────────────────────────────────────────

from src.extractor.hook_extractor import HookExtractor, HookExtractionResult

__all__ = [
    "HookExtractor",
    "HookExtractionResult",
]
