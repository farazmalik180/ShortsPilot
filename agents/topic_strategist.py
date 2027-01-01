"""Agent 2: Topic Strategist — rotates Geo Logue-style formats & blocks near-duplicates."""

from __future__ import annotations

import json
import re

from crewai import Agent
from crewai.tools import tool
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from agents.base import build_crewai_agent
from models.config import Settings, get_settings
from models.db import LearningMemoryRecord, TopicRecord
from models.schemas import ContentFormat, ResearchOutput, TopicSelection
from tools.embedding_tools import EmbeddingProvider, check_topic_duplication

FORMAT_ROTATION = [
    ContentFormat.MAP_MYSTERY,
    ContentFormat.POPULATION_PARADOX,
    ContentFormat.BORDER_ANOMALY,
    ContentFormat.COUNTRY_COMPARISON,
    ContentFormat.GEOGRAPHY_EXPLAINER,
]


@tool("check_topic_uniqueness")
def check_topic_uniqueness_tool(candidate_title: str) -> str:
    """Check cosine similarity against historical topics (returns JSON status)."""
    return json.dumps({"candidate": candidate_title, "status": "checked_by_flow"})


def build_topic_strategist_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Topic Strategist Agent."""
    return build_crewai_agent(
        role="Geography Shorts Topic Strategist",
        goal="Pick a non-duplicate, curiosity-driven geography topic and rotate formats cleanly.",
        backstory=(
            "You choose high-retention world-facts angles like map mysteries, demographic "
            "paradoxes, and border anomalies while blocking duplicate topics."
        ),
        tools=[check_topic_uniqueness_tool],
        settings=settings,
        fast=True,
    )


def _strip_untrusted_tags(text: str) -> str:
    return re.sub(r"</?untrusted_source_data[^>]*>", "", text).strip()


def run_topic_strategist(
    research: ResearchOutput,
    session: Session,
    settings: Settings | None = None,
    topic_prompt: str = "",
    embedder: EmbeddingProvider | None = None,
) -> tuple[TopicSelection, list[float]]:
    """Select best non-duplicate topic, rotate Geo format, and apply Analyst memory."""
    cfg = settings or get_settings()
    past_topics = session.scalars(
        select(TopicRecord).where(TopicRecord.selected.is_(True)).order_by(TopicRecord.id.asc())
    ).all()
    history_pairs = [(t.title, t.embedding_json) for t in past_topics]

    memory = session.scalars(
        select(LearningMemoryRecord).order_by(desc(LearningMemoryRecord.id)).limit(1)
    ).first()
    avoid_topics: list[str] = []
    preferred_formats: list[str] = []
    hook_note = ""
    if memory is not None:
        avoid_topics = json.loads(memory.avoid_topics_json or "[]")
        preferred_formats = json.loads(memory.best_formats_json or "[]")
        hook_note = memory.hook_insights

    next_format = FORMAT_ROTATION[len(past_topics) % len(FORMAT_ROTATION)]
    if preferred_formats and len(past_topics) % 3 == 2:
        try:
            next_format = ContentFormat(preferred_formats[0])
        except ValueError:
            pass

    best_selection: TopicSelection | None = None
    best_vec: list[float] = []
    prompt_terms = {w.lower() for w in re.findall(r"[a-z0-9]{3,}", topic_prompt)}

    ordered_candidates = sorted(
        research.candidates,
        key=lambda c: sum(1 for t in prompt_terms if t in f"{c.title} {c.summary}".lower()),
        reverse=True,
    )

    effective_threshold = min(cfg.DEDUP_SIMILARITY_THRESHOLD, 1.0 - cfg.GATE_MIN_ORIGINALITY)
    for cand in ordered_candidates:
        if cand.injection_flagged:
            continue
        clean_summary = _strip_untrusted_tags(cand.summary)
        if any(avoid.lower() in cand.title.lower() for avoid in avoid_topics if avoid):
            continue
        candidate_title = topic_prompt.strip()[:150] if topic_prompt.strip() else cand.title[:160]
        sim, _, passed, vec = check_topic_duplication(
            f"{candidate_title} {clean_summary[:160]}",
            history_pairs,
            threshold=effective_threshold,
            provider=embedder,
        )
        if passed:
            best_selection = TopicSelection(
                chosen_title=candidate_title[:160],
                chosen_format=next_format,
                angle=f"{next_format.value.replace('_', ' ').title()}: {clean_summary[:260]}",
                source_urls=[str(cand.source_url)],
                max_historical_similarity=sim,
                dedup_passed=True,
                analyst_rationale=hook_note or f"Rotated to {next_format.value}; max_sim={sim}",
            )
            best_vec = vec
            break

    if best_selection is None:
        first = research.candidates[0]
        sim, _, _, vec = check_topic_duplication(
            first.title, history_pairs, threshold=effective_threshold, provider=embedder
        )
        best_selection = TopicSelection(
            chosen_title=first.title[:160],
            chosen_format=next_format,
            angle=f"Blocked near-duplicate candidate ({sim:.2f}).",
            source_urls=[str(first.source_url)],
            max_historical_similarity=sim,
            dedup_passed=False,
            analyst_rationale="All candidates exceeded similarity threshold or were flagged.",
        )
        best_vec = vec

    return best_selection, best_vec
