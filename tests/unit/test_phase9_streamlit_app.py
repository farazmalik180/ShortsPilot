"""AppTest verification for streamlit_app.py (Studio, prompt form, upload checklist guard)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from models.schemas import GateDecision, PipelineFlowState, PublishReceipt

_APP_PATH = Path(__file__).resolve().parents[2] / "streamlit_app.py"


def test_streamlit_studio_renders_and_enforces_upload_confirmation() -> None:
    at = AppTest.from_file(_APP_PATH, default_timeout=20).run()
    assert not at.exception
    assert at.title[0].value == "ShortsPilot Studio"

    # Attempting private_upload without confirming pre-live checklist shows error
    at.segmented_control(key="run_mode").set_value("private_upload")
    at.text_area(key="topic_prompt").set_value("Countries Where Almost Everyone Lives on One Side")
    at.form_submit_button[0].click().run()
    assert not at.exception
    assert at.error


def test_streamlit_studio_runs_prompt_in_dry_run_mode() -> None:
    fake_state = PipelineFlowState(
        run_id="run_test_st",
        run_date="2026-12-31",
        mode="dry_run",
        gate=GateDecision(
            passed=True,
            originality_score=0.95,
            accuracy_score=1.0,
            policy_risk_score=0.0,
            tech_score=1.0,
            reasons=[],
        ),
        publish=PublishReceipt(action="dry_run", privacy_status="private"),
    )

    with patch("flows.daily_pipeline.run_daily_pipeline", return_value=fake_state) as mock_run:
        at = AppTest.from_file(_APP_PATH, default_timeout=20).run()
        at.text_area(key="topic_prompt").set_value("Why 95% of Egypt Lives Along the Nile")
        at.form_submit_button[0].click().run()

    assert not at.exception
    assert mock_run.called
    assert at.metric[0].value == "PASS"
    assert at.metric[4].value == "dry_run"
