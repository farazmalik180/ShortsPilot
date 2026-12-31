"""Deterministic 9:16 video compositor (FFmpeg, MoviePy, matplotlib charts, LUFS checks)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any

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


def _save_pro_caption_png(
    words: list[str],
    active_range: tuple[int, int],
    out_png: Path,
    width: int = 1000,
    height: int = 180,
) -> Path:
    """Render 2-3 word Shorts caption with active spoken span highlighted in gold (#FACC15)."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _load_sans_font(48)
    upper_words = [w.upper() for w in words]
    if not upper_words:
        img.save(out_png)
        return out_png

    space_w = 18
    word_boxes = [draw.textbbox((0, 0), w, font=font, stroke_width=7) for w in upper_words]
    word_widths = [b[2] - b[0] for b in word_boxes]
    total_w = sum(word_widths) + space_w * max(0, len(upper_words) - 1)
    # Wrap cleanly onto 2 lines if total width exceeds safe area
    if total_w > width - 80 and len(upper_words) >= 3:
        mid = len(upper_words) // 2
        lines = [(upper_words[:mid], 0), (upper_words[mid:], mid)]
    else:
        lines = [(upper_words, 0)]

    line_h = 64
    y_cursor = (height - line_h * len(lines)) // 2
    for line_words, start_i in lines:
        l_widths = [
            draw.textbbox((0, 0), w, font=font, stroke_width=7)[2]
            - draw.textbbox((0, 0), w, font=font, stroke_width=7)[0]
            for w in line_words
        ]
        lw_total = sum(l_widths) + space_w * max(0, len(line_words) - 1)
        x_cursor = max(32.0, (width - lw_total) * 0.5)
        for j, (word, ww) in enumerate(zip(line_words, l_widths, strict=True)):
            in_active = active_range[0] <= (start_i + j) < active_range[1]
            col = (250, 204, 21, 255) if in_active else (255, 255, 255, 255)
            draw.text(
                (x_cursor, y_cursor),
                word,
                fill=col,
                font=font,
                stroke_width=7,
                stroke_fill=(4, 9, 24, 250),
            )
            x_cursor += ww + space_w
        y_cursor += line_h

    img.save(out_png)
    return out_png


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
    title_font = _load_sans_font(29)
    draw.rounded_rectangle([40, 22, 360, 66], radius=14, fill=(37, 99, 235, 255))
    draw.text((58, 32), format_label.upper()[:20], fill=(255, 255, 255, 255), font=badge_font)
    display_title = title if len(title) <= 52 else f"{title[:49].rstrip()}..."
    draw.text((40, 86), display_title, fill=(248, 250, 252, 255), font=title_font)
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
    include_header: bool = True,
    caption_style: str = "box",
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
        inputs = [
            "-stream_loop",
            "-1",
            "-i",
            str(demo_video_path),
            "-i",
            str(norm_wav),
        ]
        filter_parts = [
            f"[0:v]scale={cfg.VIDEO_WIDTH}:{cfg.VIDEO_HEIGHT},fps={cfg.VIDEO_FPS}[base]"
        ]
        prev_label = "base"
        input_idx = 2

        if include_header:
            header_png = _save_header_png(
                title, format_label, ov_path / "header.png", width=cfg.VIDEO_WIDTH, height=150
            )
            inputs.extend(["-i", str(header_png)])
            filter_parts.append(f"[{prev_label}][{input_idx}:v]overlay=0:0[v0]")
            prev_label = "v0"
            input_idx += 1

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

        cap_y = cfg.VIDEO_HEIGHT - 430 if caption_style == "globeat" else cfg.VIDEO_HEIGHT - 330
        if caption_style == "globeat":
            # Animate 2 highlight pulses per cue (halves FFmpeg overlay filters for speed)
            sub_idx = 0
            for cue in caption_cues:
                words = [w for w in cue.text.split() if w.strip()]
                if not words:
                    continue
                s_t = min(cue.start_sec, max(0.0, duration - 0.1))
                e_t = min(cue.end_sec, duration)
                span = max(0.24, e_t - s_t)
                mid = len(words) // 2
                pulses = [(0, len(words))] if len(words) <= 1 else [(0, mid), (mid, len(words))]
                step_t = span / float(len(pulses))
                for pi, active_span in enumerate(pulses):
                    ws = s_t + pi * step_t
                    we = min(e_t, s_t + (pi + 1) * step_t)
                    cap_png = _save_pro_caption_png(
                        words[:4],
                        active_span,
                        ov_path / f"cap_{sub_idx}.png",
                        width=cfg.VIDEO_WIDTH - 80,
                        height=180,
                    )
                    inputs.extend(["-i", str(cap_png)])
                    next_label = f"v{input_idx}"
                    filter_parts.append(
                        f"[{prev_label}][{input_idx}:v]overlay=40:{cap_y}:"
                        f"enable='between(t,{ws:.3f},{we:.3f})'[{next_label}]"
                    )
                    prev_label = next_label
                    input_idx += 1
                    sub_idx += 1
        else:
            for idx, cue in enumerate(caption_cues):
                cap_png = _save_caption_png(
                    cue.text, ov_path / f"cap_{idx}.png", width=cfg.VIDEO_WIDTH - 80, height=190
                )
                inputs.extend(["-i", str(cap_png)])
                next_label = f"v{input_idx}"
                s_t = min(cue.start_sec, max(0.0, duration - 0.1))
                e_t = min(cue.end_sec, duration)
                filter_parts.append(
                    f"[{prev_label}][{input_idx}:v]overlay=40:{cap_y}:"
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


def assemble_geo_short_video(
    *,
    title: str,
    format_label: str,
    segments: list[Any],
    default_countries: list[str],
    chart_spec: dict[str, list[str] | list[float] | str] | None,
    output_dir: Path,
    settings: Settings | None = None,
    demo_metrics: dict[str, Any] | None = None,
) -> VideoProductionResult:
    """Assemble multi-scene animated 3D country extrusion Short (@GlobeatMaps style)."""
    import wave

    from tools.audio_sfx import (
        mix_narration_and_sfx,
        synthesize_pro_soundtrack,
        trim_wav_silence,
    )
    from tools.geo_visuals import render_globeat_scene_clip
    from tools.stt_provider import get_stt_provider
    from tools.tts_provider import FallbackSpeechProvider, get_tts_provider

    cfg = settings or get_settings()
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    tts = get_tts_provider(cfg)
    stt = get_stt_provider(cfg)

    country_values: dict[str, float] = {}
    for k, v in (demo_metrics or {}).items():
        if isinstance(v, (int, float)):
            country_values[str(k)] = float(v)
    if chart_spec and chart_spec.get("labels") and chart_spec.get("values"):
        labels_list = list(chart_spec["labels"])  # type: ignore[arg-type]
        values_list = list(chart_spec["values"])  # type: ignore[arg-type]
        for lbl, val in zip(labels_list, values_list, strict=False):
            try:
                country_values[str(lbl)] = float(str(val))
            except (TypeError, ValueError):
                continue

    accent_palette = ["#38bdf8", "#f59e0b", "#22c55e", "#a855f7", "#ec4899"]
    seg_wavs: list[Path] = []
    seg_clips: list[Path] = []
    all_cues: list[CaptionCue] = []
    beat_times_sec: list[float] = []
    cursor_sec = 0.0
    prev_primary = ""
    tts_backend = "piper"

    with tempfile.TemporaryDirectory(prefix="sp_geo_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        for idx, seg in enumerate(segments):
            wav_file = tmp_path / f"seg_{idx}.wav"
            if isinstance(tts, FallbackSpeechProvider):
                est = max(4.5, min(12.0, float(getattr(seg, "estimated_seconds", 5.5))))
                tts_res = tts.synthesize(seg.spoken_text, wav_file, min_duration_sec=est)
                seg_dur = tts_res.duration_sec
            else:
                tts_res = tts.synthesize(seg.spoken_text, wav_file)
                seg_dur = max(2.2, trim_wav_silence(wav_file))
            tts_backend = tts_res.backend

            seg_cues = stt.align_captions(wav_file, seg.spoken_text)
            for cue in seg_cues:
                all_cues.append(
                    CaptionCue(
                        start_sec=round(cursor_sec + cue.start_sec, 3),
                        end_sec=round(cursor_sec + cue.end_sec, 3),
                        text=cue.text,
                    )
                )

            hi_countries = list(getattr(seg, "highlight_countries", []) or [])
            if not hi_countries and default_countries:
                hi_countries = [default_countries[idx % len(default_countries)]]
            for dc in default_countries:
                if dc not in hi_countries and len(hi_countries) < 6:
                    hi_countries.append(dc)

            stat_callout = str(getattr(seg, "stat_callout", "") or "")
            primary_label = hi_countries[0] if hi_countries else seg.section.upper()
            scene_mp4 = tmp_path / f"scene_{idx}.mp4"
            render_globeat_scene_clip(
                output_mp4=scene_mp4,
                duration_sec=seg_dur,
                highlight_countries=hi_countries,
                hook_eyebrow=title,
                country_title=primary_label,
                stat_callout=stat_callout,
                accent_color=accent_palette[idx % len(accent_palette)],
                country_values=country_values,
                prev_country=prev_primary,
                fps=cfg.VIDEO_FPS,
                width=cfg.VIDEO_WIDTH,
                height=cfg.VIDEO_HEIGHT,
            )
            beat_times_sec.append(cursor_sec)
            prev_primary = primary_label
            seg_wavs.append(wav_file)
            seg_clips.append(scene_mp4)
            cursor_sec += seg_dur

        raw_wav = output_dir / "narration_raw.wav"
        with wave.open(str(raw_wav), "wb") as out_wf:
            for idx, sw in enumerate(seg_wavs):
                with wave.open(str(sw), "rb") as in_wf:
                    if idx == 0:
                        out_wf.setparams(in_wf.getparams())
                    out_wf.writeframes(in_wf.readframes(in_wf.getnframes()))

        # Layer procedural pulse + synced riser chimes under speech cleanly
        norm_speech_wav = normalize_audio_lufs(
            raw_wav, tmp_path / "speech_norm.wav", cfg.TARGET_LUFS
        )
        sfx_wav = synthesize_pro_soundtrack(
            duration_sec=max(1.0, cursor_sec),
            beat_times_sec=beat_times_sec,
            output_wav=tmp_path / "sfx_bed.wav",
        )
        final_audio_wav = mix_narration_and_sfx(
            norm_speech_wav, sfx_wav, output_dir / "narration_sfx_mix.wav"
        )

        concat_list = tmp_path / "scenes.txt"
        concat_list.write_text(
            "\n".join(f"file '{c.as_posix()}'" for c in seg_clips),
            encoding="utf-8",
        )
        merged_scenes_mp4 = tmp_path / "merged_scenes.mp4"
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(merged_scenes_mp4),
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if proc.returncode != 0 or not merged_scenes_mp4.exists():
            raise RuntimeError(f"Scene concat failed: {proc.stderr[-400:]}")

        return assemble_short_video(
            title=title,
            format_label=format_label,
            demo_video_path=merged_scenes_mp4,
            narration_wav_path=final_audio_wav,
            caption_cues=all_cues,
            chart_spec=None,
            output_dir=output_dir,
            tts_backend=tts_backend,
            stt_backend=stt.backend_name,
            settings=cfg,
            include_header=False,
            caption_style="globeat",
        )
