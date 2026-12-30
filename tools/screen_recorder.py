"""Real terminal demo screen-recording renderer (9:16 vertical MP4 from actual execution)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

from models.schemas import DemoSpec


def _load_mono_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_lines(text: str, max_chars: int = 56, max_lines: int = 18) -> list[str]:
    out: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            out.append("")
            continue
        while len(line) > max_chars:
            out.append(line[:max_chars])
            line = line[max_chars:]
        out.append(line)
    return out[:max_lines]


def render_demo_screen_recording(
    demo: DemoSpec,
    output_mp4: Path,
    target_duration_sec: float = 12.0,
    fps: int = 15,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """Render a vertical 9:16 screen-recording clip showing real code + real sandbox stdout."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

    code_lines = _wrap_lines(demo.python_code, max_chars=54, max_lines=16)
    stdout_lines = _wrap_lines(demo.stdout_excerpt or "(no output)", max_chars=54, max_lines=16)

    font_title = _load_mono_font(30)
    font_body = _load_mono_font(24)
    font_badge = _load_mono_font(22)

    total_frames = max(int(target_duration_sec * fps), 30)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{width}x{height}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-vcodec",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "ultrafast",
        str(output_mp4),
    ]

    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    assert proc.stdin is not None

    try:
        for frame_idx in range(total_frames):
            progress = (frame_idx + 1) / total_frames
            img = Image.new("RGB", (width, height), (11, 15, 25))
            draw = ImageDraw.Draw(img)

            # Top sandbox banner
            draw.rounded_rectangle([40, 175, width - 40, 245], radius=16, fill=(24, 34, 56))
            draw.text(
                (70, 194),
                f"LIVE SANDBOX: {demo.demo_name[:34]}",
                fill=(125, 211, 252),
                font=font_title,
            )

            # Code editor window
            draw.rounded_rectangle(
                [40, 265, width - 40, 725],
                radius=20,
                fill=(17, 24, 39),
                outline=(51, 65, 85),
                width=2,
            )
            draw.ellipse([70, 290, 88, 308], fill=(239, 68, 68))
            draw.ellipse([100, 290, 118, 308], fill=(245, 158, 11))
            draw.ellipse([130, 290, 148, 308], fill=(34, 197, 94))
            draw.text((170, 287), "demo_script.py", fill=(148, 163, 184), font=font_badge)

            visible_code = max(1, int(len(code_lines) * min(1.0, progress * 2.5)))
            y = 335
            for line in code_lines[:visible_code]:
                if y > 690:
                    break
                draw.text((70, y), line, fill=(226, 232, 240), font=font_body)
                y += 27

            # Terminal output window (non-overlapping above chart zone at y=1150)
            draw.rounded_rectangle(
                [40, 745, width - 40, 1125],
                radius=20,
                fill=(9, 13, 22),
                outline=(34, 197, 94) if demo.verified else (239, 68, 68),
                width=2,
            )
            status_text = (
                f"EXIT 0 | {demo.duration_sec:.2f}s | VERIFIED"
                if demo.verified
                else f"EXIT {demo.exit_code}"
            )
            draw.text(
                (70, 770),
                f"$ python demo_script.py   [{status_text}]",
                fill=(74, 222, 128),
                font=font_badge,
            )

            out_progress = max(0.0, (progress - 0.15) / 0.85)
            visible_out = max(1, int(len(stdout_lines) * min(1.0, out_progress)))
            y = 815
            for line in stdout_lines[:visible_out]:
                if y > 1085:
                    break
                draw.text((70, y), line, fill=(167, 243, 208), font=font_body)
                y += 28

            if frame_idx % 8 < 4:
                draw.rectangle([70, min(y + 4, 1090), 86, min(y + 24, 1110)], fill=(74, 222, 128))

            proc.stdin.write(img.tobytes())
    finally:
        proc.stdin.close()
        stderr_data = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg screen recording failed (exit {rc}): {stderr_data[:500]}")

    return output_mp4
