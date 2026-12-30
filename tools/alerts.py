"""Alerting (Email SMTP/SNS & Telegram) and dead-man switch verification."""

from __future__ import annotations

import smtplib
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage

import boto3
import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.config import RunMode, Settings, get_settings
from models.db import UploadRecord

logger = structlog.get_logger(__name__)


@dataclass
class AlertDeliveryResult:
    """Result of dispatching an alert across configured channels."""

    channels_attempted: list[str]
    channels_succeeded: list[str]
    errors: list[str]


class AlertService:
    """Sends immediate alerts and daily summaries via SNS, SMTP email, or Telegram."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def send_alert(self, subject: str, body: str, severity: str = "INFO") -> AlertDeliveryResult:
        """Send an alert to all configured notification channels without leaking secrets."""
        attempted: list[str] = []
        succeeded: list[str] = []
        errors: list[str] = []
        formatted_subject = f"[ShortsPilot][{severity}] {subject}"

        if self.settings.SNS_ALERT_TOPIC_ARN:
            attempted.append("sns")
            try:
                sns = boto3.client("sns", region_name=self.settings.AWS_REGION)
                sns.publish(
                    TopicArn=self.settings.SNS_ALERT_TOPIC_ARN,
                    Subject=formatted_subject[:100],
                    Message=body,
                )
                succeeded.append("sns")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"sns: {type(exc).__name__}")

        if self.settings.SMTP_HOST and self.settings.ALERT_EMAIL_TO:
            attempted.append("smtp")
            try:
                msg = EmailMessage()
                msg["Subject"] = formatted_subject
                msg["From"] = self.settings.ALERT_EMAIL_FROM or self.settings.SMTP_USERNAME
                msg["To"] = self.settings.ALERT_EMAIL_TO
                msg.set_content(body)
                with smtplib.SMTP(
                    self.settings.SMTP_HOST, self.settings.SMTP_PORT, timeout=15
                ) as srv:
                    srv.starttls()
                    if self.settings.SMTP_USERNAME and self.settings.SMTP_PASSWORD:
                        srv.login(
                            self.settings.SMTP_USERNAME,
                            self.settings.SMTP_PASSWORD.get_secret_value(),
                        )
                    srv.send_message(msg)
                succeeded.append("smtp")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"smtp: {type(exc).__name__}")

        if self.settings.TELEGRAM_BOT_TOKEN and self.settings.TELEGRAM_CHAT_ID:
            attempted.append("telegram")
            try:
                token = self.settings.TELEGRAM_BOT_TOKEN.get_secret_value()
                url = f"https://api.telegram.org/bot{token}/sendMessage"
                resp = httpx.post(
                    url,
                    json={
                        "chat_id": self.settings.TELEGRAM_CHAT_ID,
                        "text": f"{formatted_subject}\n\n{body}",
                    },
                    timeout=10.0,
                )
                resp.raise_for_status()
                succeeded.append("telegram")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"telegram: {type(exc).__name__}")

        if not attempted:
            logger.info("alert_logged_locally", subject=formatted_subject, body=body)
            attempted.append("local_log")
            succeeded.append("local_log")

        return AlertDeliveryResult(
            channels_attempted=attempted,
            channels_succeeded=succeeded,
            errors=errors,
        )


def check_dead_man_status(
    session: Session,
    settings: Settings,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Verify schedule/publish SLA: scheduled by 17:00, public by 19:10 in configured TZ.

    Returns (healthy, detail_message).
    """
    current = (now or datetime.now(settings.zone_info)).astimezone(settings.zone_info)
    today_str = current.strftime("%Y-%m-%d")

    uploads_today = session.scalars(
        select(UploadRecord).where(UploadRecord.publish_at.like(f"{today_str}%"))
    ).all()

    if settings.MODE == RunMode.DRY_RUN:
        if current.hour >= 17 and not uploads_today:
            return (
                False,
                f"Dead-man warning (dry_run): no run for {today_str} by 17:00 {settings.TIMEZONE}.",
            )
        return True, f"Dead-man OK (mode={settings.MODE.value}, records={len(uploads_today)})."

    if current.hour >= 17 and not uploads_today:
        return False, f"ALERT: No video scheduled for {today_str} by 17:00 {settings.TIMEZONE}."

    after_publish_grace = current.hour > 19 or (current.hour == 19 and current.minute >= 10)
    if after_publish_grace and settings.MODE == RunMode.LIVE:
        public_ok = any(u.reconciled_status == "public" for u in uploads_today)
        if not public_ok:
            return (
                False,
                f"ALERT: Scheduled Short for {today_str} not public by 19:10 {settings.TIMEZONE}.",
            )

    return True, f"Dead-man check OK for {today_str} ({len(uploads_today)} record(s))."
