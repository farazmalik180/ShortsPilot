"""S3 state sync, nightly SQLite/learning-memory backup, and tested restore CLI."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from models.config import Settings, get_settings


def _sqlite_safe_copy(src_db: Path, dst_db: Path) -> None:
    """Create a transactionally consistent SQLite snapshot using sqlite3.backup."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(src_db)) as src, closing(sqlite3.connect(dst_db)) as dst:
        src.backup(dst)


def sync_pull(
    *,
    bucket: str,
    db_path: Path,
    region: str = "us-east-1",
    s3_client: Any | None = None,
) -> bool:
    """Download latest SQLite state from S3 before starting a container run."""
    if not bucket:
        return False
    s3 = s3_client or boto3.client("s3", region_name=region)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        s3.download_file(bucket, "state/shortspilot.db", str(db_path))
        return True
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchKey"}:
            return False
        raise


def sync_push(
    *,
    bucket: str,
    db_path: Path,
    summary_path: Path,
    region: str = "us-east-1",
    backup_date: str | None = None,
    s3_client: Any | None = None,
) -> list[str]:
    """Snapshot SQLite DB, upload current state + nightly backup + sanitized summary to S3."""
    if not bucket:
        return []
    s3 = s3_client or boto3.client("s3", region_name=region)
    uploaded: list[str] = []
    date_tag = backup_date or datetime.now(UTC).strftime("%Y-%m-%d")

    if db_path.exists():
        snap_path = db_path.with_suffix(".snapshot.db")
        _sqlite_safe_copy(db_path, snap_path)
        for key in ("state/shortspilot.db", f"backups/{date_tag}/shortspilot.db"):
            s3.upload_file(str(snap_path), bucket, key)
            uploaded.append(key)
        snap_path.unlink(missing_ok=True)

    if summary_path.exists():
        s3.upload_file(
            str(summary_path),
            bucket,
            "public/summary.json",
            ExtraArgs={"ContentType": "application/json"},
        )
        uploaded.append("public/summary.json")

    return uploaded


def restore_from_backup(
    *,
    bucket: str,
    target_db_path: Path,
    backup_date: str = "latest",
    region: str = "us-east-1",
    s3_client: Any | None = None,
) -> str:
    """Restore SQLite DB from S3 nightly backup ('latest' or YYYY-MM-DD)."""
    s3 = s3_client or boto3.client("s3", region_name=region)
    target_db_path.parent.mkdir(parents=True, exist_ok=True)

    if backup_date == "latest":
        resp = s3.list_objects_v2(Bucket=bucket, Prefix="backups/")
        keys = sorted(
            obj["Key"] for obj in resp.get("Contents", []) if obj["Key"].endswith("shortspilot.db")
        )
        if not keys:
            key = "state/shortspilot.db"
        else:
            key = keys[-1]
    else:
        key = f"backups/{backup_date}/shortspilot.db"

    tmp_restore = target_db_path.with_suffix(".restore.tmp")
    s3.download_file(bucket, key, str(tmp_restore))
    # Integrity check before replacing active DB
    with closing(sqlite3.connect(tmp_restore)) as conn:
        check = conn.execute("PRAGMA integrity_check").fetchone()
        if not check or check[0] != "ok":
            raise RuntimeError(f"Restored SQLite DB failed integrity_check: {check}")
    tmp_restore.replace(target_db_path)
    return key


def main() -> None:
    cfg: Settings = get_settings()
    db_path = Path(cfg.DATABASE_URL.removeprefix("sqlite:///"))
    parser = argparse.ArgumentParser(description="ShortsPilot S3 state sync & restore")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pull")
    sub.add_parser("push")
    rest = sub.add_parser("restore")
    rest.add_argument("--date", default="latest", help="YYYY-MM-DD or latest")
    args = parser.parse_args()

    if args.cmd == "pull":
        ok = sync_pull(bucket=cfg.S3_STATE_BUCKET, db_path=db_path, region=cfg.AWS_REGION)
        print(f"pull_ok={ok}")
    elif args.cmd == "push":
        keys = sync_push(
            bucket=cfg.S3_STATE_BUCKET,
            db_path=db_path,
            summary_path=cfg.SANITIZED_SUMMARY_PATH,
            region=cfg.AWS_REGION,
        )
        print("pushed=", keys)
    elif args.cmd == "restore":
        key = restore_from_backup(
            bucket=cfg.S3_STATE_BUCKET,
            target_db_path=db_path,
            backup_date=args.date,
            region=cfg.AWS_REGION,
        )
        print(f"restored_from={key}")


if __name__ == "__main__":
    main()
