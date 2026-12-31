"""Unit tests for Phase 6: private FastAPI control plane & sanitized public dashboard export."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from api.app import create_app
from dashboard.export_summary import export_sanitized_summary
from models.config import RunMode, Settings
from models.db import (
    GateResultRecord,
    RunRecord,
    TopicRecord,
    VideoRecord,
    create_db_engine,
    get_session,
    init_db,
)


def test_private_api_auth_and_kill_switch(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'api.db'}"
    s = Settings(
        DATABASE_URL=db_url,
        API_BEARER_TOKEN="super-secret-bearer-token",
        MODE=RunMode.DRY_RUN,
    )
    app = create_app(s)
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/status").status_code == 401
    assert client.post("/kill-switch/engage", json={"reason": "test"}).status_code == 401

    headers = {"Authorization": "Bearer super-secret-bearer-token"}
    resp = client.get("/status", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["blocked"] is False

    engage = client.post(
        "/kill-switch/engage",
        headers=headers,
        json={"reason": "emergency stop", "actor": "admin"},
    )
    assert engage.status_code == 200
    assert engage.json()["tripped"] is True
    assert client.get("/status", headers=headers).json()["blocked"] is True

    release = client.post(
        "/kill-switch/release",
        headers=headers,
        json={"reason": "resolved", "actor": "admin"},
    )
    assert release.status_code == 200
    assert release.json()["tripped"] is False


def test_sanitized_summary_strips_secrets_and_internal_paths(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'dash.db'}"
    s = Settings(
        DATABASE_URL=db_url,
        SANITIZED_SUMMARY_PATH=tmp_path / "summary.json",
    )
    engine = init_db(create_db_engine(db_url))
    with get_session(engine) as session:
        session.add(RunRecord(id="r1", run_date="2026-12-30", mode="dry_run", status="completed"))
        session.flush()
        session.add(
            TopicRecord(
                run_id="r1",
                title="Agents Demo gsk_secret1234567890abcdef",
                format="map_mystery",
                embedding_json="[]",
                similarity_max=0.1,
            )
        )
        vid = VideoRecord(
            run_id="r1",
            title="Agents Demo",
            description="Desc",
            script_text="Script",
            video_path=str(tmp_path / "secret_local_path" / "short.mp4"),
            duration_sec=35.0,
            width=1080,
            height=1920,
            lufs=-14.0,
            buffer_status="buffered",
        )
        session.add(vid)
        session.flush()
        session.add(
            GateResultRecord(
                video_id=vid.id,
                originality_score=0.9,
                accuracy_score=1.0,
                policy_risk_score=0.0,
                tech_score=1.0,
                passed=True,
            )
        )

    out_path = export_sanitized_summary(settings=s)
    raw = out_path.read_text(encoding="utf-8")
    data = json.loads(raw)

    assert "gsk_secret1234567890abcdef" not in raw
    assert "secret_local_path" not in raw
    assert "[REDACTED]" in data["runs"][0]["topic"]
    assert data["stats"]["buffer_depth"] == 1
