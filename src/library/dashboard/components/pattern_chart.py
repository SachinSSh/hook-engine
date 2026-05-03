# src/library/dashboard/components/pattern_chart.py
# ─────────────────────────────────────────────────────────────────────────────
# Reusable Streamlit component for pattern analytics charts.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

from typing import Any

import streamlit as st


def render_pattern_distribution(patterns: list[dict[str, Any]]) -> None:
    """
    Renders a donut chart of hook pattern distribution.
    """
    if not patterns:
        st.info("No pattern data available.")
        return

    import plotly.express as px
    import pandas as pd

    df = pd.DataFrame([
        {
            "Pattern":    p.get("hook_type", "unknown"),
            "Count":      p.get("hook_count", 0),
            "Avg Score":  p.get("avg_virality_score", 0),
            "Trending":   p.get("is_trending", False),
        }
        for p in patterns
        if p.get("hook_count", 0) > 0
    ])

    if df.empty:
        st.info("No pattern data to chart.")
        return

    fig = px.pie(
        df,
        values="Count",
        names="Pattern",
        hole=0.4,
        title="Hook Pattern Distribution",
        color_discrete_sequence=px.colors.qualitative.Set3,
    )
    fig.update_traces(textposition="inside", textinfo="percent+label")
    fig.update_layout(
        showlegend=True,
        legend=dict(orientation="v", yanchor="top", y=1, xanchor="left", x=1.02),
        height=400,
    )

    st.plotly_chart(fig, use_container_width=True)


def render_pattern_trend_chart(patterns: list[dict[str, Any]]) -> None:
    """
    Renders a bar chart showing week-over-week pattern changes.
    """
    if not patterns:
        st.info("No trend data available.")
        return

    import plotly.express as px
    import pandas as pd

    df = pd.DataFrame([
        {
            "Pattern":        p.get("hook_type", "unknown"),
            "Change (%)":     p.get("change_pct", 0) * 100,
            "Direction":      p.get("trend_direction", "stable"),
            "Count":          p.get("hook_count", 0),
        }
        for p in patterns
    ])

    if df.empty:
        return

    # Color based on direction
    color_map = {"rising": "#4caf50", "falling": "#f44336", "stable": "#9e9e9e"}
    df["Color"] = df["Direction"].map(color_map)

    fig = px.bar(
        df,
        x="Pattern",
        y="Change (%)",
        color="Direction",
        color_discrete_map=color_map,
        title="Week-over-Week Pattern Changes",
        text="Change (%)",
    )
    fig.update_traces(texttemplate="%{text:.1f}%", textposition="outside")
    fig.update_layout(
        xaxis_tickangle=-45,
        yaxis_title="Change (%)",
        height=400,
        showlegend=True,
    )

    st.plotly_chart(fig, use_container_width=True)


def render_pattern_table(patterns: list[dict[str, Any]]) -> None:
    """
    Renders pattern data as a sortable table.
    """
    if not patterns:
        st.info("No pattern data available.")
        return

    import pandas as pd

    df = pd.DataFrame([
        {
            "Pattern":      p.get("hook_type", "—"),
            "Count":        p.get("hook_count", 0),
            "Share (%)":    f"{p.get('percentage_share', 0):.1f}%",
            "Avg Score":    f"{p.get('avg_virality_score', 0):.1f}",
            "Change":       f"{p.get('change_pct', 0) * 100:+.1f}%",
            "Direction":    p.get("trend_direction", "stable"),
            "Trending":     "🔥" if p.get("is_trending") else "",
        }
        for p in patterns
    ])

    st.dataframe(df, use_container_width=True, hide_index=True)
