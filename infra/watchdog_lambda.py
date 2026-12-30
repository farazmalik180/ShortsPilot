"""Lightweight AWS Lambda dead-man watchdog checking daily publish SLA."""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import boto3


def evaluate_watchdog(
    summary: dict[str, Any],
    *,
    tz_name: str,
    mode: str,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Check whether today's Short is scheduled by 17:00 or live by 19:10 in configured TZ."""
    tz = ZoneInfo(tz_name)
    current = (now or datetime.now(tz)).astimezone(tz)
    today = current.strftime("%Y-%m-%d")
    runs_today = [r for r in summary.get("runs", []) if r.get("run_date") == today]

    if mode == "dry_run":
        if current.hour >= 17 and not runs_today:
            return (
                False,
                f"Dead-man alert (dry_run): no run recorded for {today} by 17:00 {tz_name}.",
            )
        return True, f"Watchdog OK (dry_run, runs_today={len(runs_today)})."

    if current.hour >= 17 and not runs_today:
        return False, f"CRITICAL: No Short scheduled for {today} by 17:00 {tz_name}."

    after_1910 = current.hour > 19 or (current.hour == 19 and current.minute >= 10)
    if mode == "live" and after_1910:
        has_public = any(bool(r.get("youtube_url")) for r in runs_today)
        if not has_public:
            return False, f"CRITICAL: Today's Short ({today}) not public by 19:10 {tz_name}."

    return True, f"Watchdog OK for {today}."


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    """AWS Lambda entrypoint reading sanitized S3 summary.json and alerting via SNS."""
    _ = (event, context)
    bucket = os.environ["S3_STATE_BUCKET"]
    topic_arn = os.environ.get("SNS_ALERT_TOPIC_ARN", "")
    tz_name = os.environ.get("TIMEZONE", "Asia/Karachi")
    mode = os.environ.get("MODE", "dry_run")

    s3 = boto3.client("s3")
    try:
        obj = s3.get_object(Bucket=bucket, Key="public/summary.json")
        summary = json.loads(obj["Body"].read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        summary = {"runs": []}
        healthy, msg = False, f"Watchdog failed to read public/summary.json: {type(exc).__name__}"
    else:
        healthy, msg = evaluate_watchdog(summary, tz_name=tz_name, mode=mode)

    if not healthy and topic_arn:
        boto3.client("sns").publish(
            TopicArn=topic_arn,
            Subject="[ShortsPilot] Dead-Man Watchdog Alert",
            Message=msg,
        )

    return {"healthy": healthy, "message": msg}
