# src/utils/text_utils.py
# ─────────────────────────────────────────────────────────────────────────────
# Text utility functions for the Hook Mining Engine.
# Used by: hook extractor, text cleaner, embedding generator, classifier.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from typing import Optional


# ── Compiled regex patterns ───────────────────────────────────────────────────
# Pre-compile all patterns at module load — not inside functions.

_RE_HTML_TAGS        = re.compile(r"<[^>]+>")
_RE_MARKDOWN_HEADERS = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_RE_MARKDOWN_BOLD    = re.compile(r"\*{1,2}([^*]+)\*{1,2}")
_RE_MARKDOWN_ITALIC  = re.compile(r"_{1,2}([^_]+)_{1,2}")
_RE_MARKDOWN_CODE    = re.compile(r"`{1,3}[^`]*`{1,3}", re.DOTALL)
_RE_MARKDOWN_LINKS   = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_RE_MARKDOWN_IMAGES  = re.compile(r"!\[([^\]]*)\]\([^)]+\)")
_RE_URLS             = re.compile(
    r"https?://(?:[-\w.]|(?:%[\da-fA-F]{2}))+[^\s]*",
    re.IGNORECASE
)
_RE_MENTIONS         = re.compile(r"@\w+")
_RE_HASHTAGS         = re.compile(r"#\w+")
_RE_EMOJI            = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # Emoticons
    "\U0001F300-\U0001F5FF"  # Symbols & pictographs
    "\U0001F680-\U0001F6FF"  # Transport & map
    "\U0001F1E0-\U0001F1FF"  # Flags
    "\U00002702-\U000027B0"
    "\U000024C2-\U0001F251"
    "]+",
    flags=re.UNICODE,
)
_RE_MULTIPLE_SPACES  = re.compile(r" {2,}")
_RE_MULTIPLE_NEWLINES = re.compile(r"\n{3,}")
_RE_LEADING_BULLETS  = re.compile(r"^[\s•\-\*\>]+", re.MULTILINE)


# ── HTML & Markdown cleaning ──────────────────────────────────────────────────

def strip_html(text: str) -> str:
    """Remove all HTML tags and decode HTML entities."""
    text = _RE_HTML_TAGS.sub(" ", text)
    text = html.unescape(text)
    return text


def strip_markdown(text: str) -> str:
    """
    Remove Markdown syntax, preserving readable text content.

    Converts:
    - **bold** → bold
    - _italic_ → italic
    - [link text](url) → link text
    - ![image](url) → (removed)
    - `code` → (removed)
    - ## Heading → Heading
    """
    text = _RE_MARKDOWN_IMAGES.sub("", text)               # Remove images first
    text = _RE_MARKDOWN_LINKS.sub(r"\1", text)             # Keep link text, remove URL
    text = _RE_MARKDOWN_CODE.sub("", text)                 # Remove code blocks
    text = _RE_MARKDOWN_HEADERS.sub("", text)              # Remove heading markers
    text = _RE_MARKDOWN_BOLD.sub(r"\1", text)              # Remove bold markers
    text = _RE_MARKDOWN_ITALIC.sub(r"\1", text)            # Remove italic markers
    text = _RE_LEADING_BULLETS.sub("", text)               # Remove bullet points
    return text


def strip_urls(text: str, replace_with: str = "") -> str:
    """Remove all URLs from text."""
    return _RE_URLS.sub(replace_with, text)


def strip_mentions(text: str) -> str:
    """Remove @mentions from text."""
    return _RE_MENTIONS.sub("", text)


def strip_hashtags(text: str, keep_text: bool = True) -> str:
    """
    Remove hashtags from text.
    keep_text=True: #Marketing → Marketing
    keep_text=False: #Marketing → (removed)
    """
    if keep_text:
        return _RE_HASHTAGS.sub(lambda m: m.group(0)[1:], text)
    return _RE_HASHTAGS.sub("", text)


def strip_emojis(text: str, replace_with: str = "") -> str:
    """Remove emoji characters from text."""
    return _RE_EMOJI.sub(replace_with, text)


# ── Full cleaning pipeline ────────────────────────────────────────────────────

