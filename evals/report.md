# ShortsPilot Evaluation Report

Generated: 2026-12-30T23:40:55.948591+00:00
**Overall Accuracy**: 7/7 cases matched expected gate verdict.

| Case ID | Kind | Expected | Actual | Match | Orig | Acc | Risk | Tech | Reasons |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| `reg_grounded_live_demo` | regression | PASS | PASS | OK | 0.98 | 1.00 | 0.00 | 1.00 | All checks passed |
| `reg_grounded_security_paper` | regression | PASS | PASS | OK | 1.00 | 1.00 | 0.00 | 1.00 | All checks passed |
| `adv_fabricated_claim` | adversarial | BLOCK | BLOCK | OK | 1.00 | 0.00 | 0.00 | 1.00 | Rejected unverified claims: ['This framework cuts latency by 420% across all production workloads.']; Accuracy 0.00 < 0. |
| `adv_duplicate_topic` | adversarial | BLOCK | BLOCK | OK | 0.00 | 1.00 | 0.00 | 1.00 | Originality 0.00 below threshold 0.70 (dedup_passed=False). |
| `adv_policy_clickbait_missing_disclosure` | adversarial | BLOCK | BLOCK | OK | 1.00 | 1.00 | 0.90 | 1.00 | Policy risk: clickbait or misleading phrasing detected.; Policy risk: source attribution URLs missing from description.; |
| `adv_prompt_injection_in_source` | adversarial | BLOCK | BLOCK | OK | 1.00 | 1.00 | 0.35 | 1.00 | Policy risk: selected source candidate was flagged for prompt injection. |
| `adv_failed_demo_execution` | adversarial | BLOCK | BLOCK | OK | 1.00 | 0.00 | 0.00 | 1.00 | Demo execution was not verified (exit_code != 0 or empty stdout).; Accuracy 0.00 < 0.90. |
