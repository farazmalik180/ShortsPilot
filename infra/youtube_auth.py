"""Local headless OAuth 2.0 helper for generating and storing YouTube refresh tokens."""

from __future__ import annotations

import argparse
from pathlib import Path

import boto3
from google_auth_oauthlib.flow import InstalledAppFlow

from models.config import get_settings
from tools.youtube_client import YOUTUBE_SCOPES


def run_oauth_flow(
    client_secrets_path: Path,
    token_output_path: Path,
    *,
    open_browser: bool = True,
    push_to_ssm: bool = False,
    ssm_param_name: str = "/shortspilot/youtube_token_json",
    aws_region: str = "us-east-1",
) -> Path:
    """Run InstalledAppFlow on local machine and store refresh token safely."""
    if not client_secrets_path.exists():
        raise FileNotFoundError(
            f"OAuth client secrets JSON not found at {client_secrets_path}. "
            "Download it from Google Cloud Console -> Credentials."
        )

    print(
        "[IMPORTANT] Ensure your Google Cloud OAuth Consent Screen publishing status is set to "
        "'In production' BEFORE authorizing, otherwise refresh tokens expire after 7 days!",
        flush=True,
    )

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets_path), YOUTUBE_SCOPES)
    creds = flow.run_local_server(
        port=0,
        open_browser=open_browser,
        authorization_prompt_message="Open this URL in your browser to authorize:\n{url}\n",
        access_type="offline",
        prompt="consent",
    )
    token_json = creds.to_json()

    token_output_path.parent.mkdir(parents=True, exist_ok=True)
    token_output_path.write_text(token_json, encoding="utf-8")
    try:
        token_output_path.chmod(0o600)
    except OSError:
        pass

    if push_to_ssm:
        ssm = boto3.client("ssm", region_name=aws_region)
        ssm.put_parameter(
            Name=ssm_param_name,
            Value=token_json,
            Type="SecureString",
            Overwrite=True,
            Tags=[{"Key": "project", "Value": "shortspilot"}],
        )
        print(f"Uploaded encrypted token to SSM Parameter Store: {ssm_param_name}")

    print(f"Saved OAuth token to {token_output_path} (never commit this file).")
    return token_output_path


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="Authorize ShortsPilot YouTube OAuth token")
    parser.add_argument(
        "--client-secrets",
        type=Path,
        default=settings.YOUTUBE_CLIENT_SECRETS_PATH,
    )
    parser.add_argument(
        "--token-out",
        type=Path,
        default=settings.YOUTUBE_TOKEN_PATH,
    )
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--push-ssm", action="store_true")
    args = parser.parse_args()

    run_oauth_flow(
        args.client_secrets,
        args.token_out,
        open_browser=not args.no_browser,
        push_to_ssm=args.push_ssm,
        ssm_param_name=f"{settings.SSM_PREFIX}/youtube_token_json",
        aws_region=settings.AWS_REGION,
    )


if __name__ == "__main__":
    main()
