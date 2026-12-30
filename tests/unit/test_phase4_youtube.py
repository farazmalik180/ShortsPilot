"""Unit tests for Phase 4: YouTube Data API v3 upload payload, schedule, idempotency, reconcile."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from models.config import RunMode, Settings
from models.db import RunRecord, VideoRecord, create_db_engine, get_session, init_db
from models.schemas import MetadataPackage
from tools.safety import CircuitBreakerManager
from tools.youtube_client import YouTubeClient, compute_next_publish_at


def _seed_video(session, video_path: Path, run_id: str = "run-yt-1") -> int:  # type: ignore[no-untyped-def]
    session.add(RunRecord(id=run_id, run_date="2026-12-30", mode="live"))
    session.flush()
    vid = VideoRecord(
        run_id=run_id,
        title="CrewAI Flows in 45s",
        description="Source: https://github.com/crewAIInc/crewAI",
        script_text="Script body",
        video_path=str(video_path),
        duration_sec=42.0,
        width=1080,
        height=1920,
        lufs=-14.0,
        buffer_status="approved",
    )
    session.add(vid)
    session.flush()
    return vid.id


def test_compute_next_publish_at_karachi_timezone() -> None:
    tz = ZoneInfo("Asia/Karachi")  # UTC+5
    # Before 19:00 -> same day 19:00 PKT == 14:00Z
    morning = datetime(2026, 12, 30, 14, 0, tzinfo=tz)
    assert compute_next_publish_at("19:00", "Asia/Karachi", now=morning) == "2026-12-30T14:00:00Z"

    # After 19:00 -> next day 19:00 PKT == 14:00Z
    evening = datetime(2026, 12, 30, 20, 0, tzinfo=tz)
    assert compute_next_publish_at("19:00", "Asia/Karachi", now=evening) == "2026-12-31T14:00:00Z"


def test_dry_run_skips_network_and_is_idempotent(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'yt_dry.db'}"
    settings = Settings(DATABASE_URL=db_url, MODE=RunMode.DRY_RUN)
    engine = init_db(create_db_engine(db_url))
    fake_mp4 = tmp_path / "short.mp4"
    fake_mp4.write_bytes(b"mp4")
    meta = MetadataPackage(
        title="CrewAI Flows in 45 Seconds",
        description="Real demo.\nSource: https://github.com/crewAIInc/crewAI",
        tags=["ai agents", "crewai", "python"],
        contains_synthetic_media=True,
    )

    with get_session(engine) as session:
        vid_id = _seed_video(session, fake_mp4)
        client = YouTubeClient(settings=settings)
        r1 = client.publish_short(
            session=session,
            video_db_id=vid_id,
            video_path=fake_mp4,
            metadata=meta,
        )
        r2 = client.publish_short(
            session=session,
            video_db_id=vid_id,
            video_path=fake_mp4,
            metadata=meta,
        )
        assert r1.action == "dry_run"
        assert r1.youtube_video_id == r2.youtube_video_id
        assert r2.quota_units_used == 0


def test_live_upload_sets_explicit_private_publish_at_and_synthetic(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'yt_live.db'}"
    settings = Settings(DATABASE_URL=db_url, MODE=RunMode.LIVE)
    engine = init_db(create_db_engine(db_url))
    fake_mp4 = tmp_path / "short.mp4"
    fake_mp4.write_bytes(b"mp4bytes")

    mock_service = MagicMock()
    insert_req = MagicMock()
    insert_req.next_chunk.return_value = (None, {"id": "yt_abc123"})
    mock_service.videos.return_value.insert.return_value = insert_req
    mock_service.videos.return_value.list.return_value.execute.return_value = {
        "items": [
            {
                "id": "yt_abc123",
                "status": {
                    "uploadStatus": "rejected",
                    "privacyStatus": "private",
                    "rejectionReason": "copyright",
                },
                "statistics": {"viewCount": "0", "likeCount": "0"},
            }
        ]
    }

    meta = MetadataPackage(
        title="Sandboxed Agent Tooling",
        description="Verified demo.\nhttps://arxiv.org/abs/2402.04253",
        tags=["ai agents", "security", "python"],
        contains_synthetic_media=True,
    )
    now = datetime(2026, 12, 30, 14, 0, tzinfo=ZoneInfo("Asia/Karachi"))

    with get_session(engine) as session:
        vid_id = _seed_video(session, fake_mp4, "run-yt-live")
        client = YouTubeClient(settings=settings, service=mock_service)
        receipt = client.publish_short(
            session=session,
            video_db_id=vid_id,
            video_path=fake_mp4,
            metadata=meta,
            now=now,
        )
        assert receipt.action == "scheduled_live"
        assert receipt.youtube_video_id == "yt_abc123"
        assert receipt.privacy_status == "private"
        assert receipt.publish_at == "2026-12-30T14:00:00Z"
        assert receipt.contains_synthetic_media is True
        assert receipt.quota_units_used == 1

        # Verify exact API call payload
        call_kwargs = mock_service.videos.return_value.insert.call_args.kwargs
        assert call_kwargs["body"]["status"]["privacyStatus"] == "private"
        assert call_kwargs["body"]["status"]["publishAt"] == "2026-12-30T14:00:00Z"
        assert call_kwargs["body"]["status"]["containsSyntheticMedia"] is True
        assert call_kwargs["body"]["status"]["selfDeclaredMadeForKids"] is False

        # Reconcile triggers copyright_policy_notices circuit breaker when rejected
        client.reconcile_uploads(session)
        blocked, reasons = CircuitBreakerManager(session).is_blocked()
        assert blocked is True
        assert any("copyright_policy_notices" in r for r in reasons)
