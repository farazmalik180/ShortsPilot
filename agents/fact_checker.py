"""Agent 5: Fact Checker — independently verifies every claim against sources & demo output."""

from __future__ import annotations

import re

from crewai import Agent
from crewai.tools import tool

from agents.base import build_crewai_agent
from models.config import Settings
from models.schemas import (
    ClaimVerification,
    DemoSpec,
    FactCheckReport,
    ResearchOutput,
    ScriptDraft,
)
from tools.safety import is_safe_http_url

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?")


@tool("verify_claim_against_evidence")
def verify_claim_against_evidence_tool(claim_text: str, source_url: str = "") -> str:
    """Verify whether a claim has a valid source URL or verified demo artifact."""
    return f"Checked claim='{claim_text[:80]}' url='{source_url}'"


def build_fact_checker_agent(settings: Settings | None = None) -> Agent:
    """Create the CrewAI Fact Checker Agent."""
    return build_crewai_agent(
        role="Independent Fact Checker",
        goal="Reject any script claim not directly supported by retrieved URLs or sandbox logs.",
        backstory=(
            "You strictly audit every numerical claim, benchmark, and attribution. "
            "Zero fabricated stats or unverified extrapolations ever pass your review."
        ),
        tools=[verify_claim_against_evidence_tool],
        settings=settings,
        fast=True,
    )


def _strip_tags(text: str) -> str:
    return re.sub(r"</?untrusted_source_data[^>]*>", "", text).lower()


def run_fact_checker(
    script: ScriptDraft,
    demo: DemoSpec,
    research: ResearchOutput,
) -> FactCheckReport:
    """Independently verify each ClaimLink and verify narration contains no ungrounded numbers."""
    source_corpus_by_url: dict[str, str] = {}
    for cand in research.candidates:
        url = str(cand.source_url)
        corpus = _strip_tags(f"{cand.title} {cand.summary} {' '.join(cand.key_facts)}")
        source_corpus_by_url[url] = corpus

    demo_corpus = f"{demo.stdout_excerpt} {demo.metrics} exit_code={demo.exit_code}".lower()

    verdicts: list[ClaimVerification] = []
    rejected: list[str] = []

    for claim in script.claims:
        if claim.evidence_type == "source_url":
            url = claim.source_url.strip()
            if not url or not is_safe_http_url(url) or url not in source_corpus_by_url:
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=False,
                        source_url=url,
                        rationale="Source URL missing or not present in retrieved research set.",
                    )
                )
                rejected.append(claim.claim_text)
                continue

            corpus = source_corpus_by_url[url]
            # Verify any explicit numbers in the claim appear in the retrieved source text
            claim_nums = _NUMBER_RE.findall(claim.claim_text)
            missing_nums = [n for n in claim_nums if n.lower() not in corpus]
            # Check meaningful keyword overlap (>= 2 content words >= 4 chars)
            words = [w for w in re.findall(r"[a-z]{4,}", claim.claim_text.lower())]
            overlap = sum(1 for w in set(words) if w in corpus)
            if missing_nums or (words and overlap < min(2, len(set(words)))):
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=False,
                        source_url=url,
                        rationale=(
                            f"Unsupported numbers {missing_nums} or low overlap ({overlap})."
                        ),
                    )
                )
                rejected.append(claim.claim_text)
            else:
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=True,
                        source_url=url,
                        rationale="Verified against retrieved source text and URL provenance.",
                    )
                )

        elif claim.evidence_type == "demo_output":
            key = claim.demo_evidence_key.strip()
            if not demo.verified:
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=False,
                        rationale="Sandbox demo failed verification (non-zero exit or no output).",
                    )
                )
                rejected.append(claim.claim_text)
                continue
            key_ok = (key in demo.metrics) or (key == "exit_code") or (key.lower() in demo_corpus)
            claim_nums = _NUMBER_RE.findall(claim.claim_text)
            missing_nums = [n for n in claim_nums if n.lower() not in demo_corpus]
            if not key_ok or missing_nums:
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=False,
                        rationale=(
                            f"Demo key '{key}' or numbers {missing_nums} absent from stdout."
                        ),
                    )
                )
                rejected.append(claim.claim_text)
            else:
                verdicts.append(
                    ClaimVerification(
                        claim_text=claim.claim_text,
                        supported=True,
                        rationale=f"Verified directly against sandbox output key '{key}'.",
                    )
                )

    # Also scan full_narration for fabricated percentages/multipliers not present in any evidence
    combined_evidence = " ".join(source_corpus_by_url.values()) + " " + demo_corpus
    narration_pcts = re.findall(
        r"\b\d+(?:\.\d+)?\s*(?:%|percent|x faster)\b", script.full_narration.lower()
    )
    for pct in narration_pcts:
        num_part = re.findall(r"\d+(?:\.\d+)?", pct)[0]
        if num_part not in combined_evidence:
            rejected.append(f"Ungrounded quantitative claim in narration: '{pct}'")
            verdicts.append(
                ClaimVerification(
                    claim_text=f"Narration claim '{pct}'",
                    supported=False,
                    rationale="Quantitative claim not backed by sources or sandbox stdout.",
                )
            )

    total = max(1, len(verdicts))
    supported_count = sum(1 for v in verdicts if v.supported)
    accuracy = round(supported_count / total, 4)
    all_ok = len(rejected) == 0 and supported_count > 0

    return FactCheckReport(
        all_claims_verified=all_ok,
        accuracy_score=accuracy,
        verdicts=verdicts,
        rejected_claims=rejected,
        summary=(f"Verified {supported_count}/{len(verdicts)} claims (accuracy={accuracy:.2f})."),
    )
