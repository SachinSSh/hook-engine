# src/library/dashboard/app.py
# ─────────────────────────────────────────────────────────────────────────────
# Streamlit analytics dashboard for the Hook Mining Engine.
#
# Run:
#   streamlit run src/library/dashboard/app.py
#
# Pages:
#   1. Hook Library     — Browse and filter all discovered hooks
#   2. Trending Patterns — Weekly pattern trends and emerging hooks
#   3. Crawl Monitor    — Pipeline health and crawl run history
#   4. Semantic Search  — Find similar hooks via embedding search
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import os
import sys

import streamlit as st

# Add project root to path for imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", ".."))

# ── Page configuration ───────────────────────────────────────────────────────
st.set_page_config(
    page_title="Hook Mining Engine",
    page_icon="🪝",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={
        "About": "Hook Mining Engine — Weekly viral hook pattern discovery pipeline",
    },
)

# ── API client configuration ─────────────────────────────────────────────────
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")


# ── Sidebar ──────────────────────────────────────────────────────────────────
with st.sidebar:
    st.image("https://via.placeholder.com/200x60?text=Hook+Mining", width=200)
    st.markdown("---")
    st.markdown("## 🪝 Hook Mining Engine")
    st.markdown(
        "Weekly-updated library of viral social media hook patterns. "
        "Crawls 1,000+ posts/week across Reddit, HackerNews, LinkedIn, and Twitter."
    )
    st.markdown("---")

    # API health indicator
    st.markdown("### System Status")
    try:
        import httpx
        response = httpx.get(f"{API_BASE_URL}/health", timeout=5)
        if response.status_code == 200:
            data = response.json()
            st.success(f"🟢 API: {data.get('status', 'ok')}")
        else:
            st.error("🔴 API: Unreachable")
    except Exception:
        st.warning("🟡 API: Cannot connect")

    st.markdown("---")
    st.markdown(
        "**Navigation:** Use the sidebar pages to explore "
        "hooks, patterns, crawl runs, and semantic search."
    )
    st.caption(f"API: `{API_BASE_URL}`")


# ── Main page ────────────────────────────────────────────────────────────────
st.title("🪝 Hook Mining Engine")
st.markdown(
    """
    Welcome to the **Hook Mining Engine** analytics dashboard.

    This tool provides real-time insights into viral social media hook patterns
    discovered across multiple platforms.

    ---

    ### 📊 Quick Navigation

    | Page | Description |
    |------|-------------|
    | **Hook Library** | Browse, filter, and export all discovered hooks |
    | **Trending Patterns** | See which hook patterns are rising or falling |
    | **Crawl Monitor** | Track pipeline health and crawl run performance |
    | **Semantic Search** | Find similar hooks using AI-powered search |

    ---

    ### 🔄 How It Works

    1. **Crawl** — Weekly automated crawls discover 1,000+ viral posts
    2. **Extract** — Opening hooks are extracted from post bodies
    3. **Classify** — GPT-4o-mini classifies hooks into 12 pattern types
    4. **Analyze** — Trends, clusters, and emerging patterns are surfaced
    """
)

# ── Quick stats ──────────────────────────────────────────────────────────────
st.markdown("---")
st.subheader("📈 Quick Stats")

try:
    import httpx
    col1, col2, col3, col4 = st.columns(4)

    # Fetch hook stats
    response = httpx.get(f"{API_BASE_URL}/v1/hooks", params={"page_size": 1}, timeout=10)
    if response.status_code == 200:
        data = response.json()
        col1.metric("Total Hooks", f"{data.get('total', 0):,}")
    else:
        col1.metric("Total Hooks", "—")

    # Fetch pattern stats
    response = httpx.get(f"{API_BASE_URL}/v1/patterns", timeout=10)
    if response.status_code == 200:
        patterns = response.json()
        trending = sum(1 for p in patterns.get("patterns", []) if p.get("is_trending"))
        col2.metric("Trending Patterns", trending)
    else:
        col2.metric("Trending Patterns", "—")

    # Fetch latest crawl run
    response = httpx.get(f"{API_BASE_URL}/v1/crawl-runs", params={"limit": 1}, timeout=10)
    if response.status_code == 200:
        runs = response.json()
        run_list = runs.get("crawl_runs", [])
        if run_list:
            latest = run_list[0]
            col3.metric("Last Crawl", latest.get("status", "unknown"))
            col4.metric("Posts Crawled", f"{latest.get('total_posts', 0):,}")
        else:
            col3.metric("Last Crawl", "No runs yet")
            col4.metric("Posts Crawled", "—")
    else:
        col3.metric("Last Crawl", "—")
        col4.metric("Posts Crawled", "—")

except Exception as exc:
    st.info(f"Connect the API at `{API_BASE_URL}` to see live stats.")
