"""AppTest verification for minimal single-prompt ShortsPilot Copilot."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from pytest import MonkeyPatch
from streamlit.testing.v1 import AppTest

from models.schemas import GateDecision, PipelineFlowState, PublishReceipt

_APP_PATH = Path(__file__).resolve().parents[2] / "streamlit_app.py"


def test_copilot_has_only_one_prompt_and_submit_button(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    at = AppTest.from_file(_APP_PATH, default_timeout=20).run()

    assert not at.exception
    assert at.title[0].value == "ShortsPilot Copilot"
    assert len(at.tabs) == 0
    assert len(at.segmented_control) == 0
    assert len(at.toggle) == 0
    assert len(at.checkbox) == 0
    assert len(at.text_area) == 1
    assert len(at.form_submit_button) == 1


def test_copilot_runs_and_reports_upload(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.delenv("APP_PASSCODE", raising=False)
    monkeypatch.setenv("COPILOT_MODE", "live")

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
            privacy_status="private",
            publish_at="2027-01-01T14:00:00Z",
        ),
    )

    with patch("flows.daily_pipeline.run_daily_pipeline", return_value=fake_state) as mock_run:
        at = AppTest.from_file(_APP_PATH, default_timeout=20).run()
        at.text_area(key="topic_prompt").set_value("Who Makes More Per Person: USA or Switzerland?")
        at.form_submit_button[0].click().run()

    assert not at.exception
    assert mock_run.called
    assert mock_run.call_args.kwargs["settings"].MODE.value == "live"
    assert at.success
