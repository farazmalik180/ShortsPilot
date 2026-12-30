"""Agent 10: Analyst — aggregates video metrics, detects view drops, updates learning memory."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import UTC, datetime

from crewai import Agent
from crewai.tools import tool
from sqlalchemy import select
from sqlalchemy.orm import Session

from agents.base import build_crewai_agent
from models.config import Settings, get_settings
from models.db import LearningMemoryRecord, TopicRecord, UploadRecord, VideoRecord
from models.schemas import AnalystReport, ContentFormat
from tools.safety import CircuitBreakerManager


@tool("analyze_channel_performance")
def analyze_channel_performance_tool() -> str:
    """Summarize historical Short format performance from database."""
    return "Channel performance analysis queued."


def build_analyst_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Analyst Agent."""
    return build_crewai_agent(
        role="YouTube Shorts Growth & Safety Analyst",
        goal="Identify winning formats and detect abnormal view drops to feed Topic Strategist.",
        backstory=(
            "You analyze views and engagement per format, update the shared learning memory, "
            "and trip safety circuit breakers if view performance collapses abnormally."
        ),
        tools=[analyze_channel_performance_tool],
        settings=settings,
        fast=True,
    )


def run_analyst(session: Session, settings: Settings | None = None) -> AnalystReport:
    """Compute format rankings, detect abnormal view drops, and persist LearningMemoryRecord."""
    cfg = settings or get_settings()
    uploads = session.scalars(select(UploadRecord).order_by(UploadRecord.id.asc())).all()
    if not uploads:
        report = AnalystReport(
            videos_analyzed=0,
            avg_views=0.0,
            best_formats=[ContentFormat.LIVE_DEMO, ContentFormat.FRAMEWORK_COMPARISON],
            hook_insights="Insufficient live metrics yet; prioritizing live sandbox demos.",
            avoid_topics=[],
            abnormal_view_drop_detected=False,
            updated_at=datetime.now(UTC),
        )
        session.add(
            LearningMemoryRecord(
                best_formats_json=json.dumps([f.value for f in report.best_formats]),
                hook_insights=report.hook_insights,
                avoid_topics_json="[]",
            )
        )
        session.flush()
        return report

    format_views: dict[str, list[int]] = defaultdict(list)
    all_views: list[int] = []
    for up in uploads:
        all_views.append(up.views)
        vid = session.get(VideoRecord, up.video_id)
        if vid is None:
            continue
        topic = session.scalars(
            select(TopicRecord).where(TopicRecord.run_id == vid.run_id).limit(1)
        ).first()
        fmt = topic.format if topic else ContentFormat.LIVE_DEMO.value
        format_views[fmt].append(up.views)

    avg_views = round(sum(all_views) / max(1, len(all_views)), 2)

    # Trip abnormal view drop breaker if >= 3 prior non-zero videos drop below threshold
    non_zero_prior = [v for v in all_views[:-1] if v > 0]
    drop_detected = False
    if len(non_zero_prior) >= 3 and all_views[-1] >= 0:
        baseline = sum(non_zero_prior) / len(non_zero_prior)
        if baseline >= 50 and all_views[-1] < baseline * cfg.VIEW_DROP_RATIO_TRIP:
            drop_detected = True
            CircuitBreakerManager(session).trip(
                "abnormal_view_drops",
                f"Latest views ({all_views[-1]}) dropped below {cfg.VIEW_DROP_RATIO_TRIP:.0%} "
                f"of baseline ({baseline:.1f}).",
            )

    ranked_formats: list[ContentFormat] = []
    sorted_pairs = sorted(
        format_views.items(),
        key=lambda kv: sum(kv[1]) / max(1, len(kv[1])),
        reverse=True,
    )
    for fmt_name, _ in sorted_pairs:
        try:
            ranked_formats.append(ContentFormat(fmt_name))
        except ValueError:
            continue
    if not ranked_formats:
        ranked_formats = [ContentFormat.LIVE_DEMO]

    insights = (
        f"Analyzed {len(uploads)} upload(s); avg_views={avg_views:.1f}; "
        f"top_format={ranked_formats[0].value}."
    )
    session.add(
        LearningMemoryRecord(
            best_formats_json=json.dumps([f.value for f in ranked_formats]),
            hook_insights=insights,
            avoid_topics_json="[]",
        )
    )
    session.flush()

    return AnalystReport(
        videos_analyzed=len(uploads),
        avg_views=avg_views,
        best_formats=ranked_formats,
        hook_insights=insights,
        avoid_topics=[],
        abnormal_view_drop_detected=drop_detected,
        updated_at=datetime.now(UTC),
    )
