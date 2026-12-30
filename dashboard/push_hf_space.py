"""Push sanitized summary.json to the public Hugging Face Space (zero secrets)."""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import HfApi

from models.config import get_settings


def push_summary_to_hf_space(
    *,
    space_repo: str = "MF180/shortspilot-telemetry",
    summary_path: Path | None = None,
    token: str | None = None,
) -> bool:
    """Upload sanitized summary.json to Hugging Face Space when HF_TOKEN is configured."""
    hf_token = (token or os.environ.get("HF_TOKEN", "")).strip()
    if not hf_token:
        return False
    cfg = get_settings()
    src = summary_path or cfg.SANITIZED_SUMMARY_PATH
    if not src.exists():
        return False

    api = HfApi(token=hf_token)
    api.upload_file(
        path_or_fileobj=str(src),
        path_in_repo="summary.json",
        repo_id=space_repo,
        repo_type="space",
        commit_message="Update sanitized ShortsPilot telemetry summary",
    )
    return True


def main() -> None:
    ok = push_summary_to_hf_space(
        space_repo=os.environ.get("HF_SPACE_REPO", "MF180/shortspilot-telemetry"),
    )
    print(f"hf_summary_pushed={ok}")


if __name__ == "__main__":
    main()
