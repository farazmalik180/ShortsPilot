"""Agent 9: Publisher — idempotently uploads only gate-approved Shorts per MODE."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from crewai import Agent
from crewai.tools import tool
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.base import build_crewai_agent
from models.config import RunMode, Settings, get_settings
from models.db import UploadRecord
from models.schemas import GateDecision, MetadataPackage, PublishReceipt
from tools.youtube_client import YouTubeClient


@tool("publish_approved_short")
def publish_approved_short_tool(video_title: str, mode: str) -> str:
    """Check publish eligibility for a gate-approved video."""
    return f"Ready to publish '{video_title}' in mode={mode}"


def build_publisher_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Publisher Agent."""
    return build_crewai_agent(
        role="Idempotent YouTube Publisher",
        goal="Publish only gate-approved Shorts according to MODE and reconcile upload state.",
        backstory=(
            "You strictly refuse to upload any video that failed the Compliance Gate. "
            "You enforce daily upload caps, privacyStatus=private, and schedule reconciliation."
        ),
        tools=[publish_approved_short_tool],
        settings=settings,
        fast=True,
    )


def run_publisher(
    *,
    session: Session,
    video_db_id: int,
    video_path: Path,
    metadata: MetadataPackage,
    gate: GateDecision,
    run_date: str,
    settings: Settings | None = None,
    youtube_client: YouTubeClient | None = None,
    now: datetime | None = None,
) -> PublishReceipt:
    """Execute idempotent publishing if and only if every gate threshold passed."""
    cfg = settings or get_settings()
    if not gate.passed:
        return PublishReceipt(
            action="skipped",
            privacy_status="private",
            contains_synthetic_media=metadata.contains_synthetic_media,
            reconciled=False,
            quota_units_used=0,
            notes=f"Blocked by Compliance Gate: {'; '.join(gate.reasons)}",
        )

    # Enforce daily upload cap for real uploads
    if cfg.MODE != RunMode.DRY_RUN:
        today_uploads = session.scalars(
            select(UploadRecord).where(
                UploadRecord.mode != RunMode.DRY_RUN.value,
                UploadRecord.publish_at.like(f"{run_date}%"),
            )
        ).all()
        if len(today_uploads) >= cfg.DAILY_UPLOAD_CAP:
            return PublishReceipt(
                action="skipped",
                privacy_status="private",
                contains_synthetic_media=metadata.contains_synthetic_media,
                reconciled=True,
                quota_units_used=0,
                notes=f"Daily upload cap ({cfg.DAILY_UPLOAD_CAP}) already reached for {run_date}.",
            )

    yt = youtube_client or YouTubeClient(settings=cfg)
    if cfg.MODE != RunMode.DRY_RUN:
        yt.reconcile_uploads(session)

    return yt.publish_short(
        session=session,
        video_db_id=video_db_id,
        video_path=video_path,
        metadata=metadata,
        now=now,
    )
