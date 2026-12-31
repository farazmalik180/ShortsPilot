"""Official YouTube Data API v3 client (OAuth, resumable upload, reconciliation, quota tracking)."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

import structlog
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.config import RunMode, Settings, get_settings
from models.db import UploadRecord
from models.schemas import MetadataPackage, PublishReceipt
from tools.safety import CircuitBreakerManager

logger = structlog.get_logger(__name__)

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


class YouTubeAuthExpiredError(RuntimeError):
    """Raised when OAuth refresh token is missing, expired, or revoked."""


class YouTubeQuotaError(RuntimeError):
    """Raised when daily YouTube upload quota or API quota is exhausted."""


def compute_next_publish_at(
    publish_time_hhmm: str,
    tz_name: str,
    now: datetime | None = None,
) -> str:
    """Compute next scheduled publish timestamp in ISO 8601 UTC format."""
    tz = ZoneInfo(tz_name)
    current = (now or datetime.now(tz)).astimezone(tz)
    hour_str, min_str = publish_time_hhmm.split(":")
    candidate = current.replace(hour=int(hour_str), minute=int(min_str), second=0, microsecond=0)
    if candidate <= current:
        candidate = candidate + timedelta(days=1)
    return candidate.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class YouTubeClient:
    """Idempotent YouTube Data API v3 uploader and status reconciler."""

    def __init__(
        self,
        settings: Settings | None = None,
        service: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._service = service

    def _load_credentials(self) -> Credentials:
        token_path = Path(self.settings.YOUTUBE_TOKEN_PATH)
        if not token_path.exists():
            raise YouTubeAuthExpiredError(
                f"YouTube OAuth token file not found at {token_path}. Run infra/youtube_auth.py."
            )
        data = json.loads(token_path.read_text(encoding="utf-8"))
        creds = cast(
            Credentials, Credentials.from_authorized_user_info(data, scopes=YOUTUBE_SCOPES)
        )
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                token_path.write_text(creds.to_json(), encoding="utf-8")
            except RefreshError as exc:
                raise YouTubeAuthExpiredError(
                    "YouTube OAuth refresh token expired or revoked (check In Production status)."
                ) from exc
        if not creds.valid:
            raise YouTubeAuthExpiredError("YouTube OAuth credentials are invalid.")
        return creds

    def _get_service(self) -> Any:
        if self._service is not None:
            return self._service
        creds = self._load_credentials()
        self._service = build("youtube", "v3", credentials=creds, cache_discovery=False)
        return self._service

    def reconcile_uploads(self, session: Session) -> list[dict[str, Any]]:
        """Reconcile recorded YouTube uploads against videos.list and trip breakers on issues."""
        records = session.scalars(
            select(UploadRecord).where(UploadRecord.mode != RunMode.DRY_RUN.value)
        ).all()
        real_ids = [
            r.youtube_video_id
            for r in records
            if r.youtube_video_id and not r.youtube_video_id.startswith("dryrun_")
        ]
        if not real_ids:
            return []

        svc = self._get_service()
        results: list[dict[str, Any]] = []
        try:
            resp = svc.videos().list(part="status,statistics", id=",".join(real_ids[:50])).execute()
        except HttpError as exc:
            if exc.resp.status in (401, 403):
                CircuitBreakerManager(session).trip(
                    "auth_api_errors", f"YouTube reconcile HTTP {exc.resp.status}"
                )
            raise

        by_id = {item["id"]: item for item in resp.get("items", [])}
        cb = CircuitBreakerManager(session)
        for rec in records:
            item = by_id.get(rec.youtube_video_id)
            if not item:
                continue
            status_obj = item.get("status", {})
            stats_obj = item.get("statistics", {})
            upload_status = str(status_obj.get("uploadStatus", ""))
            privacy = str(status_obj.get("privacyStatus", rec.privacy_status))
            rejection = str(status_obj.get("rejectionReason", ""))

            rec.reconciled_status = (
                upload_status if upload_status in {"rejected", "failed"} else privacy
            )
            rec.views = int(stats_obj.get("viewCount", rec.views) or 0)
            rec.likes = int(stats_obj.get("likeCount", rec.likes) or 0)

            if upload_status in {"rejected", "failed"} or rejection in {
                "copyright",
                "claim",
                "termsOfUse",
            }:
                cb.trip(
                    "copyright_policy_notices",
                    f"YouTube flagged {rec.youtube_video_id}: {upload_status} {rejection}",
                )

            results.append(
                {
                    "youtube_video_id": rec.youtube_video_id,
                    "privacy_status": privacy,
                    "upload_status": upload_status,
                    "views": rec.views,
                }
            )
        session.flush()
        return results

    def publish_short(
        self,
        *,
        session: Session,
        video_db_id: int,
        video_path: Path,
        metadata: MetadataPackage,
        now: datetime | None = None,
    ) -> PublishReceipt:
        """Idempotently publish or dry-run schedule a Short per configured MODE."""
        existing = session.scalars(
            select(UploadRecord).where(UploadRecord.video_id == video_db_id)
        ).first()
        if existing is not None:
            return PublishReceipt(
                action="dry_run" if existing.mode == RunMode.DRY_RUN.value else "scheduled_live",
                youtube_video_id=existing.youtube_video_id,
                privacy_status=existing.privacy_status,  # type: ignore[arg-type]
                publish_at=existing.publish_at,
                contains_synthetic_media=existing.contains_synthetic_media,
                reconciled=True,
                quota_units_used=0,
                notes="Idempotent reuse of existing upload record.",
            )

        publish_at = compute_next_publish_at(
            self.settings.PUBLISH_TIME, self.settings.TIMEZONE, now=now
        )

        if self.settings.MODE == RunMode.DRY_RUN:
            fake_id = f"dryrun_{video_db_id}_{int(time.time())}"
            session.add(
                UploadRecord(
                    video_id=video_db_id,
                    youtube_video_id=fake_id,
                    mode=RunMode.DRY_RUN.value,
                    privacy_status="private",
                    publish_at=publish_at,
                    contains_synthetic_media=metadata.contains_synthetic_media,
                    reconciled_status="dry_run",
                )
            )
            session.flush()
            return PublishReceipt(
                action="dry_run",
                youtube_video_id=fake_id,
                privacy_status="private",
                publish_at=publish_at,
                contains_synthetic_media=metadata.contains_synthetic_media,
                reconciled=True,
                quota_units_used=0,
                notes="Dry-run mode: skipped YouTube upload.",
            )

        immediate_public = (
            self.settings.MODE == RunMode.LIVE and self.settings.YOUTUBE_IMMEDIATE_PUBLIC
        )
        privacy: Literal["private", "public"] = "public" if immediate_public else "private"
        effective_publish_at = (
            publish_at if (self.settings.MODE == RunMode.LIVE and not immediate_public) else ""
        )
        status_body: dict[str, Any] = {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": bool(metadata.contains_synthetic_media),
        }
        if effective_publish_at:
            status_body["publishAt"] = effective_publish_at

        body = {
            "snippet": {
                "title": metadata.title[:100],
                "description": metadata.description[:5000],
                "tags": metadata.tags[:15],
                "categoryId": metadata.category_id,
            },
            "status": status_body,
        }

        svc = self._get_service()
        media = MediaFileUpload(
            str(video_path),
            mimetype="video/mp4",
            chunksize=4 * 1024 * 1024,
            resumable=True,
        )
        request = svc.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
            notifySubscribers=(self.settings.MODE == RunMode.LIVE),
        )

        response: dict[str, Any] | None = None
        last_err: Exception | None = None
        for attempt in range(4):
            try:
                while response is None:
                    _, response = request.next_chunk()
                break
            except HttpError as exc:
                last_err = exc
                status_code = exc.resp.status
                err_text = str(exc)
                if status_code in (401,):
                    CircuitBreakerManager(session).trip(
                        "auth_api_errors", f"YouTube 401: {err_text[:200]}"
                    )
                    raise YouTubeAuthExpiredError("YouTube API returned 401 Unauthorized.") from exc
                if status_code == 403 and "quotaExceeded" in err_text:
                    CircuitBreakerManager(session).trip(
                        "quota_exhaustion", "YouTube upload quotaExceeded"
                    )
                    raise YouTubeQuotaError("YouTube upload quota exceeded.") from exc
                if status_code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(min(20.0, 2**attempt))
                    continue
                raise
            except YouTubeAuthExpiredError:
                CircuitBreakerManager(session).trip(
                    "auth_api_errors", "OAuth token expired or revoked"
                )
                raise

        if response is None:
            raise RuntimeError(f"YouTube upload returned empty response: {last_err}")

        yt_id = str(response["id"])
        action = "scheduled_live" if self.settings.MODE == RunMode.LIVE else "uploaded_private"
        session.add(
            UploadRecord(
                video_id=video_db_id,
                youtube_video_id=yt_id,
                mode=self.settings.MODE.value,
                privacy_status=privacy,
                publish_at=effective_publish_at,
                contains_synthetic_media=metadata.contains_synthetic_media,
                reconciled_status=privacy,
            )
        )
        session.flush()
        logger.info(
            "youtube_upload_complete", youtube_video_id=yt_id, action=action, privacy=privacy
        )

        return PublishReceipt(
            action=action,  # type: ignore[arg-type]
            youtube_video_id=yt_id,
            privacy_status=privacy,
            publish_at=effective_publish_at,
            contains_synthetic_media=metadata.contains_synthetic_media,
            reconciled=False,
            # Current YouTube Data API v3 dedicated bucket: 1 unit per videos.insert
            quota_units_used=1,
            notes=f"Uploaded via videos.insert ({action}, privacy={privacy}).",
        )
