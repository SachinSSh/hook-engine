# src/library/dashboard/pages/4_Semantic_Search.py
# ─────────────────────────────────────────────────────────────────────────────
# Semantic Search page — Find similar hooks via embedding search.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")

st.set_page_config(page_title="Semantic Search", page_icon="🔎", layout="wide")
st.title("🔎 Semantic Search")
st.markdown(
    "Search for hooks by meaning, not just keywords. "
    "Powered by sentence-transformer embeddings (all-MiniLM-L6-v2)."
)

# ── Search input ─────────────────────────────────────────────────────────────
query = st.text_area(
    "Enter a hook idea, topic, or phrase:",
    placeholder="e.g., 'I grew my startup from $0 to $1M in 12 months'",
    height=100,
)

col1, col2 = st.columns(2)
with col1:
    top_k = st.slider("Number of results", 5, 50, 10)
with col2:
    min_similarity = st.slider("Min similarity", 0.0, 1.0, 0.5, step=0.05)

search_button = st.button("🔍 Search", type="primary")

# ── Search results ───────────────────────────────────────────────────────────
if search_button and query.strip():
    try:
        import httpx

        response = httpx.post(
            f"{API_BASE_URL}/v1/hooks/semantic-search",
            json={
                "query_text":     query.strip(),
                "top_k":          top_k,
                "min_similarity": min_similarity,
            },
            timeout=30,
        )

        if response.status_code == 200:
            data    = response.json()
            results = data.get("results", [])

            if not results:
                st.info(
                    "No similar hooks found. Try a different query or lower the similarity threshold."
                )
            else:
                st.success(f"Found {len(results)} similar hooks")

                from src.library.dashboard.components.hook_card import render_hook_card

                for i, result in enumerate(results):
                    similarity = result.get("similarity", 0)
                    hook       = result.get("hook", result)

                    st.markdown(f"**#{i+1}** — Similarity: `{similarity:.3f}`")
                    render_hook_card(hook)

        elif response.status_code == 422:
            st.error("Invalid search query. Please check your input.")
        else:
            st.error(f"API returned {response.status_code}: {response.text[:200]}")

    except Exception as exc:
        st.warning(f"Cannot connect to API at `{API_BASE_URL}`. Error: {exc}")

elif search_button:
    st.warning("Please enter a search query.")

# ── Example queries ──────────────────────────────────────────────────────────
st.markdown("---")
st.subheader("💡 Example Queries")
st.markdown(
    """
    Try these example queries to explore the hook library:

    - `"Stop making this mistake with your email subject lines"`
    - `"Here's exactly how I built a $50K/month SaaS"`
    - `"The secret nobody tells you about content marketing"`
    - `"5 copywriting frameworks that 10x your conversion rate"`
    - `"If you're a founder struggling with growth..."`
    - `"What happens when you post every day for 30 days"`
    """
)
