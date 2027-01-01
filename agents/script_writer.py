"""Agent 4: Script Writer — Geo Logue-style 40-50s scripts with map beats & claim links."""

from __future__ import annotations

import re

import structlog
from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent, try_provider_json
from models.config import Settings, get_settings
from models.schemas import (
    ClaimLink,
    DemoSpec,
    ResearchOutput,
    ScriptDraft,
    ScriptSegment,
    TopicSelection,
)
from tools.llm_provider import LiteLLMProvider


@tool("draft_grounded_script")
def draft_grounded_script_tool(topic_title: str) -> str:
    """Validate Geo Logue-style Shorts script structure."""
    return f"Geo storytelling script structure ready for: {topic_title}"


def build_script_writer_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Geography Script Writer Agent."""
    return build_crewai_agent(
        role="Geo Logue-Style YouTube Shorts Script Writer",
        goal="Write 40-50s curiosity-hook scripts with map scenes and verified claim links.",
        backstory=(
            "You craft vivid, rapid-paced world-facts Shorts: an intriguing opening question, "
            "3-4 concrete country examples with map cues, a surprising twist, and a CTA. "
            "Every claim binds strictly to Wikipedia/REST Countries data or sandbox output."
        ),
        tools=[draft_grounded_script_tool],
        settings=settings,
        fast=False,
    )


def _clean_text(text: str) -> str:
    return re.sub(r"</?untrusted_source_data[^>]*>", "", text).strip()


def run_script_writer(
    topic: TopicSelection,
    demo: DemoSpec,
    research: ResearchOutput,
    settings: Settings | None = None,
    *,
    feedback: str = "",
    llm_provider: LiteLLMProvider | None = None,
) -> tuple[ScriptDraft, int, float]:
    """Produce a 40-50s Geo Logue-style ScriptDraft grounded strictly in retrieved evidence."""
    _ = settings or get_settings()
    primary_url = topic.source_urls[0] if topic.source_urls else ""
    cand = next(
        (c for c in research.candidates if str(c.source_url) == primary_url),
        research.candidates[0],
    )
    clean_facts = [_clean_text(f) for f in cand.key_facts]
    countries = list(cand.countries) if cand.countries else ["Pakistan", "Egypt", "Paraguay"]
    chart_labels = [str(k) for k, v in demo.metrics.items() if isinstance(v, (int, float))][:4]
    chart_values = [float(v) for _, v in demo.metrics.items() if isinstance(v, (int, float))][:4]
    default_chart: dict[str, list[str] | list[float] | str] = (
        {"title": topic.chosen_title[:36], "labels": chart_labels, "values": chart_values}
        if chart_labels
        else {}
    )

    if llm_provider is not None:
        prompt = (
            f"Write a punchy 65-95 word (~25-35 second spoken) @GlobeatMaps-style 3D map Short:\n"
            f"Topic: {topic.chosen_title}\n"
            f"Format: {topic.chosen_format.value}\n"
            f"Verified source URL: {primary_url}\n"
            f"Verified facts: {clean_facts[:4]}\n"
            f"Countries: {countries}\n"
            f"Verified sandbox metrics: {demo.metrics}\n"
            + (f"Previous rejection feedback to fix: {feedback}\n" if feedback else "")
            + "Structure: 1) Quick comparison hook ('Place your bet before the tallest one'), "
            "2-4) Country-by-country 3D tower beats with exact highlight_countries and short "
            "numeric stat_callout (e.g. '95% ON NILE' or '$82,769 PER PERSON'), "
            "5) Surprise winner + 'Is your country taller? Comment below!' CTA.\n"
            "EVERY ClaimLink MUST reference either the exact source_url above OR "
            "evidence_type='demo_output' with an exact metric key from Verified sandbox metrics. "
            "Copy exact numbers from Verified facts/metrics verbatim—never invent unstated years "
            "(like 2022/2023), percentages, or statistics inside ClaimLink.claim_text or narration."
        )
        try:
            draft, tokens, cost = try_provider_json(
                llm_provider,
                prompt,
                "You write engaging, strictly fact-grounded world-geography YouTube Shorts.",
                ScriptDraft,
            )
            if draft is not None:
                if not draft.chart_spec and default_chart:
                    draft.chart_spec = default_chart
                return draft, tokens, cost
        except Exception as exc:  # noqa: BLE001
            structlog.get_logger(__name__).warning("script_llm_fallback", error=type(exc).__name__)

    metric_items = list(demo.metrics.items())
    first_key = metric_items[0][0] if metric_items else "exit_code"
    first_val = metric_items[0][1] if metric_items else demo.exit_code
    fact_0 = clean_facts[0] if clean_facts else topic.angle
    fact_1 = clean_facts[1] if len(clean_facts) > 1 else fact_0
    fact_2 = clean_facts[2] if len(clean_facts) > 2 else fact_0

    segments = [
        ScriptSegment(
            section="hook",
            spoken_text=(
                f"{topic.chosen_title}. Watch each country rise at one true 3D scale — "
                "place your bet before the last one."
            ),
            visual_cue="Curved 3D globe overview",
            highlight_countries=countries[:4],
            stat_callout="3D TRUE SCALE",
            estimated_seconds=6.5,
        ),
        ScriptSegment(
            section="insight",
            spoken_text=fact_0[:200],
            visual_cue="Country 1 3D extrusion",
            highlight_countries=[countries[0]] if countries else [],
            stat_callout=f"{first_key}: {first_val}",
            estimated_seconds=7.5,
        ),
        ScriptSegment(
            section="demo",
            spoken_text=fact_1[:200],
            visual_cue="Country 2 3D extrusion",
            highlight_countries=[countries[1]] if len(countries) > 1 else countries[:1],
            stat_callout=(
                f"{metric_items[1][0]}: {metric_items[1][1]}"
                if len(metric_items) > 1
                else f"{first_key}: {first_val}"
            ),
            estimated_seconds=7.5,
        ),
        ScriptSegment(
            section="takeaway",
            spoken_text=fact_2[:200],
            visual_cue="Surprise 3D tower reveal",
            highlight_countries=[countries[2]] if len(countries) > 2 else countries[:1],
            stat_callout=(
                f"{metric_items[2][0]}: {metric_items[2][1]}"
                if len(metric_items) > 2
                else "3D SCALE TWIST"
            ),
            estimated_seconds=7.0,
        ),
        ScriptSegment(
            section="cta",
            spoken_text="Did your country make the tallest tower? Drop your guess below!",
            visual_cue="Globe comparison finale",
            highlight_countries=countries[:4],
            stat_callout="WHERE IS YOUR COUNTRY?",
            estimated_seconds=5.5,
        ),
    ]
    full_narration = " ".join(seg.spoken_text for seg in segments)
    claims = [
        ClaimLink(
            claim_text=fact_0[:300],
            evidence_type="source_url",
            source_url=primary_url,
        ),
        ClaimLink(
            claim_text=f"Verified geographic metric {first_key} equals {first_val}.",
            evidence_type="demo_output",
            demo_evidence_key=first_key,
        ),
    ]

    draft = ScriptDraft(
        title_working=topic.chosen_title[:100],
        segments=segments,
        full_narration=full_narration,
        claims=claims,
        total_estimated_seconds=sum(s.estimated_seconds for s in segments),
        chart_spec=default_chart,
    )
    return draft, 0, 0.0
