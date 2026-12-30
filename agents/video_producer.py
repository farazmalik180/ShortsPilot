"""Agent 6: Video Producer — deterministically renders 9:16 video, TTS audio, and STT captions."""

from __future__ import annotations

from pathlib import Path

from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent
from models.config import Settings, get_settings
from models.schemas import DemoSpec, ScriptDraft, TopicSelection, VideoProductionResult
from tools.stt_provider import get_stt_provider
from tools.tts_provider import get_tts_provider
from tools.video_tools import assemble_short_video


@tool("produce_vertical_short")
def produce_vertical_short_tool(title: str) -> str:
    """Confirm deterministic 9:16 MP4 rendering specifications."""
    return f"1080x1920 vertical FFmpeg+MoviePy assembly queued for: {title}"


def build_video_producer_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Video Producer Agent."""
    return build_crewai_agent(
        role="Deterministic Video Producer",
        goal="Assemble crisp 9:16 Shorts with synced captions, charts, and -14 LUFS audio.",
        backstory=(
            "You combine open-source TTS narration, STT caption alignment, programmatic "
            "metric charts, and real terminal recordings into compliant 1080x1920 Shorts."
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
    """Synthesize voiceover, align captions, and render 9:16 MP4."""
    cfg = settings or get_settings()
    output_dir.mkdir(parents=True, exist_ok=True)

    tts = get_tts_provider(cfg)
    tts_res = tts.synthesize(script.full_narration, output_dir / "narration_raw.wav")

    stt = get_stt_provider(cfg)
    cues = stt.align_captions(tts_res.audio_path, script.full_narration)

    return assemble_short_video(
        title=topic.chosen_title,
        format_label=topic.chosen_format.value,
        demo_video_path=Path(demo.recording_path),
        narration_wav_path=tts_res.audio_path,
        caption_cues=cues,
        chart_spec=script.chart_spec,
        output_dir=output_dir,
        tts_backend=tts_res.backend,
        stt_backend=stt.backend_name,
        settings=cfg,
    )
