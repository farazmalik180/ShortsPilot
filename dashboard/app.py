"""Hugging Face Space public read-only dashboard for ShortsPilot."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx
import streamlit as st

st.set_page_config(
    page_title="ShortsPilot — Public Telemetry",
    page_icon="🎬",
    layout="wide",
)


@st.cache_data(ttl=120)
def load_summary() -> dict[str, Any]:
    """Load sanitized public JSON summary from remote URL or local summary.json."""
    remote_url = os.environ.get("SUMMARY_JSON_URL", "").strip()
    if remote_url:
        try:
            resp = httpx.get(remote_url, timeout=10.0)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return data
        except Exception as exc:  # noqa: BLE001
            logging.getLogger(__name__).warning(
                "Remote summary fetch failed: %s", type(exc).__name__
            )

    local_path = Path(__file__).parent / "summary.json"
    if local_path.exists():
        data = json.loads(local_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data

    return {
        "project": "ShortsPilot",
        "generated_at": "N/A",
        "timezone": "Asia/Karachi",
        "publish_time": "19:00",
        "mode": "dry_run",
        "stats": {
            "total_runs": 0,
            "gate_pass_rate": 0.0,
            "buffer_depth": 0,
            "published_live_count": 0,
            "avg_originality": 0.0,
            "avg_accuracy": 0.0,
            "avg_tech_score": 0.0,
        },
        "format_counts": {},
        "runs": [],
    }


def main() -> None:
    summary = load_summary()
    stats = summary.get("stats", {})

    st.title("ShortsPilot — Autonomous AI-Agents YouTube Shorts")
    st.caption(
        f"Public read-only telemetry | Mode: `{summary.get('mode', 'dry_run')}` | "
        f"Schedule: {summary.get('publish_time', '19:00')} "
        f"{summary.get('timezone', 'Asia/Karachi')} | "
        f"Updated: {summary.get('generated_at', 'N/A')}"
    )
    st.info(
        "Read-only public view. Reads exclusively from a sanitized JSON summary; "
        "exposes zero secrets, OAuth tokens, local paths, or admin controls."
    )

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total Runs", int(stats.get("total_runs", 0)))
    col2.metric("Gate Pass Rate", f"{float(stats.get('gate_pass_rate', 0.0)):.0%}")
    col3.metric("Buffer Depth", int(stats.get("buffer_depth", 0)))
    col4.metric("Avg Accuracy", f"{float(stats.get('avg_accuracy', 0.0)):.2f}")
    col5.metric("Published Live", int(stats.get("published_live_count", 0)))

    runs = summary.get("runs", [])
    fmt_counts = summary.get("format_counts", {})

    left, right = st.columns([2, 1])
    with left:
        st.subheader("Run history and gate scores")
        if runs:
            st.dataframe(
                runs,
                hide_index=True,
                alt="Sanitized pipeline run history and compliance gate scores",
            )
        else:
            st.write("No pipeline runs recorded yet.")

    with right:
        st.subheader("Format rotation breakdown")
        if fmt_counts:
            st.bar_chart(fmt_counts, alt="Count of Shorts generated per content format")
        else:
            st.write("No formats recorded yet.")

    published = [r for r in runs if r.get("youtube_url")]
    if published:
        st.subheader("Published YouTube Shorts")
        for item in published:
            st.markdown(f"- **{item['topic']}** ({item['run_date']}) — {item['youtube_url']}")


if __name__ == "__main__":
    main()
