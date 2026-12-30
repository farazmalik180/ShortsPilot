"""Create an AWS Budget with email alerts BEFORE deploying any ShortsPilot AWS resource."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

import boto3


def create_shortspilot_budget(
    *,
    alert_email: str,
    monthly_limit_usd: float = 2.0,
    budget_name: str = "shortspilot-monthly-cap",
    region: str = "us-east-1",
) -> dict[str, object]:
    """Create or update an AWS cost budget filtered by project=shortspilot + account cap."""
    sts = boto3.client("sts", region_name=region)
    account_id = sts.get_caller_identity()["Account"]
    budgets = boto3.client("budgets", region_name="us-east-1")

    start_month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    budget_def = {
        "BudgetName": budget_name,
        "BudgetLimit": {"Amount": f"{monthly_limit_usd:.2f}", "Unit": "USD"},
        "TimeUnit": "MONTHLY",
        "TimePeriod": {"Start": start_month},
        "BudgetType": "COST",
        "CostFilters": {"TagKeyValue": ["user:project$shortspilot"]},
    }

    notifications = [
        {
            "Notification": {
                "NotificationType": "ACTUAL",
                "ComparisonOperator": "GREATER_THAN",
                "Threshold": float(pct),
                "ThresholdType": "PERCENTAGE",
            },
            "Subscribers": [{"SubscriptionType": "EMAIL", "Address": alert_email}],
        }
        for pct in (50, 80, 100)
    ]
    notifications.append(
        {
            "Notification": {
                "NotificationType": "FORECASTED",
                "ComparisonOperator": "GREATER_THAN",
                "Threshold": 100.0,
                "ThresholdType": "PERCENTAGE",
            },
            "Subscribers": [{"SubscriptionType": "EMAIL", "Address": alert_email}],
        }
    )

    try:
        budgets.describe_budget(AccountId=account_id, BudgetName=budget_name)
        budgets.update_budget(AccountId=account_id, NewBudget=budget_def)
        action = "updated"
    except budgets.exceptions.NotFoundException:
        budgets.create_budget(
            AccountId=account_id,
            Budget=budget_def,
            NotificationsWithSubscribers=notifications,
        )
        action = "created"

    return {
        "account_id": account_id,
        "budget_name": budget_name,
        "monthly_limit_usd": monthly_limit_usd,
        "action": action,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Create ShortsPilot AWS Budget with alerts")
    parser.add_argument("--email", required=True, help="Alert email address")
    parser.add_argument("--limit-usd", type=float, default=2.0, help="Monthly cap in USD")
    parser.add_argument("--name", default="shortspilot-monthly-cap")
    args = parser.parse_args()

    res = create_shortspilot_budget(
        alert_email=args.email,
        monthly_limit_usd=args.limit_usd,
        budget_name=args.name,
    )
    print(f"Budget {res['action']}: {res['budget_name']} (${res['monthly_limit_usd']}/mo)")


if __name__ == "__main__":
    main()
