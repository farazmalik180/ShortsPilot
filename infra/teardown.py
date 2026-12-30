"""Complete teardown script removing all ShortsPilot AWS resources cleanly."""

from __future__ import annotations

import argparse
import logging

import boto3

logger = logging.getLogger(__name__)


def empty_and_delete_bucket(bucket_name: str, region: str = "us-east-1") -> None:
    """Delete all object versions, delete markers, and the S3 bucket itself."""
    s3 = boto3.client("s3", region_name=region)
    paginator = s3.get_paginator("list_object_versions")
    for page in paginator.paginate(Bucket=bucket_name):
        objects: list[dict[str, str]] = []
        for v in page.get("Versions", []):
            objects.append({"Key": v["Key"], "VersionId": v["VersionId"]})
        for dm in page.get("DeleteMarkers", []):
            objects.append({"Key": dm["Key"], "VersionId": dm["VersionId"]})
        if objects:
            s3.delete_objects(Bucket=bucket_name, Delete={"Objects": objects})
    s3.delete_bucket(Bucket=bucket_name)


def teardown_all(
    *,
    stack_name: str = "ShortsPilotStack",
    ssm_prefix: str = "/shortspilot",
    budget_name: str = "shortspilot-monthly-cap",
    delete_budget: bool = False,
    region: str = "us-east-1",
) -> list[str]:
    """Delete CloudFormation stack, versioned S3 buckets, ECR images, SSM params, and logs."""
    removed: list[str] = []
    cfn = boto3.client("cloudformation", region_name=region)
    ecr = boto3.client("ecr", region_name=region)
    ssm = boto3.client("ssm", region_name=region)
    logs = boto3.client("logs", region_name=region)
    sts = boto3.client("sts", region_name=region)
    account_id = sts.get_caller_identity()["Account"]

    # 1. Inspect stack resources before deleting so we can empty S3/ECR cleanly
    try:
        res_list = cfn.list_stack_resources(StackName=stack_name).get("StackResourceSummaries", [])
        for r in res_list:
            if r["ResourceType"] == "AWS::S3::Bucket" and r.get("PhysicalResourceId"):
                try:
                    empty_and_delete_bucket(r["PhysicalResourceId"], region=region)
                    removed.append(f"s3:{r['PhysicalResourceId']}")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to empty S3 bucket: %s", type(exc).__name__)
            elif r["ResourceType"] == "AWS::ECR::Repository" and r.get("PhysicalResourceId"):
                try:
                    ecr.delete_repository(repositoryName=r["PhysicalResourceId"], force=True)
                    removed.append(f"ecr:{r['PhysicalResourceId']}")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to delete ECR repo: %s", type(exc).__name__)
        cfn.delete_stack(StackName=stack_name)
        waiter = cfn.get_waiter("stack_delete_complete")
        waiter.wait(StackName=stack_name)
        removed.append(f"stack:{stack_name}")
    except cfn.exceptions.ClientError:
        pass

    # 2. Delete SSM parameters under prefix
    paginator = ssm.get_paginator("get_parameters_by_path")
    names: list[str] = []
    for page in paginator.paginate(Path=ssm_prefix, Recursive=True):
        names.extend(p["Name"] for p in page.get("Parameters", []))
    for i in range(0, len(names), 10):
        ssm.delete_parameters(Names=names[i : i + 10])
        removed.extend(f"ssm:{n}" for n in names[i : i + 10])

    # 3. Clean up LogGroups tagged or prefixed with shortspilot
    lg_pag = logs.get_paginator("describe_log_groups")
    for prefix in ("/ecs/shortspilot", "/aws/shortspilot", "/aws/lambda/shortspilot"):
        for page in lg_pag.paginate(logGroupNamePrefix=prefix):
            for lg in page.get("logGroups", []):
                logs.delete_log_group(logGroupName=lg["logGroupName"])
                removed.append(f"logs:{lg['logGroupName']}")

    # 4. Optionally delete AWS Budget
    if delete_budget:
        budgets = boto3.client("budgets", region_name="us-east-1")
        try:
            budgets.delete_budget(AccountId=account_id, BudgetName=budget_name)
            removed.append(f"budget:{budget_name}")
        except budgets.exceptions.NotFoundException:
            pass

    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description="Tear down all ShortsPilot AWS resources")
    parser.add_argument("--stack", default="ShortsPilotStack")
    parser.add_argument("--ssm-prefix", default="/shortspilot")
    parser.add_argument("--delete-budget", action="store_true")
    parser.add_argument("--region", default="us-east-1")
    args = parser.parse_args()

    removed = teardown_all(
        stack_name=args.stack,
        ssm_prefix=args.ssm_prefix,
        delete_budget=args.delete_budget,
        region=args.region,
    )
    print("Teardown complete. Removed:", removed)


if __name__ == "__main__":
    main()
