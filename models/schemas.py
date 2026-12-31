"""Pydantic v2 schemas for all ShortsPilot agent I/O, flow state, and safety gates."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class ContentFormat(StrEnum):
    """Rotating Geography & World-Facts YouTube Shorts formats."""

    MAP_MYSTERY = "map_mystery"
    POPULATION_PARADOX = "population_paradox"
    BORDER_ANOMALY = "border_anomaly"
    COUNTRY_COMPARISON = "country_comparison"
    GEOGRAPHY_EXPLAINER = "geography_explainer"


class ResearchCandidate(BaseModel):
    """Single retrieved geography / world-facts candidate with verified source provenance."""

    title: str = Field(min_length=5, max_length=200)
    source_name: str = Field(min_length=2, max_length=80)
    source_url: HttpUrl
    published_at: str
    summary: str = Field(min_length=20, max_length=1200)
    key_facts: list[str] = Field(min_length=1, max_length=8)
    countries: list[str] = Field(default_factory=list)
    metrics: dict[str, float | int | str] = Field(default_factory=dict)
    category: Literal["geography", "demographics", "borders", "climate", "world_fact"]
    injection_flagged: bool = False


class ResearchOutput(BaseModel):
    """Output schema for Research Agent."""

    candidates: list[ResearchCandidate] = Field(min_length=1, max_length=10)
    sources_checked: list[str] = Field(default_factory=list)
    retrieved_at: datetime


class TopicSelection(BaseModel):
    """Output schema for Topic Strategist."""

    chosen_title: str = Field(min_length=5, max_length=160)
    chosen_format: ContentFormat
    angle: str = Field(min_length=10, max_length=500)
    target_audience: str = "AI engineers & builders"
    source_urls: list[str] = Field(min_length=1)
    max_historical_similarity: float = Field(ge=0.0, le=1.0)
    dedup_passed: bool
    analyst_rationale: str = ""


class DemoSpec(BaseModel):
    """Output schema for Demo Engineer."""

    demo_name: str = Field(min_length=3, max_length=100)
    python_code: str = Field(min_length=20)
    allowlisted_hosts: list[str] = Field(default_factory=list)
    exit_code: int
    stdout_excerpt: str
    stderr_excerpt: str = ""
    metrics: dict[str, float | int | str] = Field(default_factory=dict)
    recording_path: str = ""
    duration_sec: float = Field(ge=0.0)
    verified: bool


class ClaimLink(BaseModel):
    """Single factual claim bound to a retrieved source URL or verified demo output."""

    claim_text: str = Field(min_length=8, max_length=400)
    evidence_type: Literal["source_url", "demo_output"]
    source_url: str = ""
    demo_evidence_key: str = ""


class ScriptSegment(BaseModel):
    """Timed visual + narration beat of the Short script."""

    section: Literal["hook", "insight", "demo", "takeaway", "cta"]
    spoken_text: str = Field(min_length=5, max_length=500)
    visual_cue: str = Field(min_length=3, max_length=200)
    highlight_countries: list[str] = Field(default_factory=list)
    stat_callout: str = ""
    estimated_seconds: float = Field(gt=0.0, le=30.0)


class ScriptDraft(BaseModel):
    """Output schema for Script Writer."""

    title_working: str = Field(min_length=5, max_length=100)
    segments: list[ScriptSegment] = Field(min_length=3, max_length=8)
    full_narration: str = Field(min_length=50, max_length=1800)
    claims: list[ClaimLink] = Field(min_length=1)
    total_estimated_seconds: float = Field(ge=20.0, le=65.0)
    chart_spec: dict[str, list[str] | list[float] | str] = Field(default_factory=dict)


class ClaimVerification(BaseModel):
    """Verification verdict for an individual claim."""

    claim_text: str
    supported: bool
    source_url: str = ""
    rationale: str = Field(min_length=5, max_length=400)


class FactCheckReport(BaseModel):
    """Output schema for Fact Checker."""

    all_claims_verified: bool
    accuracy_score: float = Field(ge=0.0, le=1.0)
    verdicts: list[ClaimVerification]
    rejected_claims: list[str] = Field(default_factory=list)
    summary: str


class CaptionCue(BaseModel):
    """Word/phrase caption timing cue."""

    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(gt=0.0)
    text: str = Field(min_length=1, max_length=120)


class VideoProductionResult(BaseModel):
    """Output schema for Video Producer."""

    video_path: str
    audio_path: str
    chart_path: str = ""
    caption_cues: list[CaptionCue] = Field(default_factory=list)
    duration_sec: float = Field(gt=0.0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: float = Field(gt=0.0)
    integrated_lufs: float
    caption_sync_score: float = Field(ge=0.0, le=1.0)
    tts_backend: str
    stt_backend: str


class MetadataPackage(BaseModel):
    """Output schema for Metadata Specialist."""

    title: str = Field(min_length=5, max_length=100)
    description: str = Field(min_length=20, max_length=4500)
    tags: list[str] = Field(min_length=3, max_length=15)
    category_id: str = "28"
    contains_synthetic_media: bool = True
    is_clickbait_free: bool = True


class GateDecision(BaseModel):
    """Output schema for Compliance & Quality Gate."""

    passed: bool
    originality_score: float = Field(ge=0.0, le=1.0)
    accuracy_score: float = Field(ge=0.0, le=1.0)
    policy_risk_score: float = Field(ge=0.0, le=1.0)
    tech_score: float = Field(ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)
    checks_detail: dict[str, bool | float | str] = Field(default_factory=dict)


class PublishReceipt(BaseModel):
    """Output schema for Publisher."""

    action: Literal["dry_run", "uploaded_private", "scheduled_live", "skipped", "buffered"]
    youtube_video_id: str = ""
    privacy_status: Literal["private", "unlisted", "public"] = "private"
    publish_at: str = ""
    contains_synthetic_media: bool = True
    reconciled: bool = False
    quota_units_used: int = 0
    notes: str = ""


class AnalystReport(BaseModel):
    """Output schema for Analyst."""

    videos_analyzed: int = 0
    avg_views: float = 0.0
    best_formats: list[ContentFormat] = Field(default_factory=list)
    hook_insights: str = ""
    avoid_topics: list[str] = Field(default_factory=list)
    abnormal_view_drop_detected: bool = False
    updated_at: datetime


class PipelineFlowState(BaseModel):
    """Top-level CrewAI Flow state carried through the daily run."""

    run_id: str = ""
    run_date: str = ""
    mode: str = "dry_run"
    blocked_reason: str = ""
    regen_attempt: int = 0
    research: ResearchOutput | None = None
    topic: TopicSelection | None = None
    demo: DemoSpec | None = None
    script: ScriptDraft | None = None
    fact_check: FactCheckReport | None = None
    video: VideoProductionResult | None = None
    metadata: MetadataPackage | None = None
    gate: GateDecision | None = None
    publish: PublishReceipt | None = None
    analyst: AnalystReport | None = None
    tokens_used: int = 0
    estimated_cost_usd: float = 0.0
    used_buffer_fallback: bool = False
