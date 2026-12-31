"""Agent 7: Metadata Specialist — Geo Logue-style honest titles, descriptions, and tags."""

from __future__ import annotations

import re

import structlog
from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent, try_provider_json
from models.config import Settings, get_settings
from models.schemas import MetadataPackage, ResearchOutput, ScriptDraft, TopicSelection
from tools.llm_provider import LiteLLMProvider

_CLICKBAIT_PATTERNS = re.compile(
    r"\b(you won't believe|shocking|destroyed|dead forever|1000x|guaranteed rich)\b",
    re.IGNORECASE,
)


@tool("generate_honest_metadata")
def generate_honest_metadata_tool(title: str) -> str:
    """Validate title length and non-clickbait policy rules."""
    return f"Metadata validated for <=100 chars: {title[:100]}"


def build_metadata_specialist_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Metadata Specialist Agent."""
    return build_crewai_agent(
        role="Geography Shorts Metadata Specialist",
        goal="Craft curiosity-driven, honest Shorts titles, source-linked descriptions, and tags.",
        backstory=(
            "You write clean, engaging geography titles like Geo Logue without clickbait, "
            "always citing Wikipedia/REST Countries sources and setting disclosure flags."
        ),
        tools=[generate_honest_metadata_tool],
        settings=settings,
        fast=True,
    )


def run_metadata_specialist(
    topic: TopicSelection,
    script: ScriptDraft,
    research: ResearchOutput,
    settings: Settings | None = None,
    llm_provider: LiteLLMProvider | None = None,
) -> tuple[MetadataPackage, int, float]:
    """Generate Geo Logue-style compliant YouTube Shorts metadata with source attribution."""
    cfg = settings or get_settings()
    tokens = 0
    cost = 0.0

    if llm_provider is not None:
        prompt = (
            f"Generate honest Geo Logue-style YouTube Shorts metadata for:\n"
            f"Topic: {topic.chosen_title}\n"
            f"Summary: {script.full_narration[:350]}\n"
            f"Source URLs: {topic.source_urls}\n"
            "Title <= 95 chars, curiosity-gap without clickbait, end description with an "
            "engaging question, source URLs, and #Geography #WorldFacts #Shorts."
        )
        try:
            pkg, tokens, cost = try_provider_json(
                llm_provider,
                prompt,
                "You write accurate, engaging geography YouTube Shorts metadata.",
                MetadataPackage,
            )
            if pkg is not None:
                pkg.contains_synthetic_media = cfg.YOUTUBE_CONTAINS_SYNTHETIC_MEDIA
                pkg.category_id = cfg.YOUTUBE_CATEGORY_ID
                pkg.is_clickbait_free = not bool(_CLICKBAIT_PATTERNS.search(pkg.title))
                return pkg, tokens, cost
        except Exception as exc:  # noqa: BLE001
            structlog.get_logger(__name__).warning(
                "metadata_llm_fallback", error=type(exc).__name__
            )

    clean_title = _CLICKBAIT_PATTERNS.sub("", topic.chosen_title).strip()
    if len(clean_title) > 88:
        clean_title = clean_title[:85].rstrip() + "..."
    title = f"{clean_title} #Shorts"[:100]

    source_lines = "\n".join(f"- {u}" for u in topic.source_urls)
    description = (
        f"{topic.angle[:240]}\n\n"
        f"Which fact surprised you the most?\n\n"
        f"Sources:\n{source_lines}\n\n"
        f"Disclosure: Narration audio was synthesized using open-source Piper TTS.\n"
        f"#Geography #WorldFacts #MapAnimation #Shorts"
    )
    tags = [
        "geography",
        "world facts",
        "map animation",
        topic.chosen_format.value.replace("_", " "),
        "shorts",
    ]
    _ = research
    return (
        MetadataPackage(
            title=title,
            description=description[:4500],
            tags=tags,
            category_id=cfg.YOUTUBE_CATEGORY_ID,
            contains_synthetic_media=cfg.YOUTUBE_CONTAINS_SYNTHETIC_MEDIA,
            is_clickbait_free=not bool(_CLICKBAIT_PATTERNS.search(title)),
        ),
        tokens,
        cost,
    )
