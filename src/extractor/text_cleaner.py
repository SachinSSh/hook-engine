# src/extractor/text_cleaner.py
# ─────────────────────────────────────────────────────────────────────────────
# Specialized text cleaning for hook extraction.
#
# This module provides extraction-specific cleaning that goes beyond the
# general text_utils.py cleaning. It handles:
# - Platform-specific formatting quirks (Reddit markdown, Twitter threading)
# - Boilerplate stripping (TL;DRs, cross-post headers, edit notices)
# - LinkedIn post structure normalization
# - Thread/reply content removal (we only want the opening hook, not replies)
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import re
from typing import Optional

from src.utils.text_utils import (
    clean_post_text,
    normalize_whitespace,
    strip_html,
    strip_markdown,
)

# ── Platform-specific boilerplate patterns ────────────────────────────────────
# These are patterns we want to REMOVE before hook extraction.
# They appear commonly in posts but carry zero hook signal.

_REDDIT_BOILERPLATE: list[re.Pattern] = [
    re.compile(r"^(edit|update|edit \d+)\s*:.*$",           re.I | re.MULTILINE),
    re.compile(r"^tl;?dr\s*:.*$",                           re.I | re.MULTILINE),
    re.compile(r"^tldr\s*:.*$",                             re.I | re.MULTILINE),
    re.compile(r"\*\*edit\*\*.*",                           re.I | re.DOTALL),
    re.compile(r"^cross[\s-]?posted from.*$",               re.I | re.MULTILINE),
    re.compile(r"submitted by /u/\S+",                      re.I),
    re.compile(r"\[link\]\s*\[comments\]",                  re.I),
    re.compile(r"^\s*\^+\s*$",                              re.MULTILINE),  # Superscript lines
]

_LINKEDIN_BOILERPLATE: list[re.Pattern] = [
    re.compile(r"^\s*follow me for.*$",                     re.I | re.MULTILINE),
    re.compile(r"like\s+(and\s+)?share\s+(this\s+)?post",   re.I),
    re.compile(r"repost if you (agree|found|think)",        re.I),
    re.compile(r"♻️\s*repost",                              re.I),
    re.compile(r"👇\s*follow",                              re.I),
    re.compile(r"^p\.?s\.?\s*:.*$",                        re.I | re.MULTILINE),
    re.compile(r"#\w+(\s+#\w+){4,}",                       re.I),  # Hashtag spam (5+ consecutive)
]

_TWITTER_BOILERPLATE: list[re.Pattern] = [
    re.compile(r"🧵\s*\(?thread\)?",                        re.I),
    re.compile(r"^\d+/\d+\s*$",                            re.MULTILINE),  # "1/12" thread markers
    re.compile(r"^\d+\s*[/\\]\s*\d+",                      re.MULTILINE),
    re.compile(r"read (the|my) thread.*$",                  re.I | re.MULTILINE),
]

_HACKERNEWS_BOILERPLATE: list[re.Pattern] = [
    re.compile(r"\(hn discussion\)",                        re.I),
    re.compile(r"^\s*ask hn\s*:",                           re.I),
    re.compile(r"^\s*show hn\s*:",                          re.I),
    re.compile(r"^from the article\s*:",                    re.I | re.MULTILINE),
]

# Generic boilerplate across all platforms
_GENERIC_BOILERPLATE: list[re.Pattern] = [
    # Disclaimer footers
    re.compile(r"disclaimer\s*:.*$",                        re.I | re.DOTALL),
    # Affiliate disclosures
    re.compile(r"\baffiliate\b.*link.*$",                   re.I),
    # Reading time indicators
    re.compile(r"^\d+\s+min(ute)?\s+read\s*$",             re.I | re.MULTILINE),
    # "Originally published at" footers
    re.compile(r"originally published (at|on|in)\s+\S+",   re.I),
    # Newsletter footers
    re.compile(r"subscribe (to|for|at)\s+\S+",             re.I),
    # Empty bracket artifacts from markdown link stripping
    re.compile(r"\[\s*\]",                                  re.I),
]

