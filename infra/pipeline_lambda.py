"""AWS Lambda container handler for running ShortsPilot inside the Always Free tier."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from dashboard.export_summary import export_sanitized_summary
from flows.daily_pipeline import run_daily_pipeline
from infra.state_sync import sync_pull, sync_push
from models.config import RunMode, Settings

logger = logging.getLogger(__name__)


def load_ssm_secrets(ssm_prefix: str, region: str, token_path: Path) -> None:
    """Fetch optional encrypted parameters from SSM Parameter Store without logging values."""
    if not ssm_prefix:
        return
    ssm = boto3.client("ssm", region_name=region)
    mapping = {
        f"{ssm_prefix}/groq_api_key": "GROQ_API_KEY",
        f"{ssm_prefix}/telegram_bot_token": "TELEGRAM_BOT_TOKEN",
        f"{ssm_prefix}/telegram_chat_id": "TELEGRAM_CHAT_ID",
    }
    for param_name, env_key in mapping.items():
        if os.environ.get(env_key):
            continue
        try:
            resp = ssm.get_parameter(Name=param_name, WithDecryption=True)
            val = resp.get("Parameter", {}).get("Value", "")
            if val:
                os.environ[env_key] = val
        except ClientError as exc:
            logger.info("SSM param %s not present (%s)", param_name, exc.response["Error"]["Code"])

    # YouTube OAuth token JSON
    if not token_path.exists():
        try:
            resp = ssm.get_parameter(Name=f"{ssm_prefix}/youtube_token_json", WithDecryption=True)
            token_val = resp.get("Parameter", {}).get("Value", "")
            if token_val:
                token_path.parent.mkdir(parents=True, exist_ok=True)
                token_path.write_text(token_val, encoding="utf-8")
        except ClientError as exc:
            logger.info("SSM YouTube token not present (%s)", exc.response["Error"]["Code"])


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    """AWS Lambda entrypoint: pull S3 SQLite -> run CrewAI Flow -> push S3 state & summary."""
    _ = context
    work_root = Path("/tmp/shortspilot")  # noqa: S108
    db_path = work_root / "data" / "shortspilot.db"
    output_dir = work_root / "outputs"
    cache_dir = work_root / "cache"
    summary_path = work_root / "summary.json"
    token_path = work_root / "secrets" / "youtube_token.json"

    bucket = os.environ.get("S3_STATE_BUCKET", "")
    region = os.environ.get("AWS_REGION", "us-east-1")
    ssm_prefix = os.environ.get("SSM_PREFIX", "/shortspilot")

    load_ssm_secrets(ssm_prefix, region, token_path)
    if bucket:
        sync_pull(bucket=bucket, db_path=db_path, region=region)

    mode_str = str(event.get("mode") or os.environ.get("MODE", "dry_run"))
    allow_network = bool(event.get("allow_network", True))
    buffer_only = bool(event.get("buffer_only", False))

    settings = Settings(
        MODE=RunMode(mode_str),
        TIMEZONE=os.environ.get("TIMEZONE", "Asia/Karachi"),
        DATABASE_URL=f"sqlite:///{db_path}",
        OUTPUT_DIR=output_dir,
        CACHE_DIR=cache_dir,
        SANITIZED_SUMMARY_PATH=summary_path,
        YOUTUBE_TOKEN_PATH=token_path,
        S3_STATE_BUCKET=bucket,
        SNS_ALERT_TOPIC_ARN=os.environ.get("SNS_ALERT_TOPIC_ARN", ""),
        AWS_REGION=region,
    )
    settings.ensure_directories()

    state = run_daily_pipeline(
        settings=settings,
        allow_network=allow_network,
        buffer_only=buffer_only,
    )
    export_sanitized_summary(output_path=summary_path, settings=settings)

    pushed: list[str] = []
    if bucket:
        pushed = sync_push(
            bucket=bucket,
            db_path=db_path,
            summary_path=summary_path,
            region=region,
        )

    return {
        "run_id": state.run_id,
        "mode": state.mode,
        "blocked_reason": state.blocked_reason,
        "gate_passed": state.gate.passed if state.gate else False,
        "publish_action": state.publish.action if state.publish else "none",
        "s3_pushed": pushed,
    }
