#!/usr/bin/env bash
set -euo pipefail

# Optional S3 state pull when running on AWS ECS Fargate or cloud VM
if [[ -n "${S3_STATE_BUCKET:-}" ]]; then
  echo "[entrypoint] Pulling SQLite state from s3://${S3_STATE_BUCKET}/state/shortspilot.db"
  python -m infra.state_sync pull || true
fi

# Run requested pipeline command
"$@"
EXIT_CODE=$?

# Push updated SQLite state, nightly backup, and sanitized summary JSON
if [[ -n "${S3_STATE_BUCKET:-}" ]]; then
  echo "[entrypoint] Pushing SQLite state, backup, and sanitized summary to S3"
  python -m infra.state_sync push || true
fi

exit "${EXIT_CODE}"
