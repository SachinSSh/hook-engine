
# src/classifier/pattern_taxonomy.py
# ─────────────────────────────────────────────────────────────────────────────
# Complete taxonomy of hook pattern types, emotional triggers, and value promises.
#
# This is the authoritative source for all classification labels.
# Every component that touches hook pattern data imports from here.
# No string literals for pattern names anywhere else in the codebase.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


# ─────────────────────────────────────────────────────────────────────────────
# ── Hook Pattern Types (12 canonical patterns) ────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

class HookPattern(str, Enum):
    """
    The 12 canonical hook pattern types.
    Each value is lowercase_underscore — used as DB enum values.

    These are the result of analyzing thousands of viral posts across
    Reddit, LinkedIn, HackerNews, and Twitter. Every post's opening
    hook maps to one of these patterns.
    """

    CURIOSITY_GAP      = "curiosity_gap"
    PAIN_AMPLIFICATION = "pain_amplification"
    CONTRARIAN         = "contrarian"
    AUTHORITY          = "authority"
    NUMBERED_LIST      = "numbered_list"
    STORY_OPEN         = "story_open"
    URGENCY_FOMO       = "urgency_fomo"
    SOCIAL_PROOF       = "social_proof"
    BOLD_CLAIM         = "bold_claim"
    HOW_TO_PROMISE     = "how_to_promise"
    IDENTITY_TRIGGER   = "identity_trigger"
    TRANSFORMATION     = "transformation"


class EmotionalTrigger(str, Enum):
    """
    Primary psychological/emotional trigger of a hook.
    What emotion does this hook activate in the reader?
    """
    FEAR_OF_MISSING_OUT = "fear_of_missing_out"
    CURIOSITY           = "curiosity"
    FRUSTRATION         = "frustration"
    ASPIRATION          = "aspiration"
    SURPRISE            = "surprise"
    VALIDATION          = "validation"
    URGENCY             = "urgency"
    TRUST               = "trust"
    IDENTITY            = "identity"
    LOSS_AVERSION       = "loss_aversion"
    UNKNOWN             = "unknown"


class ValuePromise(str, Enum):
    """
    What type of value does this hook promise to deliver?
    The implicit contract with the reader.
    """
    TACTICAL      = "tactical"       # Step-by-step, how-to, actionable
    INSPIRATION   = "inspiration"    # Motivational, mindset shift
    INFORMATION   = "information"    # Facts, data, knowledge
    ENTERTAINMENT = "entertainment"  # Story, humor, drama
    VALIDATION    = "validation"     # Confirms existing belief
    TRANSFORMATION = "transformation" # Before/after, life change
    UNKNOWN       = "unknown"


# ─────────────────────────────────────────────────────────────────────────────
# ── Pattern Metadata ──────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PatternMetadata:
    """
    Rich metadata for each hook pattern type.
    Used in the dashboard, API responses, and the classifier system prompt.
    """
    pattern:              HookPattern
    display_name:         str
    description:          str
    psychological_engine: str
    when_to_use:          str
    example_phrases:      list[str]
    best_platforms:       list[str]
    common_triggers:      list[EmotionalTrigger]
    common_promises:      list[ValuePromise]
    avg_engagement_boost: str      # Qualitative estimate vs non-hook content


