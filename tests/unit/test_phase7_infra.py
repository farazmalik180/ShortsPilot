"""Unit tests for Phase 7: AWS CDK assertions (Lambda + Fargate), S3 sync, Lambda handlers."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import aws_cdk as cdk
from aws_cdk import assertions

from infra.stack import ShortsPilotStack
from infra.state_sync import restore_from_backup, sync_pull, sync_push
from infra.watchdog_lambda import evaluate_watchdog


def test_cdk_default_lambda_stack_is_always_free_compute() -> None:
    app = cdk.App()
    stack = ShortsPilotStack(app, "TestLambdaStack")
    template = assertions.Template.from_stack(stack)

    # S3 versioned & encrypted
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "VersioningConfiguration": {"Status": "Enabled"},
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            },
        },
    )

    # Zero VPCs / NAT Gateways / ECS Clusters in default Lambda mode
    template.resource_count_is("AWS::EC2::VPC", 0)
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::ECS::Cluster", 0)

    # 2 Lambda functions: Daily Pipeline Container + Dead-Man Watchdog
    template.resource_count_is("AWS::Lambda::Function", 2)
    template.has_resource_properties(
        "AWS::Lambda::Function",
        {"PackageType": "Image", "MemorySize": 2048, "Timeout": 900},
    )

    # EventBridge Scheduler in Asia/Karachi
    template.has_resource_properties(
        "AWS::Scheduler::Schedule",
        {"ScheduleExpressionTimezone": "Asia/Karachi"},
    )

    # Tagged project=shortspilot
    template.has_resource_properties(
        "AWS::SNS::Topic",
        {"Tags": [{"Key": "project", "Value": "shortspilot"}]},
    )


def test_cdk_optional_fargate_spot_stack_has_zero_nat() -> None:
    app = cdk.App()
    stack = ShortsPilotStack(app, "TestFargateStack", compute_mode="fargate_spot")
    template = assertions.Template.from_stack(stack)

    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.has_resource_properties(
        "AWS::Scheduler::Schedule",
        {
            "ScheduleExpressionTimezone": "Asia/Karachi",
            "Target": {
                "EcsParameters": {
                    "CapacityProviderStrategy": [{"CapacityProvider": "FARGATE_SPOT", "Weight": 1}]
                }
            },
        },
    )


def test_s3_state_sync_backup_and_restore(tmp_path: Path) -> None:
    bucket_store: dict[str, bytes] = {}

    class FakeS3:
        def upload_file(self, filename: str, bucket: str, key: str, ExtraArgs=None) -> None:  # noqa: N803
            _ = (bucket, ExtraArgs)
            bucket_store[key] = Path(filename).read_bytes()

        def download_file(self, bucket: str, key: str, filename: str) -> None:
            _ = bucket
            Path(filename).write_bytes(bucket_store[key])

        def list_objects_v2(self, Bucket: str, Prefix: str) -> dict[str, object]:  # noqa: N803
            _ = Bucket
            return {"Contents": [{"Key": k} for k in sorted(bucket_store) if k.startswith(Prefix)]}

    db_path = tmp_path / "shortspilot.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE runs (id TEXT PRIMARY KEY)")
        conn.execute("INSERT INTO runs VALUES ('r-sync-1')")
    summary_path = tmp_path / "summary.json"
    summary_path.write_text('{"project": "ShortsPilot"}', encoding="utf-8")

    fake_s3 = FakeS3()
    uploaded = sync_push(
        bucket="my-bucket",
        db_path=db_path,
        summary_path=summary_path,
        backup_date="2026-12-30",
        s3_client=fake_s3,
    )
    assert "state/shortspilot.db" in uploaded
    assert "backups/2026-12-30/shortspilot.db" in uploaded
    assert "public/summary.json" in uploaded

    restored_db = tmp_path / "restored.db"
    assert sync_pull(bucket="my-bucket", db_path=restored_db, s3_client=fake_s3) is True
    used_key = restore_from_backup(
        bucket="my-bucket",
        target_db_path=restored_db,
        backup_date="latest",
        s3_client=fake_s3,
    )
    assert used_key == "backups/2026-12-30/shortspilot.db"
    with sqlite3.connect(restored_db) as conn:
        row = conn.execute("SELECT id FROM runs").fetchone()
        assert row == ("r-sync-1",)


def test_watchdog_lambda_checks() -> None:
    tz = ZoneInfo("Asia/Karachi")
    after_17 = datetime(2026, 12, 30, 17, 5, tzinfo=tz)
    healthy, msg = evaluate_watchdog(
        {"runs": []}, tz_name="Asia/Karachi", mode="live", now=after_17
    )
    assert healthy is False
    assert "17:00" in msg

    after_1910 = datetime(2026, 12, 30, 19, 15, tzinfo=tz)
    healthy_pub, _ = evaluate_watchdog(
        {"runs": [{"run_date": "2026-12-30", "youtube_url": "https://youtube.com/shorts/abc"}]},
        tz_name="Asia/Karachi",
        mode="live",
        now=after_1910,
    )
    assert healthy_pub is True
