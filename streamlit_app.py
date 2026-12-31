"""ShortsPilot Studio — Interactive Streamlit app for prompt-driven YouTube Shorts."""

from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from dashboard.export_summary import build_sanitized_summary
from models.config import RunMode, Settings
from models.db import create_db_engine, get_session, init_db
from models.schemas import PipelineFlowState
from tools.safety import CircuitBreakerManager

st.set_page_config(
    page_title="ShortsPilot Studio",
    page_icon=":material/movie_edit:",
    layout="wide",
)


def _hydrate_secrets() -> tuple[Path, Path]:
    """Load optional st.secrets into process env / local runtime files without logging."""
    runtime_root = Path("./data/streamlit_runtime")
    runtime_root.mkdir(parents=True, exist_ok=True)
    token_path = Path("./secrets/youtube_token.json")

    try:
        secrets_obj = st.secrets
        has_secrets = len(secrets_obj) > 0
    except Exception:  # noqa: BLE001
        secrets_obj = {}  # type: ignore[assignment]
        has_secrets = False

    if has_secrets:
        for key in (
            "GROQ_API_KEY",
            "HF_TOKEN",
            "APP_PASSCODE",
            "LLM_MODEL",
            "LLM_FAST_MODEL",
            "LLM_FALLBACK_MODEL",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
        ):
            if key in secrets_obj and str(secrets_obj[key]).strip():
                os.environ.setdefault(key, str(secrets_obj[key]).strip())

        if "YOUTUBE_TOKEN_JSON" in secrets_obj and str(secrets_obj["YOUTUBE_TOKEN_JSON"]).strip():
            token_path = runtime_root / "youtube_token.json"
            token_path.write_text(str(secrets_obj["YOUTUBE_TOKEN_JSON"]), encoding="utf-8")

    return runtime_root, token_path


def _build_settings(runtime_root: Path, token_path: Path, mode_str: str) -> Settings:
    db_file = runtime_root / "shortspilot.db"
    settings = Settings(
        MODE=RunMode(mode_str),
        DATABASE_URL=f"sqlite:///{db_file}",
        OUTPUT_DIR=runtime_root / "outputs",
        CACHE_DIR=runtime_root / "cache",
        SANITIZED_SUMMARY_PATH=runtime_root / "summary.json",
        YOUTUBE_TOKEN_PATH=token_path,
        TTS_PROVIDER="piper",
        STT_PROVIDER="fallback",
    )
    settings.ensure_directories()
    return settings


def _load_summary_and_breakers(settings: Settings) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    engine = init_db(create_db_engine(settings.DATABASE_URL))
    with get_session(engine) as session:
        summary = build_sanitized_summary(session, settings)
        breakers = CircuitBreakerManager(session).list_states()
    return summary, breakers