# ── Twitter thread structure ──────────────────────────────────────────────────
# Twitter threads have "1/", "2/", "3/" prefixes on each tweet.
# For hook extraction, we only want the first tweet in the thread.
_TWITTER_THREAD_SPLIT = re.compile(r"\n\s*2/")


# ── Platform-specific cleaner ─────────────────────────────────────────────────

def clean_for_extraction(
    text: str,
    platform: str = "unknown",
) -> str:
    """
    Full extraction-specific cleaning pipeline.

    Applies:
    1. Base cleaning (HTML, Markdown, URLs, mentions) from text_utils.py
    2. Platform-specific boilerplate removal
    3. Generic boilerplate removal
    4. Thread content truncation (Twitter)
    5. Final whitespace normalization

    Args:
        text:     Raw post text (title or body).
        platform: Platform name for platform-specific rules.

    Returns:
        Clean text ready for sentence splitting and hook extraction.
        Returns empty string if input is empty.
    """
    if not text or not text.strip():
        return ""

    # ── Step 1: Base cleaning ─────────────────────────────────────────────────
    text = clean_post_text(
        text,
        strip_urls_flag=True,
        strip_mentions_flag=True,
        strip_hashtags_flag=True,
        strip_emojis_flag=False,    # Preserve emojis — they're part of hook tone
    )

    if not text.strip():
        return ""

    # ── Step 2: Platform-specific boilerplate removal ─────────────────────────
    platform_lower = platform.lower()

    if platform_lower == "reddit":
        text = _apply_patterns(text, _REDDIT_BOILERPLATE)

    elif platform_lower == "linkedin":
        text = _apply_patterns(text, _LINKEDIN_BOILERPLATE)

    elif platform_lower in ("twitter", "x"):
        # For Twitter threads: only extract the opening tweet
        thread_match = _TWITTER_THREAD_SPLIT.search(text)
        if thread_match:
            text = text[:thread_match.start()].strip()
        text = _apply_patterns(text, _TWITTER_BOILERPLATE)

    elif platform_lower == "hackernews":
        text = _apply_patterns(text, _HACKERNEWS_BOILERPLATE)

    # ── Step 3: Generic boilerplate removal ───────────────────────────────────
    text = _apply_patterns(text, _GENERIC_BOILERPLATE)

    # ── Step 4: Normalize whitespace ──────────────────────────────────────────
    # Collapse multiple blank lines to single breaks, trim edges
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()

    return text


def extract_opening_block(text: str, max_chars: int = 500) -> str:
    """
    Extract the opening block of a post — the first paragraph or
    first max_chars characters, whichever is shorter.

    Used when we want to limit how much text the sentence splitter
    processes (avoids wasting time on 5,000-word posts when we
    only need the first 2 sentences).
    """
    if not text:
        return ""

    # Find first paragraph break (double newline)
    first_para_end = text.find("\n\n")
    if 0 < first_para_end <= max_chars:
        return text[:first_para_end].strip()

    # No paragraph break — take first max_chars chars
    if len(text) <= max_chars:
        return text.strip()

    # Truncate at word boundary
    truncated = text[:max_chars]
    last_space = truncated.rfind(" ")
    if last_space > max_chars * 0.7:
        truncated = truncated[:last_space]

    return truncated.strip()


def _apply_patterns(text: str, patterns: list[re.Pattern]) -> str:
    """Apply a list of compiled regex patterns to text, replacing matches with ''."""
    for pattern in patterns:
        text = pattern.sub("", text)
    return text


def normalize_for_display(text: str) -> str:
    """
    Light normalization for hook text that will be displayed to users.
    - Preserves sentence structure
    - Normalizes quote characters to standard ASCII
    - Removes zero-width characters
    """
    if not text:
        return ""

    # Normalize curly quotes to straight quotes
    text = text.replace("\u2018", "'").replace("\u2019", "'")
    text = text.replace("\u201c", '"').replace("\u201d", '"')

    # Remove zero-width characters
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)

    # Normalize ellipsis
    text = text.replace("\u2026", "...")

    # Normalize em-dash and en-dash
    text = text.replace("\u2013", " - ").replace("\u2014", " — ")

    return normalize_whitespace(text).strip()