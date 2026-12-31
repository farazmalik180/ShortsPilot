"""Agent 6: Video Producer — renders multi-scene animated 9:16 map Shorts + Piper TTS."""

from __future__ import annotations

from pathlib import Path

from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent
from models.config import Settings, get_settings
from models.schemas import DemoSpec, ScriptDraft, TopicSelection, VideoProductionResult
from tools.video_tools import assemble_geo_short_video


@tool("produce_vertical_short")
def produce_vertical_short_tool(title: str) -> str:
    """Confirm deterministic multi-scene 9:16 map Short rendering specifications."""
    return f"1080x1920 animated vector map Short queued for: {title}"


def build_video_producer_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Video Producer Agent."""
    return build_crewai_agent(
        role="Animated Geography Video Producer",
        goal="Assemble multi-scene 9:16 map animations with Piper narration and crisp captions.",
        backstory=(
            "You transform verified geography scripts into dynamic full-screen map zooms, "
            "data charts, natural Piper speech, and perfectly synced captions at -14 LUFS."
        ),
        tools=[produce_vertical_short_tool],
        settings=settings,
        fast=True,
    )


def run_video_producer(
    topic: TopicSelection,
    demo: DemoSpec,
    script: ScriptDraft,
    output_dir: Path,
    settings: Settings | None = None,
) -> VideoProductionResult:
    """Render multi-scene animated map video synced per segment to Piper TTS audio."""
    cfg = settings or get_settings()
    output_dir.mkdir(parents=True, exist_ok=True)
    _ = demo
    default_countries: list[str] = []
    for seg in script.segments:
        default_countries.extend(seg.highlight_countries)
    if not default_countries:
        default_countries = ["Pakistan", "Egypt", "Paraguay"]

    return assemble_geo_short_video(
        title=topic.chosen_title,
        format_label=topic.chosen_format.value,
        segments=script.segments,
        default_countries=default_countries,
        chart_spec=script.chart_spec,
        output_dir=output_dir,
        settings=cfg,
        demo_metrics=demo.metrics,
    )