def _render_run_result(state: PipelineFlowState) -> None:
    if state.blocked_reason:
        st.error(
            f"Run halted: {state.blocked_reason}",
            title="Pipeline blocked by safety gate or circuit breaker",
        )
        return

    gate = state.gate
    pub = state.publish
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric(
        "Gate status",
        "PASS" if (gate and gate.passed) else "BLOCKED",
        border=True,
        height="stretch",
    )
    col2.metric(
        "Originality",
        f"{gate.originality_score:.2f}" if gate else "0.00",
        border=True,
        height="stretch",
    )
    col3.metric(
        "Accuracy",
        f"{gate.accuracy_score:.2f}" if gate else "0.00",
        border=True,
        height="stretch",
    )
    col4.metric(
        "Policy risk",
        f"{gate.policy_risk_score:.2f}" if gate else "0.00",
        border=True,
        height="stretch",
    )
    col5.metric(
        "Publish action",
        pub.action if pub else "none",
        border=True,
        height="stretch",
    )

    left, right = st.columns([1, 1.3], gap="large")
    with left:
        if state.video and Path(state.video.video_path).exists():
            mp4_bytes = Path(state.video.video_path).read_bytes()
            # Captions are burned directly into the 9:16 MP4; avoid overlaying duplicate VTT
            st.video(mp4_bytes)
            st.download_button(
                "Download rendered MP4",
                data=mp4_bytes,
                file_name=f"{state.run_id}_short.mp4",
                mime="video/mp4",
                icon=":material/download:",
                width="stretch",
            )
            st.caption(
                f"{state.video.width}x{state.video.height} | "
                f"{state.video.duration_sec:.1f}s | {state.video.integrated_lufs} LUFS | "
                f"TTS: {state.video.tts_backend}"
            )
            if state.script:
                with st.expander("Full narration transcript"):
                    st.write(state.script.full_narration)
        else:
            st.info("No video artifact rendered for this run.")

    with right:
        if state.topic:
            st.subheader(state.topic.chosen_title)
            st.caption(
                f"Format: {state.topic.chosen_format.value} | "
                f"Similarity: {state.topic.max_historical_similarity:.2f}"
            )
        if state.metadata:
            with st.container(border=True):
                st.markdown(f"**YouTube title:** {state.metadata.title}")
                st.text(state.metadata.description)
        if state.demo:
            st.markdown("**Verified sandbox stdout**")
            st.code(state.demo.stdout_excerpt or "(empty)", language="text")
        if state.fact_check:
            st.markdown("**Fact-checker verdicts**")
            verdict_rows = [
                {
                    "Supported": "Yes" if v.supported else "No",
                    "Claim": v.claim_text,
                    "Source": v.source_url or "Sandbox output",
                }
                for v in state.fact_check.verdicts
            ]
            st.dataframe(
                pd.DataFrame(verdict_rows),
                hide_index=True,
                alt="Fact-checker verification table binding every claim to evidence",
            )
        if pub and pub.youtube_video_id and not pub.youtube_video_id.startswith("dryrun_"):
            st.success(
                f"YouTube Video ID: `{pub.youtube_video_id}` "
                f"(privacy={pub.privacy_status}, publishAt={pub.publish_at or 'manual'})",
                title="YouTube upload recorded",
            )