PATTERN_METADATA: dict[HookPattern, PatternMetadata] = {

    HookPattern.CURIOSITY_GAP: PatternMetadata(
        pattern=HookPattern.CURIOSITY_GAP,
        display_name="Curiosity Gap",
        description=(
            "Opens an information loop without closing it. Implies valuable "
            "information exists but withholds it, compelling the reader to continue."
        ),
        psychological_engine="Zeigarnik Effect — incomplete loops create mental tension",
        when_to_use="When your content has a surprising insight or counter-intuitive finding",
        example_phrases=[
            "What nobody tells you about...",
            "The one thing I discovered after 10 years that changed everything...",
            "Here's why 90% of {X} fail (and it's not what you think)...",
            "I found something in my analytics that shocked me...",
        ],
        best_platforms=["linkedin", "twitter", "reddit"],
        common_triggers=[EmotionalTrigger.CURIOSITY, EmotionalTrigger.FEAR_OF_MISSING_OUT],
        common_promises=[ValuePromise.INFORMATION, ValuePromise.TACTICAL],
        avg_engagement_boost="2–4x vs generic opener",
    ),

    HookPattern.PAIN_AMPLIFICATION: PatternMetadata(
        pattern=HookPattern.PAIN_AMPLIFICATION,
        display_name="Pain Amplification",
        description=(
            "Names and intensifies a specific struggle the audience already feels. "
            "Resonates because it articulates an unspoken frustration with precision."
        ),
        psychological_engine="Loss aversion — pain is felt 2x more intensely than equivalent gain",
        when_to_use=(
            "When you're solving a specific, felt problem. "
            "The more precisely you name the pain, the stronger the hook."
        ),
        example_phrases=[
            "If you're still doing X in 2025, you're leaving money on the table...",
            "Most founders waste 3 hours a day on this and don't even realize it...",
            "Your pricing is the reason you're not closing deals...",
            "Spending hours on content nobody reads? Here's why...",
        ],
        best_platforms=["linkedin", "twitter", "reddit"],
        common_triggers=[EmotionalTrigger.FRUSTRATION, EmotionalTrigger.LOSS_AVERSION],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.TRANSFORMATION],
        avg_engagement_boost="3–5x vs generic opener",
    ),

    HookPattern.CONTRARIAN: PatternMetadata(
        pattern=HookPattern.CONTRARIAN,
        display_name="Contrarian",
        description=(
            "Challenges a widely-held belief or mainstream advice. "
            "Creates cognitive dissonance — the reader must continue to "
            "understand why their assumption might be wrong."
        ),
        psychological_engine="Cognitive dissonance — violated expectations demand resolution",
        when_to_use=(
            "When you have a genuinely different take backed by evidence. "
            "Empty contrarianism without substance destroys credibility."
        ),
        example_phrases=[
            "Cold email is dead. Here's what replaced it.",
            "Stop optimizing your conversion rate. It's a trap.",
            "Working harder is making you worse at your job.",
            "The best founders I know don't set goals.",
        ],
        best_platforms=["twitter", "linkedin", "hackernews"],
        common_triggers=[EmotionalTrigger.SURPRISE, EmotionalTrigger.CURIOSITY],
        common_promises=[ValuePromise.INFORMATION, ValuePromise.TACTICAL],
        avg_engagement_boost="3–6x vs generic opener",
    ),

    HookPattern.AUTHORITY: PatternMetadata(
        pattern=HookPattern.AUTHORITY,
        display_name="Authority",
        description=(
            "Opens with credentials, results, or a unique position that "
            "establishes credibility before making a claim."
        ),
        psychological_engine="Social proof — credibility reduces cognitive friction before claims",
        when_to_use=(
            "When you have genuine results or experience to reference. "
            "Fake authority claims erode trust instantly."
        ),
        example_phrases=[
            "After building 3 companies and raising $40M...",
            "I've reviewed 1,000 cold emails. Here's the pattern.",
            "10 years in growth marketing. Here's what actually works.",
            "We scaled from $0 to $10M ARR. Here's the exact playbook.",
        ],
        best_platforms=["linkedin", "twitter"],
        common_triggers=[EmotionalTrigger.TRUST, EmotionalTrigger.ASPIRATION],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.INFORMATION],
        avg_engagement_boost="2–3x vs generic opener",
    ),

    HookPattern.NUMBERED_LIST: PatternMetadata(
        pattern=HookPattern.NUMBERED_LIST,
        display_name="Numbered List",
        description=(
            "Opens with a specific number (5 things, 3 mistakes, 7 ways). "
            "The number sets clear expectations and implies digestible structure."
        ),
        psychological_engine="Cognitive chunking — specific numbers imply organized, digestible content",
        when_to_use="When you have multiple related points and want to signal a structured thread/post",
        example_phrases=[
            "5 things I wish I knew before starting my company.",
            "3 mistakes killing your email open rates.",
            "7 marketing tactics I've never seen covered before.",
            "10 copywriting rules that doubled our conversions.",
        ],
        best_platforms=["linkedin", "twitter", "reddit"],
        common_triggers=[EmotionalTrigger.CURIOSITY, EmotionalTrigger.ASPIRATION],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.INFORMATION],
        avg_engagement_boost="2–3x vs generic opener",
    ),

    HookPattern.STORY_OPEN: PatternMetadata(
        pattern=HookPattern.STORY_OPEN,
        display_name="Story Open",
        description=(
            "Opens with a personal narrative that places the reader inside "
            "a moment. Creates immediate context and emotional investment."
        ),
        psychological_engine="Narrative transportation — stories bypass critical thinking",
        when_to_use="When you have a personal experience with a clear before/after arc",
        example_phrases=[
            "In 2019, I was completely broke. Then I got one email that changed everything.",
            "Last Tuesday, I made the biggest mistake of my career.",
            "3 years ago I was working 80-hour weeks for $40k/year.",
            "My first product launch was a complete failure. Here's what I learned.",
        ],
        best_platforms=["linkedin", "reddit"],
        common_triggers=[EmotionalTrigger.CURIOSITY, EmotionalTrigger.VALIDATION],
        common_promises=[ValuePromise.INSPIRATION, ValuePromise.TACTICAL],
        avg_engagement_boost="3–4x vs generic opener",
    ),

    HookPattern.URGENCY_FOMO: PatternMetadata(
        pattern=HookPattern.URGENCY_FOMO,
        display_name="Urgency / FOMO",
        description=(
            "Creates a sense that an opportunity window is closing or that "
            "early movers have a significant advantage."
        ),
        psychological_engine="Scarcity heuristic — limited availability increases perceived value",
        when_to_use="For trend-related content, time-sensitive opportunities, or emerging market shifts",
        example_phrases=[
            "This marketing channel is at 1% saturation. Get in now or regret it in 2 years.",
            "The window for this SEO opportunity closes in 90 days.",
            "If you're not doing this with AI right now, you're 6 months behind.",
            "This strategy stopped working in Q4. Here's the replacement.",
        ],
        best_platforms=["twitter", "linkedin"],
        common_triggers=[EmotionalTrigger.FEAR_OF_MISSING_OUT, EmotionalTrigger.URGENCY],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.INFORMATION],
        avg_engagement_boost="2–4x vs generic opener",
    ),

    HookPattern.SOCIAL_PROOF: PatternMetadata(
        pattern=HookPattern.SOCIAL_PROOF,
        display_name="Social Proof",
        description=(
            "References the behavior, results, or validation of others "
            "to establish that the content's insight is proven, not just theoretical."
        ),
        psychological_engine="Bandwagon effect — if others succeeded, so can I",
        when_to_use="When you have data, testimonials, or aggregated results from multiple people",
        example_phrases=[
            "10,000 founders use this exact email sequence.",
            "The top 1% of copywriters all do this one thing differently.",
            "Every $10M+ SaaS company I've studied has this in common.",
            "Our last 50 customers all said the same thing about X.",
        ],
        best_platforms=["linkedin", "twitter"],
        common_triggers=[EmotionalTrigger.TRUST, EmotionalTrigger.ASPIRATION],
        common_promises=[ValuePromise.INFORMATION, ValuePromise.TACTICAL],
        avg_engagement_boost="2–3x vs generic opener",
    ),

    HookPattern.BOLD_CLAIM: PatternMetadata(
        pattern=HookPattern.BOLD_CLAIM,
        display_name="Bold Claim",
        description=(
            "Makes a strong, specific, or extreme assertion that immediately "
            "demands justification. Reader continues to find out if the claim holds."
        ),
        psychological_engine="Surprise arousal — unexpected claims trigger curiosity reflex",
        when_to_use="When you have data or experience to back an extreme position",
        example_phrases=[
            "I've never met a successful founder who reads business books.",
            "Email marketing has a higher ROI than every other channel combined.",
            "Your landing page copy is the last thing killing your conversions.",
            "Most startup advice will actively destroy your company.",
        ],
        best_platforms=["twitter", "linkedin", "hackernews"],
        common_triggers=[EmotionalTrigger.SURPRISE, EmotionalTrigger.CURIOSITY],
        common_promises=[ValuePromise.INFORMATION, ValuePromise.TACTICAL],
        avg_engagement_boost="3–5x vs generic opener",
    ),

    HookPattern.HOW_TO_PROMISE: PatternMetadata(
        pattern=HookPattern.HOW_TO_PROMISE,
        display_name="How-To Promise",
        description=(
            "Directly promises specific, actionable value. "
            "Reader knows exactly what they'll get and that it's immediately usable."
        ),
        psychological_engine="Value anticipation — concrete promise reduces cognitive friction",
        when_to_use="When you have a clear, specific process or tactic to share",
        example_phrases=[
            "Here's exactly how I went from 0 to 50K subscribers in 6 months.",
            "How to write a cold email that gets a 40% reply rate (with template).",
            "The exact 3-step process we used to cut churn by 60%.",
            "How to hire your first 10 employees without a recruiter.",
        ],
        best_platforms=["linkedin", "reddit", "hackernews"],
        common_triggers=[EmotionalTrigger.ASPIRATION, EmotionalTrigger.CURIOSITY],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.TRANSFORMATION],
        avg_engagement_boost="2–4x vs generic opener",
    ),

    HookPattern.IDENTITY_TRIGGER: PatternMetadata(
        pattern=HookPattern.IDENTITY_TRIGGER,
        display_name="Identity Trigger",
        description=(
            "Directly addresses a specific audience segment by name or characteristic. "
            "Creates instant relevance — 'this was made for ME.'"
        ),
        psychological_engine="Self-concept relevance — content matching self-identity demands attention",
        when_to_use="When your content is highly specific to a defined audience segment",
        example_phrases=[
            "If you're a solo founder struggling with sales, read this.",
            "For every B2B SaaS marketer who's tried cold email and given up.",
            "This is for anyone who's spent 6 months on a product nobody wants.",
            "If you're making over $10K/month and still feel broke, here's why.",
        ],
        best_platforms=["linkedin", "twitter"],
        common_triggers=[EmotionalTrigger.IDENTITY, EmotionalTrigger.VALIDATION],
        common_promises=[ValuePromise.TACTICAL, ValuePromise.VALIDATION],
        avg_engagement_boost="3–5x vs generic opener",
    ),

    HookPattern.TRANSFORMATION: PatternMetadata(
        pattern=HookPattern.TRANSFORMATION,
        display_name="Transformation",
        description=(
            "Opens with a before/after frame — establishes a starting state "
            "and implies (or states) a dramatically better ending state."
        ),
        psychological_engine="Aspirational contrast — before/after gap creates desire",
        when_to_use="When you have a genuine transformation story (personal or client)",
        example_phrases=[
            "I went from $0 to $50K MRR in 18 months. Here's the honest breakdown.",
            "From 0 email subscribers to 100K in 12 months without paid ads.",
            "18 months ago I was charging $500/project. Now I charge $15,000.",
            "$200K in debt to $500K net worth in 3 years. Here's exactly how.",
        ],
        best_platforms=["linkedin", "reddit", "twitter"],
        common_triggers=[EmotionalTrigger.ASPIRATION, EmotionalTrigger.CURIOSITY],
        common_promises=[ValuePromise.TRANSFORMATION, ValuePromise.TACTICAL],
        avg_engagement_boost="3–5x vs generic opener",
    ),
}


# ── Helper functions ──────────────────────────────────────────────────────────

def get_pattern_metadata(pattern: HookPattern) -> PatternMetadata:
    """Returns the PatternMetadata for a given HookPattern."""
    return PATTERN_METADATA[pattern]


def get_all_patterns() -> list[HookPattern]:
    """Returns all 12 hook patterns in a consistent order."""
    return list(HookPattern)


def get_pattern_by_value(value: str) -> Optional[HookPattern]:
    """
    Returns HookPattern enum by its string value.
    Returns None if not found.
    """
    try:
        return HookPattern(value.lower().strip())
    except ValueError:
        return None


def build_taxonomy_summary_for_prompt() -> str:
    """
    Builds a concise taxonomy summary string for inclusion in the
    GPT-4o-mini system prompt. Keeps the prompt focused and under token budget.
    """
    lines: list[str] = []
    for pattern, meta in PATTERN_METADATA.items():
        lines.append(
            f"- {pattern.value}: {meta.description[:120]}"
            f" | Example: \"{meta.example_phrases[0]}\""
        )
    return "\n".join(lines)