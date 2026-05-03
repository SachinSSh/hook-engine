# src/library/dashboard/pages/3_Crawl_Monitor.py
# ─────────────────────────────────────────────────────────────────────────────
# Crawl Monitor page — Pipeline health and crawl run history.
# ─────────────────────────────────────────────────────────────────────────────

from __future__ import annotations

import os
import sys

import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")

st.set_page_config(page_title="Crawl Monitor", page_icon="🔍", layout="wide")
st.title("🔍 Crawl Monitor")
st.markdown("Track pipeline health, crawl run history, and processing status.")

# ── System health ────────────────────────────────────────────────────────────
st.subheader("🏥 System Health")

try:
    import httpx

    response = httpx.get(f"{API_BASE_URL}/health/ready", timeout=10)
    if response.status_code == 200:
        health = response.json()

        col1, col2, col3 = st.columns(3)

        # Database
        db_status = health.get("database", {}).get("status", "unknown")
        col1.metric("Database", db_status)
        if db_status == "ok":
            col1.success("🟢 Connected")
        else:
            col1.error("🔴 Disconnected")

        # Redis
        redis_status = health.get("redis", {}).get("status", "unknown")
        col2.metric("Redis", redis_status)
        if redis_status == "ok":
            col2.success("🟢 Connected")
        else:
            col2.error("🔴 Disconnected")

        # Overall
        overall = health.get("status", "unknown")
        col3.metric("Overall", overall)
        if overall == "ok":
            col3.success("🟢 Healthy")
        else:
            col3.warning("🟡 Degraded")
    else:
        st.error("Cannot reach health endpoint")

except Exception as exc:
    st.warning(f"Cannot connect to API: {exc}")

# ── Crawl runs ───────────────────────────────────────────────────────────────
st.markdown("---")
st.subheader("📋 Crawl Run History")

try:
    import httpx
    import pandas as pd

    response = httpx.get(
        f"{API_BASE_URL}/v1/crawl-runs",
        params={"limit": 20},
        timeout=15,
    )

    if response.status_code == 200:
        data = response.json()
        runs = data.get("crawl_runs", [])

        if not runs:
            st.info("No crawl runs yet. Trigger a crawl to get started.")
        else:
            df = pd.DataFrame([
                {
                    "ID":           str(r.get("id", ""))[:8],
                    "Status":       r.get("status", "—"),
                    "Week":         f"W{r.get('week_number', 0):02d}",
                    "Total Posts":  r.get("total_posts", 0),
                    "Hooks Found":  r.get("hooks_extracted", 0),
                    "Duration":     f"{r.get('duration_seconds', 0):.0f}s",
                    "Started":      r.get("started_at", "—"),
                    "Platforms":    ", ".join(r.get("platforms", [])),
                }
                for r in runs
            ])

            st.dataframe(df, use_container_width=True, hide_index=True)

            # Latest run details
            if runs:
                st.markdown("---")
                st.subheader("📊 Latest Run Details")
                latest = runs[0]

                col1, col2, col3, col4 = st.columns(4)
                col1.metric("Status", latest.get("status", "—"))
                col2.metric("Posts Crawled", latest.get("total_posts", 0))
                col3.metric("Hooks Extracted", latest.get("hooks_extracted", 0))
                col4.metric("Duration", f"{latest.get('duration_seconds', 0):.0f}s")
    else:
        st.error(f"API returned {response.status_code}")

except Exception as exc:
    st.warning(f"Cannot connect to API: {exc}")
