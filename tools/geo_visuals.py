"""Dark-mode cartography & multi-scene animated 9:16 map generator (Geo Logue style)."""

from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon
from PIL import Image, ImageDraw, ImageFont

matplotlib.use("Agg")

_GEOJSON_PATH = Path(__file__).resolve().parents[1] / "assets" / "world_countries.geojson"

_COUNTRY_ALIASES: dict[str, str] = {
    "usa": "United States of America",
    "us": "United States of America",
    "united states": "United States of America",
    "uk": "United Kingdom",
    "russia": "Russia",
    "uae": "United Arab Emirates",
    "drc": "Dem. Rep. Congo",
    "congo": "Dem. Rep. Congo",
    "south korea": "South Korea",
    "north korea": "North Korea",
}


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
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


@lru_cache(maxsize=1)
def _load_world_features() -> list[dict[str, Any]]:
    if not _GEOJSON_PATH.exists():
        return []
    raw = json.loads(_GEOJSON_PATH.read_text(encoding="utf-8"))
    return list(raw.get("features", []))


def _iter_rings(geometry: dict[str, Any]) -> list[list[tuple[float, float]]]:
    gtype = geometry.get("type", "")
    coords = geometry.get("coordinates", [])
    rings: list[list[tuple[float, float]]] = []
    if gtype == "Polygon":
        for ring in coords:
            rings.append([(float(p[0]), float(p[1])) for p in ring])
    elif gtype == "MultiPolygon":
        for poly in coords:
            for ring in poly:
                rings.append([(float(p[0]), float(p[1])) for p in ring])
    return rings


def _match_country(feature: dict[str, Any], targets: set[str]) -> bool:
    props = feature.get("properties", {})
    name = str(props.get("name") or "").lower()
    iso = str(props.get("iso_a3") or "").lower()
    for t in targets:
        tl = t.lower().strip()
        alias = _COUNTRY_ALIASES.get(tl, tl).lower()
        if tl == iso or tl == name or alias == name or (len(tl) >= 4 and tl in name):
            return True
    return False


def render_map_scene_png(
    *,
    output_png: Path,
    highlight_countries: list[str],
    headline: str = "",
    stat_callout: str = "",
    accent_color: str = "#38bdf8",
    width: int = 1296,
    height: int = 2304,
) -> Path:
    """Render an oversampled 9:16 dark-mode vector map card highlighting target countries."""
    output_png.parent.mkdir(parents=True, exist_ok=True)
    features = _load_world_features()
    targets = {c.strip() for c in highlight_countries if c.strip()}

    fig_w, fig_h = width / 100.0, height / 100.0
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=100)
    fig.patch.set_facecolor("#08101e")
    ax.set_facecolor("#08101e")
    ax.set_axis_off()

    hi_xs: list[float] = []
    hi_ys: list[float] = []

    for feat in features:
        name = str(feat.get("properties", {}).get("name") or "")
        if name.lower() == "antarctica":
            continue
        is_hi = _match_country(feat, targets)
        facecolor = accent_color if is_hi else "#1b283f"
        edgecolor = "#f8fafc" if is_hi else "#2e405e"
        lw = 1.6 if is_hi else 0.5
        zorder = 3 if is_hi else 1

        for ring in _iter_rings(feat.get("geometry", {})):
            if len(ring) < 3:
                continue
            patch = Polygon(
                ring,
                closed=True,
                facecolor=facecolor,
                edgecolor=edgecolor,
                linewidth=lw,
                zorder=zorder,
            )
            ax.add_patch(patch)
            if is_hi:
                for x, y in ring:
                    hi_xs.append(x)
                    hi_ys.append(y)

    if hi_xs and hi_ys:
        min_x, max_x = min(hi_xs), max(hi_xs)
        min_y, max_y = min(hi_ys), max(hi_ys)
        span_x = max(18.0, (max_x - min_x) * 1.9)
        span_y = max(24.0, (max_y - min_y) * 2.2)
        # Keep 9:16 aspect ratio in geographic coordinates
        cx = (min_x + max_x) / 2.0
        cy = (min_y + max_y) / 2.0
        target_ratio = 9.0 / 16.0
        if span_x / span_y < target_ratio:
            span_x = span_y * target_ratio
        else:
            span_y = span_x / target_ratio
        ax.set_xlim(max(-180.0, cx - span_x / 2.0), min(180.0, cx + span_x / 2.0))
        ax.set_ylim(max(-60.0, cy - span_y / 2.0), min(82.0, cy + span_y / 2.0))
    else:
        ax.set_xlim(-170.0, 175.0)
        ax.set_ylim(-55.0, 78.0)

    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    fig.savefig(output_png, facecolor=fig.get_facecolor())
    plt.close(fig)

    # Stamp clean headline / stat badge onto the card using Pillow
    if headline or stat_callout:
        with Image.open(output_png).convert("RGBA") as base:
            draw = ImageDraw.Draw(base)
            font_big = _load_font(46)
            font_stat = _load_font(34)
            if headline:
                draw.rounded_rectangle(
                    [60, 320, width - 60, 445],
                    radius=24,
                    fill=(15, 23, 42, 225),
                    outline=(56, 189, 248, 200),
                    width=3,
                )
                draw.text((96, 355), headline[:34], fill=(248, 250, 252, 255), font=font_big)
            if stat_callout:
                draw.rounded_rectangle(
                    [60, 468, width - 60, 562],
                    radius=20,
                    fill=(30, 41, 59, 220),
                )
                draw.text((96, 496), stat_callout[:46], fill=(125, 211, 252, 255), font=font_stat)
            base.convert("RGB").save(output_png)

    return output_png


def animate_scene_ken_burns(
    *,
    scene_png: Path,
    output_mp4: Path,
    duration_sec: float,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
    zoom_in: bool = True,
) -> Path:
    """Animate a static 9:16 map/chart PNG with smooth Ken Burns zoom using FFmpeg."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    frames = max(int(round(duration_sec * fps)), 15)
    zoom_expr = f"min(1.16,1+0.16*on/{frames})" if zoom_in else f"max(1.0,1.16-0.16*on/{frames})"
    vf = (
        f"zoompan=z='{zoom_expr}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"s={width}x{height}:fps={fps}"
    )
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(scene_png),
        "-vf",
        vf,
        "-t",
        f"{duration_sec:.3f}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        str(output_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    if proc.returncode != 0 or not output_mp4.exists():
        raise RuntimeError(f"FFmpeg Ken Burns animation failed: {proc.stderr[-500:]}")
    return output_mp4
