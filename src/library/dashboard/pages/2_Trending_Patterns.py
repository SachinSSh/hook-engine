# src/library/dashboard/pages/2_Trending_Patterns.py
# ─────────────────────────────────────────────────────────────────────────────
# Trending Patterns page — Weekly pattern trends and emerging hooks.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")

st.set_page_config(page_title="Trending Patterns", page_icon="📈", layout="wide")
st.title("📈 Trending Patterns")
st.markdown("Track which hook patterns are rising, falling, or emerging this week.")

# ── Fetch pattern data ───────────────────────────────────────────────────────
try:
    import httpx

    response = httpx.get(f"{API_BASE_URL}/v1/patterns", timeout=15)

    if response.status_code == 200:
        data = response.json()
        patterns = data.get("patterns", [])

        if not patterns:
            st.info("No pattern data yet. Run a crawl cycle first.")
        else:
            from src.library.dashboard.components.pattern_chart import (
                render_pattern_distribution,
                render_pattern_trend_chart,
                render_pattern_table,
            )

            # Trending highlights
            trending = [p for p in patterns if p.get("is_trending")]
            if trending:
                st.subheader(f"🔥 {len(trending)} Trending Patterns This Week")
                cols = st.columns(min(len(trending), 4))
                for i, p in enumerate(trending[:4]):
                    with cols[i]:
                        change = p.get("change_pct", 0) * 100
                        st.metric(
                            label=p.get("hook_type", "—"),
                            value=f"{p.get('hook_count', 0)} hooks",
                            delta=f"{change:+.1f}%",
                        )
            else:
                st.info("No patterns are trending this week.")

            st.markdown("---")

            # Charts
            col1, col2 = st.columns(2)
            with col1:
                render_pattern_distribution(patterns)
            with col2:
                render_pattern_trend_chart(patterns)

            # Full table
            st.markdown("---")
            st.subheader("📊 Full Pattern Breakdown")
            render_pattern_table(patterns)
    else:
        st.error(f"API returned {response.status_code}")

except Exception as exc:
    st.warning(f"Cannot connect to API at `{API_BASE_URL}`. Error: {exc}")
