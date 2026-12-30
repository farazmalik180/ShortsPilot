"""Sanitized public JSON summary exporter for the Hugging Face Space dashboard."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from models.config import Settings, get_settings
from models.db import (
    GateResultRecord,
    RunRecord,
    TopicRecord,
    UploadRecord,
    VideoRecord,
    create_db_engine,
    get_session,
    init_db,
)
from tools.safety import BufferManager

_SECRET_LEAK_RE = re.compile(
    r"(gsk_[A-Za-z0-9]+|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9\-._]+|hf_[A-Za-z0-9]+)",
    re.IGNORECASE,
)


def _scrub_public_str(value: str) -> str:
    return _SECRET_LEAK_RE.sub("[REDACTED]", value)[:240]


def build_sanitized_summary(session: Session, settings: Settings) -> dict[str, Any]:
    """Generate a public-safe JSON summary with zero secrets, tokens, or local paths."""
    runs = session.scalars(select(RunRecord).order_by(desc(RunRecord.started_at)).limit(60)).all()
    buf_depth = BufferManager(session).count_buffered()

    history: list[dict[str, Any]] = []
    orig_scores: list[float] = []
    acc_scores: list[float] = []
    tech_scores: list[float] = []
    format_counts: dict[str, int] = {}
    published_count = 0

    for run in runs:
        topic = session.scalars(
            select(TopicRecord).where(TopicRecord.run_id == run.id).limit(1)
        ).first()
        video = session.scalars(
            select(VideoRecord)
            .where(VideoRecord.run_id == run.id)
            .order_by(desc(VideoRecord.id))
            .limit(1)
        ).first()
        gate = (
            session.scalars(
                select(GateResultRecord)
                .where(GateResultRecord.video_id == video.id)
                .order_by(desc(GateResultRecord.id))
                .limit(1)
            ).first()
            if video
            else None
        )
        upload = (
            session.scalars(
                select(UploadRecord).where(UploadRecord.video_id == video.id).limit(1)
            ).first()
            if video
            else None
        )

        fmt = topic.format if topic else "unknown"
        format_counts[fmt] = format_counts.get(fmt, 0) + 1

        if gate is not None:
            orig_scores.append(gate.originality_score)
            acc_scores.append(gate.accuracy_score)
            tech_scores.append(gate.tech_score)

        youtube_url = ""
        if upload and upload.youtube_video_id and not upload.youtube_video_id.startswith("dryrun_"):
            if upload.reconciled_status == "public":
                youtube_url = f"https://www.youtube.com/shorts/{upload.youtube_video_id}"
                published_count += 1

        history.append(
            {
                "run_date": run.run_date,
                "mode": run.mode,
                "status": run.status,
                "topic": _scrub_public_str(topic.title if topic else "N/A"),
                "format": fmt,
                "gate_passed": gate.passed if gate else False,
                "originality": round(gate.originality_score, 3) if gate else 0.0,
                "accuracy": round(gate.accuracy_score, 3) if gate else 0.0,
                "policy_risk": round(gate.policy_risk_score, 3) if gate else 0.0,
                "tech_score": round(gate.tech_score, 3) if gate else 0.0,
                "youtube_url": youtube_url,
                "views": upload.views if upload else 0,
            }
        )

    passed_runs = sum(1 for h in history if h["gate_passed"])
    return {
        "project": "ShortsPilot",
        "generated_at": datetime.now(UTC).isoformat(),
        "timezone": settings.TIMEZONE,
        "publish_time": settings.PUBLISH_TIME,
        "mode": settings.MODE.value,
        "stats": {
            "total_runs": len(history),
            "gate_pass_rate": round(passed_runs / max(1, len(history)), 3),
            "buffer_depth": buf_depth,
            "published_live_count": published_count,
            "avg_originality": round(sum(orig_scores) / max(1, len(orig_scores)), 3),
            "avg_accuracy": round(sum(acc_scores) / max(1, len(acc_scores)), 3),
            "avg_tech_score": round(sum(tech_scores) / max(1, len(tech_scores)), 3),
        },
        "format_counts": format_counts,
        "runs": history,
    }


def export_sanitized_summary(
    output_path: Path | None = None,
    settings: Settings | None = None,
    session: Session | None = None,
) -> Path:
    """Export sanitized summary JSON to disk for the Hugging Face Space."""
    cfg = settings or get_settings()
    target = output_path or cfg.SANITIZED_SUMMARY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if session is not None:
        summary = build_sanitized_summary(session, cfg)
    else:
        engine = init_db(create_db_engine(cfg.DATABASE_URL))
        with get_session(engine) as own_session:
            summary = build_sanitized_summary(own_session, cfg)
    target.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return target


if __name__ == "__main__":
    out = export_sanitized_summary()
    print(f"Exported sanitized summary to {out}")
