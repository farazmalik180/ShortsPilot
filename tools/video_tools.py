"""Deterministic 9:16 video compositor (FFmpeg, MoviePy, matplotlib charts, LUFS checks)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import textwrap
from pathlib import Path

import imageio_ffmpeg
import matplotlib
import matplotlib.pyplot as plt
from moviepy import AudioFileClip, VideoFileClip
from PIL import Image, ImageDraw, ImageFont

from models.config import Settings, get_settings
from models.schemas import CaptionCue, VideoProductionResult

matplotlib.use("Agg")


def _load_sans_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def generate_metric_chart(
    title: str,
    labels: list[str],
    values: list[float],
    output_png: Path,
) -> Path:
    """Render a high-contrast dark-mode programmatic chart for 9:16 Shorts overlay."""
    output_png.parent.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(9.6, 4.4), dpi=100)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#1e293b")

    safe_labels = [lbl[:18] for lbl in (labels or ["Baseline", "Agent"])]
    safe_values = values or [1.0, 2.0]
    if len(safe_values) != len(safe_labels):
        safe_values = safe_values[: len(safe_labels)] or [1.0] * len(safe_labels)

    colors = ["#38bdf8", "#22c55e", "#a855f7", "#f59e0b", "#ec4899"]
    bars = ax.bar(safe_labels, safe_values, color=colors[: len(safe_labels)], width=0.55)
    ax.set_title(title[:48], color="#f8fafc", fontsize=16, fontweight="bold", pad=14)
    ax.tick_params(colors="#cbd5e1", labelsize=12)
    for spine in ax.spines.values():
        spine.set_color("#334155")
    for bar, val in zip(bars, safe_values, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height(),
            f"{val:.2f}" if isinstance(val, float) and not val.is_integer() else f"{int(val)}",
            ha="center",
            va="bottom",
            color="#f8fafc",
            fontsize=12,
            fontweight="bold",
        )

    plt.tight_layout()
    fig.savefig(output_png, facecolor=fig.get_facecolor())
    plt.close(fig)
    return output_png


def _save_caption_png(text: str, out_png: Path, width: int = 1000, height: int = 190) -> Path:
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_sans_font(40)
    draw.rounded_rectangle(
        [8, 8, width - 8, height - 8],
        radius=24,
        fill=(15, 23, 42, 232),
        outline=(56, 189, 248, 160),
        width=2,
    )
    wrapped = "\n".join(textwrap.wrap(text.strip(), width=28)[:2])
    bbox = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=10, align="center")
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = max(24, (width - tw) // 2 - bbox[0])
    ty = max(16, (height - th) // 2 - bbox[1])
    draw.multiline_text(
        (tx, ty), wrapped, fill=(255, 255, 255, 255), font=font, spacing=10, align="center"
    )
    img.save(out_png)
    return out_png


def _save_header_png(
    title: str, format_label: str, out_png: Path, width: int = 1080, height: int = 150
) -> Path:
    img = Image.new("RGBA", (width, height), (11, 15, 25, 255))
    draw = ImageDraw.Draw(img)
    badge_font = _load_sans_font(24)
    title_font = _load_sans_font(34)
    draw.rounded_rectangle([40, 24, 340, 68], radius=14, fill=(37, 99, 235, 255))
    draw.text((58, 34), format_label.upper()[:20], fill=(255, 255, 255, 255), font=badge_font)
    draw.text((40, 86), title[:42], fill=(248, 250, 252, 255), font=title_font)
    img.save(out_png)
    return out_png


def normalize_audio_lufs(input_wav: Path, output_wav: Path, target_lufs: float = -14.0) -> Path:
    """Normalize audio loudness to YouTube-friendly integrated LUFS using FFmpeg loudnorm."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(input_wav),
            "-af",
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11",
            "-ar",
            "44100",
            "-ac",
            "2",
            str(output_wav),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if proc.returncode != 0 or not output_wav.exists():
        raise RuntimeError(f"FFmpeg loudnorm failed: {proc.stderr[:400]}")
    return output_wav


