"""ShortsPilot Copilot — Single-prompt Streamlit app to create and upload YouTube Shorts."""

from __future__ import annotations

import hmac
import os
from pathlib import Path

import streamlit as st

from models.config import RunMode, Settings
from models.schemas import PipelineFlowState

st.set_page_config(
    page_title="ShortsPilot Copilot",
    page_icon=":material/movie_edit:",
    layout="centered",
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

    yt_json = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if has_secrets:
        for key in (
            "GROQ_API_KEY",
            "HF_TOKEN",
            "APP_PASSCODE",
            "COPILOT_MODE",
            "TTS_PROVIDER",
            "STT_PROVIDER",
            "LLM_MODEL",
            "LLM_FAST_MODEL",
            "LLM_FALLBACK_MODEL",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
        ):
            if key in secrets_obj and str(secrets_obj[key]).strip():
                os.environ.setdefault(key, str(secrets_obj[key]).strip())

        if "YOUTUBE_TOKEN_JSON" in secrets_obj and str(secrets_obj["YOUTUBE_TOKEN_JSON"]).strip():
            yt_json = str(secrets_obj["YOUTUBE_TOKEN_JSON"]).strip()

    if yt_json:
        token_path = runtime_root / "youtube_token.json"
        token_path.write_text(yt_json, encoding="utf-8")

    return runtime_root, token_path


def _resolve_copilot_mode(token_path: Path, upload_privacy: str) -> tuple[str, bool]:
    """Resolve upload mode ('Private' -> private_upload, 'Public' -> immediate public)."""
    explicit = os.environ.get("COPILOT_MODE", "").strip().lower()
    if explicit == RunMode.DRY_RUN.value or not token_path.exists():
        return RunMode.DRY_RUN.value, False
    if upload_privacy == "Public":
        return RunMode.LIVE.value, True
    return RunMode.PRIVATE_UPLOAD.value, False


def _build_settings(
    runtime_root: Path,
    token_path: Path,
    mode_str: str,
    *,
    immediate_public: bool = False,
) -> Settings:
    db_file = runtime_root / "shortspilot.db"
    settings = Settings(
        MODE=RunMode(mode_str),
        YOUTUBE_IMMEDIATE_PUBLIC=immediate_public,
        DAILY_UPLOAD_CAP=10,
        DATABASE_URL=f"sqlite:///{db_file}",
        OUTPUT_DIR=runtime_root / "outputs",
        CACHE_DIR=runtime_root / "cache",
        SANITIZED_SUMMARY_PATH=runtime_root / "summary.json",
        YOUTUBE_TOKEN_PATH=token_path,
        TTS_PROVIDER=os.environ.get("TTS_PROVIDER", "piper"),
        STT_PROVIDER=os.environ.get("STT_PROVIDER", "fallback"),
    )
    settings.ensure_directories()
    return settings


def _render_run_result(state: PipelineFlowState) -> None:
    if state.blocked_reason:
        st.error(
            f"Run halted: {state.blocked_reason}",
            title="Blocked by safety gate",
        )
        return

    pub = state.publish
    if pub and pub.youtube_video_id and not pub.youtube_video_id.startswith("dryrun_"):
        yt_url = f"https://youtube.com/shorts/{pub.youtube_video_id}"
        sched = f", publishAt: `{pub.publish_at}`" if pub.publish_at else ""
        st.success(
            f"Uploaded ([{pub.youtube_video_id}]({yt_url})) "
            f"— visibility: `{pub.privacy_status}`{sched}.",
            title="Short uploaded to YouTube",
        )
    elif state.gate and state.gate.passed:
        note = f" ({pub.notes})" if (pub and pub.notes) else ""
        st.success(
            f"Short passed all compliance gates (`{pub.action if pub else 'ready'}`){note}.",
            title="Short ready",
        )
    else:
        st.warning("Video did not pass all compliance gates; upload was skipped.")

    if state.video and Path(state.video.video_path).exists():
        mp4_bytes = Path(state.video.video_path).read_bytes()
        st.video(mp4_bytes)
        st.caption(
            f"{state.topic.chosen_title if state.topic else ''} | "
            f"{state.video.width}x{state.video.height} | {state.video.duration_sec:.1f}s"
        )


def main() -> None:
    runtime_root, token_path = _hydrate_secrets()
    st.session_state.setdefault("last_state", None)
    st.session_state.setdefault("authorized", False)

    st.title("ShortsPilot Copilot")
    st.caption(
        "Enter one prompt — ShortsPilot verifies live facts, renders a 3D map Short, "
        "runs all safety gates, and uploads to YouTube."
    )

    passcode = os.environ.get("APP_PASSCODE", "").strip()
    if passcode and not st.session_state["authorized"]:
        with st.form("operator_login"):
            entered = st.text_input("Operator passcode", type="password", key="passcode_input")
            unlock = st.form_submit_button("Unlock", icon=":material/lock_open:", width="stretch")
        if unlock:
            if hmac.compare_digest(entered, passcode):
                st.session_state["authorized"] = True
                st.rerun()
            else:
                st.error("Invalid operator passcode.", title="Authentication required")
        return

    with st.form("copilot_form", border=True):
        topic_prompt = st.text_area(
            "Short prompt",
            placeholder="e.g. List of countries by GDP per capita",
            key="topic_prompt",
        )
        upload_privacy = st.segmented_control(
            "Upload mode",
            options=["Private", "Public"],
            default="Private",
            key="upload_privacy",
        )
        submitted = st.form_submit_button(
            "Create & Upload Short",
            type="primary",
            icon=":material/play_arrow:",
            width="stretch",
        )

    if submitted:
        prompt_text = topic_prompt.strip()
        if not prompt_text:
            st.warning("Enter a prompt to create a Short.")
        else:
            chosen_mode, immediate_public = _resolve_copilot_mode(
                token_path, upload_privacy or "Private"
            )
            run_settings = _build_settings(
                runtime_root,
                token_path,
                chosen_mode,
                immediate_public=immediate_public,
            )
            with st.status("Creating & uploading Short...", expanded=True) as status_box:
                st.write("Researching live facts, rendering 3D maps & verifying gates...")
                import flows.daily_pipeline as daily_pipeline
                from dashboard.push_hf_space import push_summary_to_hf_space

                state = daily_pipeline.run_daily_pipeline(
                    settings=run_settings,
                    allow_network=True,
                    topic_prompt=prompt_text,
                )
                if os.environ.get("HF_TOKEN", "").strip():
                    push_summary_to_hf_space(summary_path=run_settings.SANITIZED_SUMMARY_PATH)
                status_box.update(
                    label=f"Finished {state.run_id}",
                    state="error" if state.blocked_reason else "complete",
                    expanded=False,
                )
            st.session_state["last_state"] = state

    if st.session_state["last_state"] is not None:
        _render_run_result(st.session_state["last_state"])


if __name__ == "__main__" or st.runtime.scriptrunner.get_script_run_ctx() is not None:  # type: ignore[attr-defined]
    main()
