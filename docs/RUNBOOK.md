# ShortsPilot Operational Runbook

## 1. Kill Switch & Circuit Breakers

ShortsPilot automatically pauses publishing if any circuit breaker trips (`repeated_gate_failures`, `auth_api_errors`, `copyright_policy_notices`, `abnormal_view_drops`, `quota_exhaustion`, `abnormal_token_spend`, or `global_kill_switch`).

### Check Status (Private API on localhost:8080)
```bash
curl -H "Authorization: Bearer $API_BEARER_TOKEN" http://127.0.0.1:8080/status
```

### Engage Global Kill Switch Immediately
```bash
curl -X POST http://127.0.0.1:8080/kill-switch/engage \
  -H "Authorization: Bearer $API_BEARER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"reason": "Manual pause during investigation", "actor": "owner"}'
```

### Release Kill Switch / Reset a Breaker
Only after diagnosing root cause in `/audit` and CloudWatch logs:
```bash
curl -X POST http://127.0.0.1:8080/breakers/repeated_gate_failures/reset \
  -H "Authorization: Bearer $API_BEARER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"reason": "Fixed prompt/source filter", "actor": "owner"}'
```

---

## 2. Alert Response Playbook

| Alert | Probable Cause | Action |
| --- | --- | --- |
| **Dead-man 17:00 alert** | Daily 14:00 run failed, halted by breaker, or buffer empty | Check `/status` and CloudWatch `/ecs/shortspilot-pipeline`. Fix cause, or verify buffer depth >= 2. |
| **Dead-man 19:10 alert (live)** | YouTube failed to transition scheduled video to `public` | Check YouTube Studio -> Content for copyright/processing hold. |
| **`auth_api_errors` tripped** | OAuth refresh token expired (7-day Testing mode) or revoked | Confirm Google Cloud OAuth status is `In production`, re-run `uv run python -m infra.youtube_auth --push-ssm`, then reset `auth_api_errors`. |
| **`copyright_policy_notices` tripped** | YouTube rejected upload or flagged claim | Inspect `upload_records` & YouTube Studio. Remove offending audio/visual asset before resetting breaker. |
| **`abnormal_token_spend` tripped** | Daily token or USD cap exceeded | Inspect `runs` and `audit_logs`. Check cache hit rate and `LLM_MAX_TOKENS_PER_RUN`. |

---

## 3. S3 State Backup & Disaster Recovery

SQLite state and learning memory are synced at the start and end of every container run, with nightly snapshots stored under `s3://<bucket>/backups/YYYY-MM-DD/shortspilot.db`.

### Restore Latest Backup
```bash
uv run python -m infra.state_sync restore --date latest
```

### Restore a Specific Date
```bash
uv run python -m infra.state_sync restore --date 2026-12-29
```
`restore` runs SQLite `PRAGMA integrity_check` before atomically replacing the database file.

---

## 4. Full AWS Teardown

To remove all ShortsPilot AWS resources (CloudFormation stack, versioned S3 objects & bucket, ECR images & repository, SSM parameters, CloudWatch logs, and optionally the Budget):
```bash
uv run python -m infra.teardown --delete-budget
```