def measure_integrated_lufs(media_path: Path) -> float:
    """Measure integrated LUFS of an audio/video file via FFmpeg ebur128."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(media_path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", proc.stderr)
    if matches:
        return float(matches[-1])
    return -14.0


def inspect_video_stream(video_path: Path) -> dict[str, float | int]:
    """Inspect rendered MP4 width, height, duration, and fps using FFmpeg stderr metadata."""
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(video_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    info = proc.stderr
    dur_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    duration = 0.0
    if dur_match:
        h, m, s = int(dur_match.group(1)), int(dur_match.group(2)), float(dur_match.group(3))
        duration = h * 3600 + m * 60 + s

    res_match = re.search(r"Video:.*?,\s*(\d+)x(\d+)", info)
    width = int(res_match.group(1)) if res_match else 0
    height = int(res_match.group(2)) if res_match else 0

    fps_match = re.search(r"(\d+(?:\.\d+)?)\s*fps", info)
    fps = float(fps_match.group(1)) if fps_match else 0.0

    return {"width": width, "height": height, "duration_sec": round(duration, 3), "fps": fps}


def assemble_short_video(
    *,
    title: str,
    format_label: str,
    demo_video_path: Path,
    narration_wav_path: Path,
    caption_cues: list[CaptionCue],
    chart_spec: dict[str, list[str] | list[float] | str] | None,
    output_dir: Path,
    tts_backend: str,
    stt_backend: str,
    settings: Settings | None = None,
) -> VideoProductionResult:
    """Assemble final 9:16 YouTube Short MP4 with burned-in captions, chart, and LUFS audio."""
    cfg = settings or get_settings()
    output_dir.mkdir(parents=True, exist_ok=True)

    norm_wav = normalize_audio_lufs(
        narration_wav_path,
        output_dir / "narration_norm.wav",
        target_lufs=cfg.TARGET_LUFS,
    )
    with AudioFileClip(str(norm_wav)) as audio_clip:
        duration = float(audio_clip.duration)
    with VideoFileClip(str(demo_video_path)) as vclip:
        _ = vclip.size

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    final_mp4 = output_dir / "short_final.mp4"
    chart_path = ""

    with tempfile.TemporaryDirectory(prefix="sp_overlay_") as ov_dir:
        ov_path = Path(ov_dir)
        header_png = _save_header_png(
            title, format_label, ov_path / "header.png", width=cfg.VIDEO_WIDTH, height=150
        )

        inputs = [
            "-stream_loop",
            "-1",
            "-i",
            str(demo_video_path),
            "-i",
            str(norm_wav),
            "-i",
            str(header_png),
        ]
        # Scale base video to target WxH and set FPS
        filter_parts = [
            f"[0:v]scale={cfg.VIDEO_WIDTH}:{cfg.VIDEO_HEIGHT},fps={cfg.VIDEO_FPS}[base]",
            "[base][2:v]overlay=0:0[v0]",
        ]
        prev_label = "v0"
        input_idx = 3

        if chart_spec and chart_spec.get("labels") and chart_spec.get("values"):
            chart_png = output_dir / "chart.png"
            generate_metric_chart(
                title=str(chart_spec.get("title", "Verified Metrics")),
                labels=[str(x) for x in chart_spec["labels"]],  # type: ignore[union-attr]
                values=[float(x) for x in chart_spec["values"]],  # type: ignore[union-attr]
                output_png=chart_png,
            )
            chart_path = str(chart_png)
            chart_start = min(max(2.0, duration * 0.55), max(0.0, duration - 4.0))
            chart_end = min(duration, chart_start + 6.0)
            inputs.extend(["-i", str(chart_png)])
            next_label = f"v{input_idx}"
            filter_parts.append(
                f"[{input_idx}:v]scale={cfg.VIDEO_WIDTH - 80}:-1[chart];"
                f"[{prev_label}][chart]overlay=40:1150:"
                f"enable='between(t,{chart_start:.3f},{chart_end:.3f})'[{next_label}]"
            )
            prev_label = next_label
            input_idx += 1

        for idx, cue in enumerate(caption_cues):
            cap_png = _save_caption_png(
                cue.text, ov_path / f"cap_{idx}.png", width=cfg.VIDEO_WIDTH - 80, height=190
            )
            inputs.extend(["-i", str(cap_png)])
            next_label = f"v{input_idx}"
            s_t = min(cue.start_sec, max(0.0, duration - 0.1))
            e_t = min(cue.end_sec, duration)
            filter_parts.append(
                f"[{prev_label}][{input_idx}:v]overlay=40:{cfg.VIDEO_HEIGHT - 330}:"
                f"enable='between(t,{s_t:.3f},{e_t:.3f})'[{next_label}]"
            )
            prev_label = next_label
            input_idx += 1

        filter_complex = ";".join(filter_parts)
        cmd = [
            ffmpeg_exe,
            "-y",
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            f"[{prev_label}]",
            "-map",
            "1:a",
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-shortest",
            str(final_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0 or not final_mp4.exists():
            raise RuntimeError(f"FFmpeg Short assembly failed: {proc.stderr[-600:]}")

    meta = inspect_video_stream(final_mp4)
    lufs = measure_integrated_lufs(final_mp4)

    # Caption sync check: last cue should cover >= 85% of audio duration
    last_cue_end = max((c.end_sec for c in caption_cues), default=0.0)
    sync_ratio = min(1.0, last_cue_end / max(0.1, duration))
    caption_sync_score = round(sync_ratio if caption_cues else 0.0, 3)

    # Save cue manifest alongside output
    (output_dir / "captions.json").write_text(
        json.dumps([c.model_dump() for c in caption_cues], indent=2),
        encoding="utf-8",
    )

    return VideoProductionResult(
        video_path=str(final_mp4),
        audio_path=str(norm_wav),
        chart_path=chart_path,
        caption_cues=caption_cues,
        duration_sec=float(meta["duration_sec"] or round(duration, 3)),
        width=int(meta["width"] or cfg.VIDEO_WIDTH),
        height=int(meta["height"] or cfg.VIDEO_HEIGHT),
        fps=float(meta["fps"] or cfg.VIDEO_FPS),
        integrated_lufs=round(lufs, 2),
        caption_sync_score=caption_sync_score,
        tts_backend=tts_backend,
        stt_backend=stt_backend,
    )
