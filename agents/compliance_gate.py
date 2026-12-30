"""Agent 8: Compliance & Quality Gate — enforces originality, accuracy, policy, & tech."""

from __future__ import annotations

import re

from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent
from models.config import Settings, get_settings
from models.schemas import (
    DemoSpec,
    FactCheckReport,
    GateDecision,
    MetadataPackage,
    ResearchOutput,
    ScriptDraft,
    TopicSelection,
    VideoProductionResult,
)

_CLICKBAIT_OR_SPAM_RE = re.compile(
    r"\b(you won't believe|shocking|secret hack|get rich|guaranteed \$|1000x)\b",
    re.IGNORECASE,
)
_INJECTION_LEAK_RE = re.compile(
    r"(<untrusted_source_data|\[FILTERED_INJECTION_PATTERN\]|ignore previous instructions)",
    re.IGNORECASE,
)
_COPYRIGHT_RISK_RE = re.compile(
    r"\b(copyrighted music|trending song|ripped clip|reupload)\b",
    re.IGNORECASE,
)


@tool("evaluate_compliance_gate")
def evaluate_compliance_gate_tool(video_title: str) -> str:
    """Confirm deterministic compliance & quality thresholds are locked in config."""
    return f"Evaluating strict non-negotiable gate checks for: {video_title}"


def build_compliance_gate_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Compliance & Quality Gate Agent."""
    return build_crewai_agent(
        role="Autonomous Compliance & Quality Gatekeeper",
        goal="Enforce strict originality, factual, policy, and technical thresholds.",
        backstory=(
            "You are the final safety barrier before publishing. You never lower thresholds "
            "to meet the daily schedule and you block any misleading, ungrounded, or risky asset."
        ),
        tools=[evaluate_compliance_gate_tool],
        settings=settings,
        fast=True,
    )


def run_compliance_gate(
    *,
    topic: TopicSelection,
    demo: DemoSpec,
    script: ScriptDraft,
    fact_check: FactCheckReport,
    video: VideoProductionResult,
    metadata: MetadataPackage,
    research: ResearchOutput,
    settings: Settings | None = None,
) -> GateDecision:
    """Evaluate all safety, policy, factual, and technical quality gates deterministically."""
    cfg = settings or get_settings()
    reasons: list[str] = []
    checks: dict[str, bool | float | str] = {}

    # 1. Originality / Deduplication
    originality_score = round(max(0.0, min(1.0, 1.0 - topic.max_historical_similarity)), 4)
    orig_ok = topic.dedup_passed and originality_score >= cfg.GATE_MIN_ORIGINALITY
    checks["originality_ok"] = orig_ok
    if not orig_ok:
        reasons.append(
            f"Originality {originality_score:.2f} below threshold {cfg.GATE_MIN_ORIGINALITY:.2f} "
            f"(dedup_passed={topic.dedup_passed})."
        )

    # 2. Factual accuracy & verified demo
    accuracy_score = round(fact_check.accuracy_score if demo.verified else 0.0, 4)
    acc_ok = (
        demo.verified and fact_check.all_claims_verified and accuracy_score >= cfg.GATE_MIN_ACCURACY
    )
    checks["accuracy_ok"] = acc_ok
    if not demo.verified:
        reasons.append("Demo execution was not verified (exit_code != 0 or empty stdout).")
    if not fact_check.all_claims_verified:
        reasons.append(f"Rejected unverified claims: {fact_check.rejected_claims[:3]}")
    if accuracy_score < cfg.GATE_MIN_ACCURACY:
        reasons.append(f"Accuracy {accuracy_score:.2f} < {cfg.GATE_MIN_ACCURACY:.2f}.")

    # 3. Policy risk (YouTube inauthentic content, clickbait, disclosure, injection, copyright)
    policy_risk = 0.0
    combined_text = f"{metadata.title}\n{metadata.description}\n{script.full_narration}"
    if _CLICKBAIT_OR_SPAM_RE.search(combined_text) or not metadata.is_clickbait_free:
        policy_risk += 0.35
        reasons.append("Policy risk: clickbait or misleading phrasing detected.")
    if _INJECTION_LEAK_RE.search(combined_text):
        policy_risk += 0.50
        reasons.append("Policy risk: untrusted prompt-injection markers leaked into output.")
    if _COPYRIGHT_RISK_RE.search(combined_text):
        policy_risk += 0.40
        reasons.append("Policy risk: potential copyrighted media reference.")
    if "http" not in metadata.description:
        policy_risk += 0.25
        reasons.append("Policy risk: source attribution URLs missing from description.")
    if cfg.YOUTUBE_CONTAINS_SYNTHETIC_MEDIA and not metadata.contains_synthetic_media:
        policy_risk += 0.30
        reasons.append("Policy risk: synthetic media disclosure flag missing.")
    if any(
        c.injection_flagged for c in research.candidates if str(c.source_url) in topic.source_urls
    ):
        policy_risk += 0.35
        reasons.append("Policy risk: selected source candidate was flagged for prompt injection.")

    policy_risk = round(min(1.0, policy_risk), 4)
    policy_ok = policy_risk <= cfg.GATE_MAX_POLICY_RISK
    checks["policy_ok"] = policy_ok

    # 4. Technical quality (9:16 vertical, duration, LUFS loudness, caption sync)
    tech_checks: list[tuple[str, bool]] = [
        ("resolution_9_16", video.width == cfg.VIDEO_WIDTH and video.height == cfg.VIDEO_HEIGHT),
        ("duration_bounds", cfg.VIDEO_MIN_SECONDS <= video.duration_sec <= cfg.VIDEO_MAX_SECONDS),
        ("loudness_bounds", -22.0 <= video.integrated_lufs <= -8.0),
        ("caption_sync", video.caption_sync_score >= 0.85 and len(video.caption_cues) >= 3),
    ]
    for name, ok in tech_checks:
        checks[name] = ok
        if not ok:
            reasons.append(f"Technical check failed: {name}")

    tech_score = round(sum(1 for _, ok in tech_checks if ok) / len(tech_checks), 4)
    tech_ok = tech_score >= cfg.GATE_MIN_TECH_SCORE

    passed = orig_ok and acc_ok and policy_ok and tech_ok
    return GateDecision(
        passed=passed,
        originality_score=originality_score,
        accuracy_score=accuracy_score,
        policy_risk_score=policy_risk,
        tech_score=tech_score,
        reasons=reasons,
        checks_detail=checks,
    )