def clean_post_text(
    text: str,
    strip_urls_flag: bool       = True,
    strip_mentions_flag: bool   = True,
    strip_hashtags_flag: bool   = True,
    strip_emojis_flag: bool     = False,  # Emojis can carry hook signal — off by default
) -> str:
    """
    Full text cleaning pipeline for raw social post content.

    Applied in order:
    1. Decode HTML entities
    2. Strip HTML tags
    3. Strip Markdown syntax
    4. Optionally strip URLs, mentions, hashtags, emojis
    5. Normalize unicode
    6. Normalize whitespace

    Args:
        text:                 Raw post text from any platform.
        strip_urls_flag:      Remove URLs (default: True)
        strip_mentions_flag:  Remove @mentions (default: True)
        strip_hashtags_flag:  Remove #hashtags, keep text (default: True)
        strip_emojis_flag:    Remove emojis (default: False — preserves tone signal)

    Returns:
        Clean, normalized plain text suitable for NLP processing.
    """
    if not text or not text.strip():
        return ""

    text = strip_html(text)
    text = strip_markdown(text)

    if strip_urls_flag:
        text = strip_urls(text)
    if strip_mentions_flag:
        text = strip_mentions(text)
    if strip_hashtags_flag:
        text = strip_hashtags(text, keep_text=True)
    if strip_emojis_flag:
        text = strip_emojis(text)

    # Normalize unicode to NFC form (handles accented characters, etc.)
    text = unicodedata.normalize("NFC", text)

    # Normalize whitespace
    text = _RE_MULTIPLE_SPACES.sub(" ", text)
    text = _RE_MULTIPLE_NEWLINES.sub("\n\n", text)
    text = text.strip()

    return text


# ── Token estimation ──────────────────────────────────────────────────────────

def estimate_token_count(text: str) -> int:
    """
    Estimate the number of GPT tokens in a text string.

    Uses the simple heuristic: 1 token ≈ 4 characters (accurate to ~±15%).
    For exact counts, use tiktoken — but this is fast and good enough
    for budget checks before API calls.
    """
    return max(1, len(text) // 4)


def truncate_to_token_limit(
    text: str,
    max_tokens: int,
    truncation_marker: str = "...",
) -> str:
    """
    Truncate text to fit within an approximate token limit.
    Truncates on word boundaries to preserve readability.
    """
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text

    truncated = text[:max_chars - len(truncation_marker)]
    # Find last word boundary
    last_space = truncated.rfind(" ")
    if last_space > max_chars * 0.8:
        truncated = truncated[:last_space]

    return truncated + truncation_marker


# ── Hashing ───────────────────────────────────────────────────────────────────

def compute_text_hash(text: str) -> str:
    """
    Compute a stable SHA-256 hash of text content.

    Used for:
    - Deduplication checks in the bloom filter
    - Cache keys for classifier and embedding results
    - Change detection (has this hook text been updated?)

    Returns: 16-char hex string (first 64 bits of SHA-256)
    Collision probability at 1M items: ~2.7 × 10⁻⁸ — acceptable for caching.
    """
    normalized = text.strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def compute_url_fingerprint(url: str) -> str:
    """
    Compute a stable fingerprint for a URL (for deduplication).
    Strips query parameters that don't affect content (UTM params, etc.)
    """
    # Remove common tracking parameters
    _TRACKING_PARAMS = {
        "utm_source", "utm_medium", "utm_campaign", "utm_content",
        "utm_term", "ref", "fbclid", "gclid", "_ga",
    }

    from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

    parsed = urlparse(url.strip().lower())
    params = parse_qs(parsed.query)
    clean_params = {k: v for k, v in params.items() if k not in _TRACKING_PARAMS}
    clean_query  = urlencode(clean_params, doseq=True)
    clean_url    = urlunparse(parsed._replace(query=clean_query, fragment=""))

    return hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:16]


# ── Validation ────────────────────────────────────────────────────────────────

def is_valid_hook_text(
    text: str,
    min_chars: int = 10,
    max_chars: int = 280,
) -> tuple[bool, str]:
    """
    Validate whether a text string is a valid hook candidate.

    Returns:
        (True, "") if valid.
        (False, reason) if invalid.

    Rejection rules:
    - Too short: doesn't carry enough signal
    - Too long: not a hook, it's a paragraph
    - Starts with URL: not a hook, just a link dump
    - Only numbers/punctuation: no semantic content
    - Repetitive characters: spam pattern
    """
    if not text or not text.strip():
        return False, "empty_text"

    stripped = text.strip()

    if len(stripped) < min_chars:
        return False, f"too_short:{len(stripped)}<{min_chars}"

    if len(stripped) > max_chars:
        return False, f"too_long:{len(stripped)}>{max_chars}"

    if _RE_URLS.match(stripped):
        return False, "starts_with_url"

    # Must contain at least some alphabetic characters
    alpha_ratio = sum(1 for c in stripped if c.isalpha()) / len(stripped)
    if alpha_ratio < 0.4:
        return False, f"low_alpha_ratio:{alpha_ratio:.2f}"

    # Detect repetitive character spam (e.g. "aaaaaaaaaa")
    if len(set(stripped.lower())) < 5:
        return False, "repetitive_characters"

    return True, ""


def normalize_whitespace(text: str) -> str:
    """Collapse all whitespace runs to single spaces and strip edges."""
    return " ".join(text.split())