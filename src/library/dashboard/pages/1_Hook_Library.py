# src/library/dashboard/pages/1_Hook_Library.py
# ─────────────────────────────────────────────────────────────────────────────
# Hook Library page — Browse, filter, and export discovered hooks.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")

st.set_page_config(page_title="Hook Library", page_icon="📚", layout="wide")
st.title("📚 Hook Library")
st.markdown("Browse, filter, and export all discovered viral hooks.")

# ── Filters ──────────────────────────────────────────────────────────────────
col1, col2, col3, col4 = st.columns(4)

with col1:
    platform = st.selectbox(
        "Platform",
        ["All", "reddit", "hackernews", "linkedin", "twitter"],
    )

with col2:
    hook_type = st.selectbox(
        "Hook Type",
        [
            "All", "curiosity_gap", "transformation", "contrarian",
            "social_proof", "how_to_promise", "pain_point", "authority",
            "list_format", "question_hook", "urgency", "story_opener",
            "bold_claim",
        ],
    )

with col3:
    min_score = st.slider("Min Virality Score", 0, 100, 0)

with col4:
    page_size = st.selectbox("Per Page", [25, 50, 100], index=0)

# Trending only
trending_only = st.checkbox("🔥 Trending hooks only")

# ── Fetch hooks ──────────────────────────────────────────────────────────────
try:
    import httpx

    params = {"page_size": page_size, "page": 1, "min_score": min_score}
    if platform != "All":
        params["platform"] = platform
    if hook_type != "All":
        params["hook_type"] = hook_type
    if trending_only:
        params["trending_only"] = True

    response = httpx.get(f"{API_BASE_URL}/v1/hooks", params=params, timeout=15)

    if response.status_code == 200:
        data = response.json()
        hooks = data.get("hooks", [])
        total = data.get("total", 0)

        st.markdown(f"**{total:,} hooks found** — showing {len(hooks)}")

        # Render hooks
        from src.library.dashboard.components.hook_card import render_hook_card, render_hook_table

        view_mode = st.radio("View", ["Cards", "Table"], horizontal=True)

        if view_mode == "Cards":
            for hook in hooks:
                render_hook_card(hook)
        else:
            render_hook_table(hooks)

        # Export button
        if st.button("📥 Export as CSV"):
            st.info("Use the CLI: `python scripts/export_hook_library.py --format csv`")
    else:
        st.error(f"API returned {response.status_code}")

except Exception as exc:
    st.warning(f"Cannot connect to API at `{API_BASE_URL}`. Error: {exc}")
