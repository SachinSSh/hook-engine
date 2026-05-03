# src/library/dashboard/components/hook_card.py
# ─────────────────────────────────────────────────────────────────────────────
# Reusable Streamlit component for displaying a hook card.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from typing import Any

import streamlit as st


def render_hook_card(hook: dict[str, Any]) -> None:
    """
    Renders a single hook as a styled card in the Streamlit dashboard.

    Args:
        hook: Dictionary containing hook fields from the API response.
    """
    hook_type       = hook.get("hook_type", "unclassified")
    virality_score  = hook.get("virality_score", 0.0)
    platform        = hook.get("platform", "unknown")
    confidence      = hook.get("classifier_confidence", 0.0)
    trigger         = hook.get("emotional_trigger", "—")
    is_trending     = hook.get("is_trending", False)

    # Color coding by virality score
    if virality_score >= 80:
        score_color = "🔴"
        border_color = "#ff4b4b"
    elif virality_score >= 60:
        score_color = "🟠"
        border_color = "#ffa726"
    elif virality_score >= 40:
        score_color = "🟡"
        border_color = "#ffca28"
    else:
        score_color = "🟢"
        border_color = "#66bb6a"

    # Platform emoji
    platform_emoji = {
        "reddit": "🟠",
        "hackernews": "🟧",
        "linkedin": "🔵",
        "twitter": "🐦",
    }.get(platform, "📱")

    # Trending badge
    trending_badge = " 🔥 TRENDING" if is_trending else ""

    with st.container():
        st.markdown(
            f"""
            <div style="
                border-left: 4px solid {border_color};
                padding: 12px 16px;
                margin-bottom: 12px;
                background: rgba(255,255,255,0.03);
                border-radius: 0 8px 8px 0;
            ">
                <div style="font-size: 0.75em; color: #888; margin-bottom: 4px;">
                    {platform_emoji} {platform.upper()} &nbsp;·&nbsp;
                    {score_color} Score: {virality_score:.0f} &nbsp;·&nbsp;
                    🏷️ {hook_type}{trending_badge}
                </div>
                <div style="font-size: 1.1em; font-weight: 500; margin: 8px 0;">
                    "{hook.get('hook_text', '')}"
                </div>
                <div style="font-size: 0.75em; color: #888;">
                    Trigger: {trigger} &nbsp;·&nbsp;
                    Confidence: {confidence:.0%} &nbsp;·&nbsp;
                    By: {hook.get('author', '—')}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_hook_table(hooks: list[dict[str, Any]]) -> None:
    """
    Renders a list of hooks as a table with key columns.
    """
    if not hooks:
        st.info("No hooks to display.")
        return

    import pandas as pd

    df = pd.DataFrame([
        {
            "Hook Text":    h.get("hook_text", "")[:100] + ("..." if len(h.get("hook_text", "")) > 100 else ""),
            "Type":         h.get("hook_type", "—"),
            "Platform":     h.get("platform", "—"),
            "Score":        h.get("virality_score", 0),
            "Confidence":   f"{h.get('classifier_confidence', 0):.0%}",
            "Trigger":      h.get("emotional_trigger", "—"),
            "Trending":     "🔥" if h.get("is_trending") else "",
        }
        for h in hooks
    ])

    st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        column_config={
            "Score": st.column_config.ProgressColumn(
                min_value=0, max_value=100, format="%.0f",
            ),
        },
    )
