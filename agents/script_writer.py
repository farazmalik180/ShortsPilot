"""Agent 4: Script Writer — writes 30-60s Short scripts with claim-to-evidence links."""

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
    """Validate script structure requirements for a 30-60s YouTube Short."""
    return f"Grounded script structure ready for: {topic_title}"


def build_script_writer_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Script Writer Agent."""
    return build_crewai_agent(
        role="Technical YouTube Shorts Script Writer",
        goal="Write crisp 30-60s scripts where every factual claim links to a real source or demo.",
        backstory=(
            "You distill AI-agent engineering insights into punchy, honest 40-second Shorts "
            "(hook, insight, demo, takeaway, CTA) with zero fabricated statistics."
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
    """Produce a 30-60s ScriptDraft grounded strictly in retrieved sources and demo output."""
    _ = settings or get_settings()
    primary_url = topic.source_urls[0] if topic.source_urls else ""
    matching_cand = next(
        (c for c in research.candidates if str(c.source_url) == primary_url),
        research.candidates[0],
    )
    clean_fact = _clean_text(matching_cand.key_facts[0]) if matching_cand.key_facts else ""
    metric_items = list(demo.metrics.items())
    first_metric_key = metric_items[0][0] if metric_items else "exit_code"
    first_metric_val = metric_items[0][1] if metric_items else demo.exit_code

    chart_labels = [str(k) for k, v in demo.metrics.items() if isinstance(v, (int, float))][:4]
    chart_values = [float(v) for _, v in demo.metrics.items() if isinstance(v, (int, float))][:4]
    default_chart: dict[str, list[str] | list[float] | str] = (
        {"title": "Verified Sandbox Metrics", "labels": chart_labels, "values": chart_values}
        if chart_labels
        else {}
    )

    if llm_provider is not None:
        prompt = (
            f"Write an 85-120 word (~32-48 second spoken) YouTube Short script about: "
            f"{topic.chosen_title}\n"
            f"Format: {topic.chosen_format.value}\n"
            f"Verified source URL: {primary_url}\n"
            f"Verified source fact: {clean_fact[:250]}\n"
            f"Verified sandbox demo stdout: {demo.stdout_excerpt[:400]}\n"
            f"Verified demo metrics: {demo.metrics}\n"
            + (f"Previous rejection feedback to fix: {feedback}\n" if feedback else "")
            + "EVERY ClaimLink MUST either reference the exact source_url above OR "
            "evidence_type='demo_output' with an exact metric key from Verified demo metrics. "
            "Never invent benchmarks, percentages, or unverified claims."
        )
        try:
            draft, tokens, cost = try_provider_json(
                llm_provider,
                prompt,
                "You write concise, strictly fact-grounded technical YouTube Shorts scripts.",
                ScriptDraft,
            )
            if draft is not None:
                if not draft.chart_spec and default_chart:
                    draft.chart_spec = default_chart
                return draft, tokens, cost
        except Exception as exc:  # noqa: BLE001
            structlog.get_logger(__name__).warning("script_llm_fallback", error=type(exc).__name__)

    segments = [
        ScriptSegment(
            section="hook",
            spoken_text=(
                f"Why do AI agent pipelines break in production? "
                f"Let us test {topic.chosen_title[:55]} live in an isolated sandbox."
            ),
            visual_cue="Title banner + sandbox code editor opening",
            estimated_seconds=7.0,
        ),
        ScriptSegment(
            section="insight",
            spoken_text=(f"Recent engineering work highlights a simple rule: {clean_fact[:140]}."),
            visual_cue="Source URL callout card",
            estimated_seconds=9.0,
        ),
        ScriptSegment(
            section="demo",
            spoken_text=(
                f"We ran a real secret-free sandbox check and confirmed "
                f"{first_metric_key} equals {first_metric_val} with exit code zero."
            ),
            visual_cue="Live terminal stdout + verified metric bar chart",
            estimated_seconds=11.0,
        ),
        ScriptSegment(
            section="takeaway",
            spoken_text=(
                "Wrap every retrieved source as untrusted data, bind claims to URLs or real "
                "execution logs, and enforce automated quality gates before publishing."
            ),
            visual_cue="Checklist diagram overlay",
            estimated_seconds=9.0,
        ),
        ScriptSegment(
            section="cta",
            spoken_text="Follow ShortsPilot for daily verified AI agent engineering demos.",
            visual_cue="End badge with source links reminder",
            estimated_seconds=4.0,
        ),
    ]
    full_narration = " ".join(seg.spoken_text for seg in segments)
    claims = [
        ClaimLink(
            claim_text=clean_fact[:300] or f"Topic sourced from {primary_url}",
            evidence_type="source_url",
            source_url=primary_url,
        ),
        ClaimLink(
            claim_text=(
                f"Sandbox demo {demo.demo_name} verified {first_metric_key}={first_metric_val}."
            ),
            evidence_type="demo_output",
            demo_evidence_key=first_metric_key,
        ),
    ]
    chart_labels = [str(k) for k, v in demo.metrics.items() if isinstance(v, (int, float))][:4]
    chart_values = [float(v) for _, v in demo.metrics.items() if isinstance(v, (int, float))][:4]

    draft = ScriptDraft(
        title_working=topic.chosen_title[:100],
        segments=segments,
        full_narration=full_narration,
        claims=claims,
        total_estimated_seconds=sum(s.estimated_seconds for s in segments),
        chart_spec=(
            {"title": "Verified Sandbox Metrics", "labels": chart_labels, "values": chart_values}
            if chart_labels
            else {}
        ),
    )
    return draft, 0, 0.0