def main() -> None:
    runtime_root, token_path = _hydrate_secrets()
    st.session_state.setdefault("last_state", None)
    st.session_state.setdefault("authorized", False)

    st.title("ShortsPilot Studio")
    st.caption(
        "Autonomous Geography & World-Facts YouTube Shorts pipeline (CrewAI Flows, "
        "animated vector maps, fact-checking, and compliance gates)."
    )

    passcode = os.environ.get("APP_PASSCODE", "").strip()
    if passcode and not st.session_state["authorized"]:
        with st.form("operator_login"):
            entered = st.text_input("Operator passcode", type="password", key="passcode_input")
            unlock = st.form_submit_button("Unlock studio", icon=":material/lock_open:")
        if unlock:
            if hmac.compare_digest(entered, passcode):
                st.session_state["authorized"] = True
                st.rerun()
            else:
                st.error("Invalid operator passcode.", title="Authentication required")
        return

    studio_tab, history_tab, safety_tab = st.tabs(
        ["Studio", "Run history & metrics", "Safety & circuit breakers"],
        on_change="rerun",
    )

    base_settings = _build_settings(runtime_root, token_path, RunMode.DRY_RUN.value)

    if studio_tab.open:
        with studio_tab:
            with st.form("shortspilot_run", border=True):
                topic_prompt = st.text_area(
                    "Topic prompt (optional)",
                    placeholder=(
                        "Leave blank for autonomous daily geography research, or enter a topic "
                        "such as: Who Makes More Per Person: USA or Switzerland?"
                    ),
                    key="topic_prompt",
                )
                with st.container(horizontal=True, vertical_alignment="bottom"):
                    mode_choice = st.segmented_control(
                        "Rollout mode",
                        options=["dry_run", "private_upload", "live"],
                        default="dry_run",
                        key="run_mode",
                    )
                    allow_network = st.toggle(
                        "Fetch live sources (World Bank, Wikipedia, REST Countries)",
                        value=True,
                        key="allow_network",
                    )
                confirm_upload = st.checkbox(
                    "Confirm pre-live checklist before uploading to YouTube "
                    "(reviewed dry runs, OAuth in production, test channel checked)",
                    key="confirm_upload",
                )
                submitted = st.form_submit_button(
                    "Generate Short",
                    type="primary",
                    icon=":material/play_arrow:",
                    width="stretch",
                )

            if submitted:
                chosen_mode = mode_choice or "dry_run"
                if chosen_mode != "dry_run" and not confirm_upload:
                    st.error(
                        "Please confirm the pre-live checklist checkbox before running "
                        f"`{chosen_mode}`.",
                        title="Upload confirmation required",
                    )
                else:
                    run_settings = _build_settings(runtime_root, token_path, chosen_mode)
                    with st.status("Running ShortsPilot agents...", expanded=True) as status_box:
                        st.write("Loading CrewAI Flow & gathering sanitized sources...")
                        import flows.daily_pipeline as daily_pipeline
                        from dashboard.push_hf_space import push_summary_to_hf_space

                        state = daily_pipeline.run_daily_pipeline(
                            settings=run_settings,
                            allow_network=allow_network,
                            topic_prompt=topic_prompt.strip(),
                        )
                        if os.environ.get("HF_TOKEN", "").strip():
                            push_summary_to_hf_space(
                                summary_path=run_settings.SANITIZED_SUMMARY_PATH
                            )
                        status_box.update(
                            label=f"Finished run {state.run_id}",
                            state="error" if state.blocked_reason else "complete",
                            expanded=False,
                        )
                    st.session_state["last_state"] = state

            if st.session_state["last_state"] is not None:
                _render_run_result(st.session_state["last_state"])

    if history_tab.open:
        with history_tab:
            summary, _ = _load_summary_and_breakers(base_settings)
            stats = summary.get("stats", {})
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Total runs", int(stats.get("total_runs", 0)), border=True, height="stretch")
            c2.metric(
                "Pass rate",
                f"{float(stats.get('gate_pass_rate', 0.0)):.0%}",
                border=True,
                height="stretch",
            )
            c3.metric(
                "Avg accuracy",
                f"{float(stats.get('avg_accuracy', 0.0)):.2f}",
                border=True,
                height="stretch",
            )
            c4.metric(
                "Published live",
                int(stats.get("published_live_count", 0)),
                border=True,
                height="stretch",
            )

            runs = summary.get("runs", [])
            if runs:
                runs_df = pd.DataFrame(runs)
                st.echarts_chart(
                    {
                        "dataset": {
                            "source": runs_df[["run_date", "originality", "accuracy", "tech_score"]]
                        },
                        "tooltip": {"trigger": "axis"},
                        "legend": {"data": ["originality", "accuracy", "tech_score"]},
                        "xAxis": {"type": "category"},
                        "yAxis": {"type": "value", "min": 0, "max": 1},
                        "series": [
                            {"type": "bar", "name": "originality"},
                            {"type": "bar", "name": "accuracy"},
                            {"type": "bar", "name": "tech_score"},
                        ],
                    },
                    alt=(
                        "Bar chart comparing originality, accuracy, and technical quality "
                        "across runs"
                    ),
                )
                st.dataframe(
                    runs_df,
                    hide_index=True,
                    alt="Sanitized run history and compliance gate scores",
                )
            else:
                st.info("No runs recorded in this environment yet.")

    if safety_tab.open:
        with safety_tab:
            _, breakers = _load_summary_and_breakers(base_settings)
            st.subheader("Circuit breakers & global kill switch")
            engine = init_db(create_db_engine(base_settings.DATABASE_URL))
            with st.container(horizontal=True):
                if st.button("Engage kill switch", icon=":material/emergency_home:"):
                    with get_session(engine) as session:
                        CircuitBreakerManager(session).trip(
                            "global_kill_switch", "Engaged from Streamlit Studio"
                        )
                    st.rerun()
                if st.button("Release kill switch", icon=":material/check_circle:"):
                    with get_session(engine) as session:
                        CircuitBreakerManager(session).reset(
                            "global_kill_switch", "streamlit_owner"
                        )
                    st.rerun()
                if st.button("Reset tripped breakers", icon=":material/restart_alt:"):
                    with get_session(engine) as session:
                        cb = CircuitBreakerManager(session)
                        for b in breakers:
                            if b["tripped"]:
                                cb.reset(str(b["name"]), "streamlit_owner")
                    st.rerun()
            st.dataframe(
                pd.DataFrame(breakers),
                hide_index=True,
                alt="Circuit breaker status table showing tripped state and reasons",
            )


main()
