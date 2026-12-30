"""One-command dry-run demo generating a real 9:16 Short MP4, GIF preview, and summary."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg

from flows.daily_pipeline import run_daily_pipeline
from models.config import RunMode, Settings


def create_preview_gif(mp4_path: Path, gif_path: Path, fps: int = 8, width: int = 360) -> Path:
    """Create a lightweight showcase GIF from the rendered 9:16 MP4 using FFmpeg palettegen."""
    gif_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        ffmpeg_exe,
        "-y",
        "-t",
        "8",
        "-i",
        str(mp4_path),
        "-vf",
        f"fps={fps},scale={width}:-1:flags=lanczos,split[s0][s1];"
        "[s0]palettegen[p];[s1][p]paletteuse",
        str(gif_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0 or not gif_path.exists():
        raise RuntimeError(f"GIF generation failed: {proc.stderr[:400]}")
    return gif_path


def main() -> None:
    settings = Settings(
        MODE=RunMode.DRY_RUN,
        DATABASE_URL="sqlite:///./data/demo_shortspilot.db",
        OUTPUT_DIR=Path("./outputs/demo"),
        CACHE_DIR=Path("./data/cache"),
        SANITIZED_SUMMARY_PATH=Path("./dashboard/summary.json"),
    )
    settings.ensure_directories()

    print("=== ShortsPilot One-Command Dry-Run Demo ===")
    state = run_daily_pipeline(settings=settings, allow_network=False)

    if state.blocked_reason:
        print(f"Run blocked: {state.blocked_reason}")
        raise SystemExit(1)

    assert state.topic is not None
    assert state.demo is not None
    assert state.gate is not None
    assert state.video is not None
    assert state.publish is not None

    mp4_path = Path(state.video.video_path)
    gif_path = create_preview_gif(mp4_path, Path("docs/assets/shortspilot-demo.gif"))

    print(f"Run ID          : {state.run_id}")
    print(f"Topic           : {state.topic.chosen_title} ({state.topic.chosen_format.value})")
    print(f"Demo Verified   : {state.demo.verified} (metrics={state.demo.metrics})")
    print(
        f"Gate Passed     : {state.gate.passed} "
        f"(orig={state.gate.originality_score}, acc={state.gate.accuracy_score}, "
        f"risk={state.gate.policy_risk_score}, tech={state.gate.tech_score})"
    )
    print(
        f"Video Asset     : {mp4_path} ({state.video.width}x{state.video.height}, "
        f"{state.video.duration_sec:.1f}s, {state.video.integrated_lufs} LUFS)"
    )
    print(f"Publish Receipt : {state.publish.action} (schedule={state.publish.publish_at})")
    print(f"Demo Preview GIF: {gif_path}")
    print(f"Sanitized JSON  : {settings.SANITIZED_SUMMARY_PATH}")


if __name__ == "__main__":
    main()
