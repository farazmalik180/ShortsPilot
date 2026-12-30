"""AWS CDK App entrypoint for ShortsPilot."""

from __future__ import annotations

import os

import aws_cdk as cdk

from infra.stack import ShortsPilotStack

app = cdk.App()
ShortsPilotStack(
    app,
    "ShortsPilotStack",
    timezone=os.environ.get("TIMEZONE", "Asia/Karachi"),
    mode=os.environ.get("MODE", "dry_run"),
    compute_mode=os.environ.get("AWS_COMPUTE_MODE", "lambda"),
    env=cdk.Environment(
        account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
        region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
    ),
)
app.synth()
