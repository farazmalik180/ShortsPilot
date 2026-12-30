#!/usr/bin/env bash
set -euo pipefail

# When running inside AWS Lambda Runtime API, hand control directly to awslambdaric
if [[ -n "${AWS_LAMBDA_RUNTIME_API:-}" ]]; then
  exec python -m awslambdaric "${1:-infra.pipeline_lambda.handler}"
fi

# Otherwise (ECS Fargate / local / Oracle VM), sync SQLite state around CLI execution
if [[ -n "${S3_STATE_BUCKET:-}" ]]; then
  echo "[entrypoint] Pulling SQLite state from s3://${S3_STATE_BUCKET}/state/shortspilot.db"
  python -m infra.state_sync pull || true
fi

"$@"
EXIT_CODE=$?

if [[ -n "${S3_STATE_BUCKET:-}" ]]; then
  echo "[entrypoint] Pushing SQLite state, backup, and sanitized summary to S3"
  python -m infra.state_sync push || true
fi

exit "${EXIT_CODE}"
