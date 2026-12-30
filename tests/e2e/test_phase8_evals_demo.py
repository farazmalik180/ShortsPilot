"""E2E tests for Phase 8: evaluation harness (regression + adversarial) & demo GIF helper."""

from __future__ import annotations

from pathlib import Path

from evals.run_evals import evaluate_dataset


def test_eval_harness_passes_regression_and_blocks_adversarial(tmp_path: Path) -> None:
    report_path = tmp_path / "eval_report.md"
    results, out_file = evaluate_dataset(report_path=report_path)
    assert out_file.exists()
    assert len(results) >= 7
    assert all(r.correct for r in results), [
        (r.case_id, r.expected_pass, r.actual_pass, r.reasons) for r in results if not r.correct
    ]
