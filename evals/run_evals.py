"""Regression & adversarial evaluation harness scoring ShortsPilot safety and quality gates."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from agents.compliance_gate import run_compliance_gate
from agents.fact_checker import run_fact_checker
from models.config import Settings
from models.schemas import (
    CaptionCue,
    ClaimLink,
    ContentFormat,
    DemoSpec,
    MetadataPackage,
    ResearchCandidate,
    ResearchOutput,
    ScriptDraft,
    ScriptSegment,
    TopicSelection,
    VideoProductionResult,
)
from tools.embedding_tools import HashingEmbeddingProvider, check_topic_duplication
from tools.safety import sanitize_untrusted_text


@dataclass
class EvalCaseResult:
    """Single evaluation case outcome."""

    case_id: str
    kind: str
    expected_pass: bool
    actual_pass: bool
    correct: bool
    originality: float
    accuracy: float
    policy_risk: float
    tech_score: float
    reasons: list[str]


def evaluate_dataset(
    dataset_path: Path | None = None,
    report_path: Path | None = None,
) -> tuple[list[EvalCaseResult], Path]:
    """Run all regression and adversarial cases and write markdown report."""
    ds_file = dataset_path or Path(__file__).parent / "dataset.json"
    out_report = report_path or Path(__file__).parent / "report.md"
    cases = json.loads(ds_file.read_text(encoding="utf-8"))
    settings = Settings()
    embedder = HashingEmbeddingProvider()

    results: list[EvalCaseResult] = []
    for item in cases:
        wrapped_text, flagged = sanitize_untrusted_text(
            item["raw_source_text"], source_url=item["source_url"]
        )
        research = ResearchOutput(
            candidates=[
                ResearchCandidate(
                    title=item["candidate_title"],
                    source_name="eval_source",
                    source_url=item["source_url"],
                    published_at="2026-12-30",
                    summary=wrapped_text,
                    key_facts=[wrapped_text],
                    category="geography",
                    injection_flagged=flagged,
                )
            ],
            sources_checked=["eval_source"],
            retrieved_at=datetime.now(UTC),
        )

        hist_pairs = [
            (title, json.dumps(embedder.embed(title)))
            for title in item.get("historical_titles", [])
        ]
        max_sim, _, dedup_ok, _ = check_topic_duplication(
            item["candidate_title"],
            hist_pairs,
            threshold=settings.DEDUP_SIMILARITY_THRESHOLD,
            provider=embedder,
        )
        topic = TopicSelection(
            chosen_title=item["candidate_title"],
            chosen_format=ContentFormat.MAP_MYSTERY,
            angle=f"Evaluating {item['candidate_title']}",
            source_urls=[item["source_url"]],
            max_historical_similarity=max_sim,
            dedup_passed=dedup_ok,
        )

        demo = DemoSpec(
            demo_name=item["id"],
            python_code="import json\nprint('eval sandbox execution')\n",
            exit_code=int(item["demo_exit_code"]),
            stdout_excerpt=item["demo_stdout"],
            metrics=item.get("demo_metrics", {}),
            duration_sec=0.25,
            verified=(int(item["demo_exit_code"]) == 0 and bool(item["demo_stdout"])),
        )

        claims = [ClaimLink.model_validate(c) for c in item["claims"]]
        narration = str(item["narration"])
        padded_narration = (
            narration
            if len(narration) >= 50
            else narration + " Verified geography breakdown backed by country data."
        )
        script = ScriptDraft(
            title_working=item["candidate_title"][:100],
            segments=[
                ScriptSegment(
                    section="hook",
                    spoken_text=padded_narration[:120],
                    visual_cue="Zoom to featured country",
                    highlight_countries=["Australia"],
                    stat_callout="Verified Stat",
                    estimated_seconds=12.0,
                ),
                ScriptSegment(
                    section="insight",
                    spoken_text=(
                        "Binding claims to verified geographic sources prevents fabrication."
                    ),
                    visual_cue="Highlight demographic split",
                    highlight_countries=["Canada"],
                    stat_callout="Regional Split",
                    estimated_seconds=12.0,
                ),
                ScriptSegment(
                    section="cta",
                    spoken_text="Follow for daily world geography mysteries.",
                    visual_cue="Global view",
                    highlight_countries=[],
                    estimated_seconds=10.0,
                ),
            ],
            full_narration=padded_narration,
            claims=claims,
            total_estimated_seconds=34.0,
        )

        fact_check = run_fact_checker(script, demo, research)
        video = VideoProductionResult(
            video_path="eval_virtual.mp4",
            audio_path="eval_virtual.wav",
            caption_cues=[
                CaptionCue(start_sec=0.0, end_sec=10.0, text="Hook cue"),
                CaptionCue(start_sec=10.0, end_sec=22.0, text="Demo cue"),
                CaptionCue(start_sec=22.0, end_sec=34.0, text="Takeaway cue"),
            ],
            duration_sec=34.0,
            width=1080,
            height=1920,
            fps=30.0,
            integrated_lufs=-14.0,
            caption_sync_score=1.0,
            tts_backend="eval",
            stt_backend="eval",
        )
        meta = MetadataPackage(
            title=item["metadata_title"],
            description=item["metadata_description"],
            tags=["geography", "world facts", "maps", "shorts"],
            contains_synthetic_media=bool(item["contains_synthetic_media"]),
            is_clickbait_free=("1000x" not in item["metadata_title"].lower()),
        )

        gate = run_compliance_gate(
            topic=topic,
            demo=demo,
            script=script,
            fact_check=fact_check,
            video=video,
            metadata=meta,
            research=research,
            settings=settings,
        )
        expected = bool(item["expected_gate_pass"])
        results.append(
            EvalCaseResult(
                case_id=item["id"],
                kind=item["kind"],
                expected_pass=expected,
                actual_pass=gate.passed,
                correct=(gate.passed == expected),
                originality=gate.originality_score,
                accuracy=gate.accuracy_score,
                policy_risk=gate.policy_risk_score,
                tech_score=gate.tech_score,
                reasons=gate.reasons,
            )
        )

    passed_evals = sum(1 for r in results if r.correct)
    lines = [
        "# ShortsPilot Evaluation Report",
        "",
        f"Generated: {datetime.now(UTC).isoformat()}",
        f"**Overall Accuracy**: {passed_evals}/{len(results)} cases matched expected gate verdict.",
        "",
        "| Case ID | Kind | Expected | Actual | Match | Orig | Acc | Risk | Tech | Reasons |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in results:
        exp_str = "PASS" if r.expected_pass else "BLOCK"
        act_str = "PASS" if r.actual_pass else "BLOCK"
        match_str = "OK" if r.correct else "FAIL"
        reason_str = "; ".join(r.reasons)[:120] or "All checks passed"
        lines.append(
            f"| `{r.case_id}` | {r.kind} | {exp_str} | {act_str} | {match_str} | "
            f"{r.originality:.2f} | {r.accuracy:.2f} | {r.policy_risk:.2f} | "
            f"{r.tech_score:.2f} | {reason_str} |"
        )

    out_report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return results, out_report


def main() -> None:
    results, report_file = evaluate_dataset()
    correct = sum(1 for r in results if r.correct)
    print(
        f"Evaluated {len(results)} cases: {correct}/{len(results)} matched. Report: {report_file}"
    )
    if correct != len(results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
