"""Deploy ShortsPilot Copilot to a private Hugging Face Docker Space (free cpu-basic)."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from dotenv import dotenv_values
from huggingface_hub import HfApi, get_token

DEFAULT_SPACE_REPO = "MF180/shortspilot-copilot"


def build_hf_bundle(repo_root: Path, stage_dir: Path) -> Path:
    """Copy clean Copilot source bundle into stage_dir (excludes secrets, .env, .venv, data)."""
    hf_dir = repo_root / "infra" / "hf_copilot"
    shutil.copy2(hf_dir / "Dockerfile", stage_dir / "Dockerfile")
    shutil.copy2(hf_dir / "README.md", stage_dir / "README.md")
    shutil.copy2(repo_root / "README.md", stage_dir / "README.repo.md")
    shutil.copy2(repo_root / "pyproject.toml", stage_dir / "pyproject.toml")
    shutil.copy2(repo_root / "streamlit_app.py", stage_dir / "streamlit_app.py")

    for sub in ("agents", "flows", "models", "tools", "dashboard", "assets"):
        shutil.copytree(
            repo_root / sub,
            stage_dir / sub,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".mypy_cache"),
        )
    return stage_dir


def deploy_copilot_space(
    *,
    repo_root: Path | None = None,
    space_repo: str = DEFAULT_SPACE_REPO,
    passcode: str = "",
) -> str:
    """Create/update private HF Docker Space, sync secrets cleanly, and upload code."""
    root = (repo_root or Path(__file__).resolve().parents[1]).resolve()
    hf_token = (os.environ.get("HF_TOKEN") or get_token() or "").strip()
    if not hf_token:
        raise RuntimeError("Hugging Face token missing. Sign in via huggingface-hub first.")

    api = HfApi(token=hf_token)
    api.create_repo(
        repo_id=space_repo,
        repo_type="space",
        space_sdk="docker",
        private=True,
        exist_ok=True,
    )

    env_vals = dotenv_values(root / ".env") if (root / ".env").exists() else {}
    groq_key = (os.environ.get("GROQ_API_KEY") or str(env_vals.get("GROQ_API_KEY") or "")).strip()
    yt_file = root / "secrets" / "youtube_token.json"
    yt_json = (
        os.environ.get("YOUTUBE_TOKEN_JSON")
        or (yt_file.read_text(encoding="utf-8").strip() if yt_file.exists() else "")
    ).strip()
    app_passcode = (passcode or os.environ.get("APP_PASSCODE") or "").strip()

    secrets_to_set: dict[str, str] = {
        "HF_TOKEN": hf_token,
        "TTS_PROVIDER": "piper",
        "STT_PROVIDER": "faster_whisper",
    }
    if groq_key:
        secrets_to_set["GROQ_API_KEY"] = groq_key
    if yt_json:
        secrets_to_set["YOUTUBE_TOKEN_JSON"] = yt_json
    if app_passcode:
        secrets_to_set["APP_PASSCODE"] = app_passcode

    for key, value in secrets_to_set.items():
        api.add_space_secret(repo_id=space_repo, key=key, value=value)

    with tempfile.TemporaryDirectory(prefix="sp_hf_copilot_") as tmp_dir:
        stage = build_hf_bundle(root, Path(tmp_dir))
        api.upload_folder(
            repo_id=space_repo,
            repo_type="space",
            folder_path=str(stage),
            commit_message="Deploy ShortsPilot Copilot Docker Space",
            delete_patterns=["*"],
        )

    return f"https://huggingface.co/spaces/{space_repo}"


def main() -> None:
    space_repo = os.environ.get("HF_COPILOT_SPACE_REPO", DEFAULT_SPACE_REPO)
    url = deploy_copilot_space(space_repo=space_repo)
    print(f"Deployed private HF Space: {url}")


if __name__ == "__main__":
    main()
