"""AppTest verification for minimal single-prompt ShortsPilot Copilot with Private/Public."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from pytest import MonkeyPatch
from streamlit.testing.v1 import AppTest

from models.schemas import GateDecision, PipelineFlowState, PublishReceipt

_APP_PATH = Path(__file__).resolve().parents[2] / "streamlit_app.py"


def test_copilot_has_prompt_privacy_selector_and_submit_button(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    at = AppTest.from_file(_APP_PATH, default_timeout=20).run()

    assert not at.exception
    assert at.title[0].value == "ShortsPilot Copilot"
    assert len(at.tabs) == 0
    assert len(at.toggle) == 0
    assert len(at.checkbox) == 0
    assert len(at.text_area) == 1
    assert len(at.segmented_control) == 1
    assert at.segmented_control[0].value == "Private"
    assert len(at.form_submit_button) == 1


def test_copilot_uploads_private_and_public_modes(monkeypatch: MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    monkeypatch.delenv("COPILOT_MODE", raising=False)
    token_file = tmp_path / "youtube_token.json"
    token_file.write_text('{"token":"x"}', encoding="utf-8")

    fake_state = PipelineFlowState(
        run_id="run_test_copilot",
        run_date="2026-12-31",
        mode="live",
        gate=GateDecision(
            passed=True,
            originality_score=0.95,
            accuracy_score=1.0,
            policy_risk_score=0.0,
            tech_score=1.0,
            reasons=[],
        ),
        publish=PublishReceipt(
            action="scheduled_live",
            youtube_video_id="yt12345",
            privacy_status="public",
            publish_at="",
        ),
    )

    with (
        patch("pathlib.Path.exists", return_value=True),
        patch("flows.daily_pipeline.run_daily_pipeline", return_value=fake_state) as mock_run,
    ):
        at = AppTest.from_file(_APP_PATH, default_timeout=20).run()
        at.text_area(key="topic_prompt").set_value("List of countries by GDP per capita")
        at.segmented_control(key="upload_privacy").set_value("Public")
        at.form_submit_button[0].click().run()

    assert not at.exception
    assert mock_run.called
    called_settings = mock_run.call_args.kwargs["settings"]
    assert called_settings.MODE.value == "live"
    assert called_settings.YOUTUBE_IMMEDIATE_PUBLIC is True
    assert at.success
