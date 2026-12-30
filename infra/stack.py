"""AWS CDK Stack for ShortsPilot (serverless Fargate Spot + S3 state + EventBridge + Watchdog)."""

from __future__ import annotations

import json
from pathlib import Path

from aws_cdk import (
    Duration,
    RemovalPolicy,
    Stack,
    Tags,
)
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr as ecr
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_scheduler as scheduler
from aws_cdk import aws_sns as sns
from constructs import Construct


class ShortsPilotStack(Stack):
    """Cost-minimized, zero-NAT-gateway, zero-ALB AWS architecture for ShortsPilot."""

    def __init__(
        self,
        scope: Construct,
        construct_id: str,
        *,
        timezone: str = "Asia/Karachi",
        pipeline_hour: int = 14,
        pipeline_minute: int = 0,
        mode: str = "dry_run",
        **kwargs: object,
    ) -> None:
        super().__init__(scope, construct_id, **kwargs)  # type: ignore[arg-type]

        # Tag EVERY resource project=shortspilot
        Tags.of(self).add("project", "shortspilot")

        # 1. Versioned S3 bucket for SQLite state, nightly backups, and sanitized summary
        state_bucket = s3.Bucket(
            self,
            "StateBucket",
            versioned=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            removal_policy=RemovalPolicy.RETAIN,
            lifecycle_rules=[
                s3.LifecycleRule(
                    id="ExpireOldBackups",
                    prefix="backups/",
                    expiration=Duration.days(30),
                    noncurrent_version_expiration=Duration.days(14),
                )
            ],
        )

        # 2. ECR repo with lifecycle rule (keep <= 3 images to stay inside 500MB free limit)
        repo = ecr.Repository(
            self,
            "PipelineRepo",
            repository_name="shortspilot-pipeline",
            image_scan_on_push=True,
            removal_policy=RemovalPolicy.DESTROY,
            empty_on_delete=True,
            lifecycle_rules=[ecr.LifecycleRule(max_image_count=3)],
        )

        # 3. Minimal VPC with PUBLIC subnets only (0 NAT Gateways -> saves $32.40/mo)
        vpc = ec2.Vpc(
            self,
            "PublicOnlyVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24,
                )
            ],
        )

        # 4. ECS Cluster with Fargate Spot capacity provider
        cluster = ecs.Cluster(
            self,
            "ShortsPilotCluster",
            vpc=vpc,
            enable_fargate_capacity_providers=True,
        )

        log_group = logs.LogGroup(
            self,
            "PipelineLogs",
            log_group_name="/ecs/shortspilot-pipeline",
            retention=logs.RetentionDays.TWO_WEEKS,
            removal_policy=RemovalPolicy.DESTROY,
        )

        alert_topic = sns.Topic(
            self,
            "AlertTopic",
            topic_name="shortspilot-alerts",
        )

        task_role = iam.Role(
            self,
            "PipelineTaskRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"),
        )
        state_bucket.grant_read_write(task_role)
        alert_topic.grant_publish(task_role)
        task_role.add_to_principal_policy(
            iam.PolicyStatement(
                actions=["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"],
                resources=[f"arn:aws:ssm:{self.region}:{self.account}:parameter/shortspilot/*"],
            )
        )

        task_def = ecs.FargateTaskDefinition(
            self,
            "PipelineTaskDef",
            cpu=512,
            memory_limit_mib=1024,
            task_role=task_role,
        )
        task_def.add_container(
            "ShortsPilotContainer",
            image=ecs.ContainerImage.from_ecr_repository(repo, "latest"),
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="shortspilot",
                log_group=log_group,
            ),
            environment={
                "TIMEZONE": timezone,
                "MODE": mode,
                "S3_STATE_BUCKET": state_bucket.bucket_name,
                "SNS_ALERT_TOPIC_ARN": alert_topic.topic_arn,
                "SSM_PREFIX": "/shortspilot",
                "AWS_REGION": self.region,
            },
        )

        # 5. EventBridge Scheduler -> ECS RunTask on Fargate Spot
        scheduler_role = iam.Role(
            self,
            "SchedulerRole",
            assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"),
        )
        task_def.grant_run(scheduler_role)

        subnet_ids = [s.subnet_id for s in vpc.public_subnets]
        ecs_target = {
            "TaskDefinitionArn": task_def.task_definition_arn,
            "CapacityProviderStrategy": [{"CapacityProvider": "FARGATE_SPOT", "Weight": 1}],
            "NetworkConfiguration": {
                "awsvpcConfiguration": {
                    "Subnets": subnet_ids,
                    "AssignPublicIp": "ENABLED",
                }
            },
        }
        scheduler.CfnSchedule(
            self,
            "DailyPipelineSchedule",
            name="shortspilot-daily-pipeline",
            schedule_expression=f"cron({pipeline_minute} {pipeline_hour} * * ? *)",
            schedule_expression_timezone=timezone,
            flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
            target=scheduler.CfnSchedule.TargetProperty(
                arn=cluster.cluster_arn,
                role_arn=scheduler_role.role_arn,
                ecs_parameters=scheduler.CfnSchedule.EcsParametersProperty(
                    task_definition_arn=task_def.task_definition_arn,
                    capacity_provider_strategy=[
                        scheduler.CfnSchedule.CapacityProviderStrategyItemProperty(
                            capacity_provider="FARGATE_SPOT",
                            weight=1,
                        )
                    ],
                    network_configuration=scheduler.CfnSchedule.NetworkConfigurationProperty(
                        awsvpc_configuration=scheduler.CfnSchedule.AwsVpcConfigurationProperty(
                            subnets=subnet_ids,
                            assign_public_ip="ENABLED",
                        )
                    ),
                ),
            ),
        )
        _ = ecs_target

        # 6. Lightweight Lambda Dead-Man Watchdog (17:05 & 19:15 in configured timezone)
        watchdog_logs = logs.LogGroup(
            self,
            "WatchdogLogs",
            log_group_name="/aws/lambda/shortspilot-watchdog",
            retention=logs.RetentionDays.TWO_WEEKS,
            removal_policy=RemovalPolicy.DESTROY,
        )
        watchdog_code = Path(__file__).with_name("watchdog_lambda.py").read_text(encoding="utf-8")
        watchdog_fn = lambda_.Function(
            self,
            "DeadManWatchdog",
            runtime=lambda_.Runtime.PYTHON_3_12,
            handler="index.handler",
            code=lambda_.Code.from_inline(watchdog_code),
            timeout=Duration.seconds(15),
            memory_size=128,
            log_group=watchdog_logs,
            environment={
                "S3_STATE_BUCKET": state_bucket.bucket_name,
                "SNS_ALERT_TOPIC_ARN": alert_topic.topic_arn,
                "TIMEZONE": timezone,
                "MODE": mode,
            },
        )
        state_bucket.grant_read(watchdog_fn)
        alert_topic.grant_publish(watchdog_fn)

        lambda_sched_role = iam.Role(
            self,
            "WatchdogSchedulerRole",
            assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"),
        )
        watchdog_fn.grant_invoke(lambda_sched_role)

        for label, cron_expr in (
            ("PrePublishCheck", "cron(5 17 * * ? *)"),
            ("PostPublishCheck", "cron(15 19 * * ? *)"),
        ):
            scheduler.CfnSchedule(
                self,
                f"Watchdog{label}",
                name=f"shortspilot-watchdog-{label.lower()}",
                schedule_expression=cron_expr,
                schedule_expression_timezone=timezone,
                flexible_time_window=scheduler.CfnSchedule.FlexibleTimeWindowProperty(mode="OFF"),
                target=scheduler.CfnSchedule.TargetProperty(
                    arn=watchdog_fn.function_arn,
                    role_arn=lambda_sched_role.role_arn,
                    input=json.dumps({"check": label}),
                ),
            )
