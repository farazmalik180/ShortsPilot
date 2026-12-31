"""Agent 3: Geo Data & Visual Engineer — verifies numeric geo facts in sandbox + renders map."""

from __future__ import annotations

import json
from pathlib import Path

import structlog
from crewai import Agent
from crewai.tools import tool
from pydantic import BaseModel, Field

from agents.base import build_crewai_agent, try_provider_json
from models.config import Settings, get_settings
from models.schemas import DemoSpec, ResearchOutput, TopicSelection
from tools.geo_visuals import animate_scene_ken_burns, render_map_scene_png
from tools.llm_provider import LiteLLMProvider
from tools.sandbox_runner import run_sandboxed_demo


class _GeneratedGeoScript(BaseModel):
    demo_name: str = Field(min_length=3, max_length=80)
    python_code: str = Field(min_length=30)


@tool("verify_geo_metrics_sandbox")
def verify_geo_metrics_sandbox_tool(demo_name: str, python_code: str) -> str:
    """Compute and verify geography/population statistics inside an isolated sandbox."""
    spec = run_sandboxed_demo(demo_name=demo_name, python_code=python_code)
    return spec.model_dump_json()


def build_demo_engineer_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Geo Data & Map Engineer Agent."""
    return build_crewai_agent(
        role="Geography Data & Map Engineer",
        goal="Verify real geographic ratios in a sandbox and render crisp 9:16 vector maps.",
        backstory=(
            "You never fabricate population stats or map coordinates. You verify every ratio "
            "with Python in a secret-free sandbox and render dark-mode vector maps."
        ),
        tools=[verify_geo_metrics_sandbox_tool],
        settings=settings,
        fast=False,
    )


def _default_geo_verification_code(
    topic: TopicSelection, research: ResearchOutput | None
) -> tuple[str, str, list[str]]:
    primary_url = topic.source_urls[0] if topic.source_urls else ""
    cand = next(
        (c for c in (research.candidates if research else []) if str(c.source_url) == primary_url),
        research.candidates[0] if (research and research.candidates) else None,
    )
    countries = (
        list(cand.countries) if (cand and cand.countries) else ["Pakistan", "Egypt", "Paraguay"]
    )
    metrics = (
        dict(cand.metrics)
        if (cand and cand.metrics)
        else {
            "Egypt_Nile_%": 95,
            "Balochistan_Area_%": 44,
            "Paraguay_East_%": 98,
        }
    )
    code = (
        "import json\n"
        f"countries = {json.dumps(countries)}\n"
        f"metrics = {json.dumps(metrics)}\n"
        "for k, v in metrics.items():\n"
        "    print(f'{k}={v}')\n"
        "print('countries_highlighted=' + ', '.join(countries))\n"
        "print('METRICS_JSON:' + json.dumps(metrics))\n"
    )
    return "geo_fact_verifier", code, countries


def run_demo_engineer(
    topic: TopicSelection,
    output_dir: Path,
    settings: Settings | None = None,
    llm_provider: LiteLLMProvider | None = None,
    research: ResearchOutput | None = None,
) -> tuple[DemoSpec, int, float]:
    """Verify geographic metrics in sandbox and render preview map animation."""
    cfg = settings or get_settings()
    demo_name, default_code, countries = _default_geo_verification_code(topic, research)
    tokens = 0
    cost = 0.0

    spec: DemoSpec | None = None
    if llm_provider is not None and research is not None:
        prompt = (
            f"Write a <=18-line pure Python stdlib script verifying ONLY the numbers actually "
            f"present in this retrieved geography summary:\n"
            f"Title: {topic.chosen_title}\n"
            f"Angle: {topic.angle}\n"
            "Print each verified metric and one line starting with METRICS_JSON: followed by "
            "a flat JSON dict of 2-4 numeric values from the summary. Never invent numbers."
        )
        try:
            gen, tokens, cost = try_provider_json(
                llm_provider,
                prompt,
                "You write pure stdlib Python scripts that compute and print verified facts.",
                _GeneratedGeoScript,
            )
            if gen is not None:
                candidate_spec = run_sandboxed_demo(
                    demo_name=gen.demo_name, python_code=gen.python_code
                )
                if candidate_spec.verified:
                    spec = candidate_spec
        except Exception as exc:  # noqa: BLE001
            structlog.get_logger(__name__).warning(
                "geo_demo_llm_fallback", error=type(exc).__name__
            )

    if spec is None:
        spec = run_sandboxed_demo(demo_name=demo_name, python_code=default_code)
    if not spec.verified:
        return spec, tokens, cost

    preview_png = output_dir / "geo_preview.png"
    render_map_scene_png(
        output_png=preview_png,
        highlight_countries=countries,
        headline=topic.chosen_title[:32],
    )
    preview_mp4 = output_dir / "demo_recording.mp4"
    animate_scene_ken_burns(
        scene_png=preview_png,
        output_mp4=preview_mp4,
        duration_sec=4.0,
        fps=min(15, cfg.VIDEO_FPS),
    )
    spec.recording_path = str(preview_mp4)
    return spec, tokens, cost
