"""3D satellite-Earth country extrusion & flag-patterned infographic engine (@GlobeatMaps style)."""

from __future__ import annotations

import json
import math
import re
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

_ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"
_GEOJSON_PATH = _ASSETS_DIR / "world_countries.geojson"
_EARTH_TEX_PATH = _ASSETS_DIR / "earth_bluemarble.jpg"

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

# Authentic flag specs:
# (style, [colors]) where style in {"h", "v", "disc", "cross", "canton_stars", "pak"}
_FLAG_SPECS: dict[str, tuple[str, list[str]]] = {
    "Italy": ("v", ["#009246", "#F8FAFC", "#CE2B37"]),
    "France": ("v", ["#0055A4", "#F8FAFC", "#EF4135"]),
    "Germany": ("h", ["#111827", "#DD0000", "#FFCE00"]),
    "Poland": ("h", ["#F8FAFC", "#DC143C"]),
    "Switzerland": ("cross", ["#DA291C", "#F8FAFC"]),
    "United States of America": ("canton_stars", ["#B22234", "#F8FAFC", "#3C3B6E"]),
    "United Kingdom": ("cross", ["#012169", "#C8102E"]),
    "Canada": ("v", ["#FF0000", "#F8FAFC", "#FF0000"]),
    "Australia": ("canton_stars", ["#00008B", "#F8FAFC", "#FF0000"]),
    "Pakistan": ("pak", ["#F8FAFC", "#01411C"]),
    "Egypt": ("h", ["#CE1126", "#F8FAFC", "#111827"]),
    "Paraguay": ("h", ["#D52B1E", "#F8FAFC", "#0038A8"]),
    "China": ("canton_stars", ["#DE2910", "#DE2910", "#FFDE00"]),
    "India": ("h", ["#FF9933", "#F8FAFC", "#138808"]),
    "Japan": ("disc", ["#F8FAFC", "#BC002D"]),
    "Brazil": ("disc", ["#009C3B", "#FFDF00"]),
    "Russia": ("h", ["#F8FAFC", "#0039A6", "#D52B1E"]),
    "Spain": ("h", ["#AA151B", "#F1BF00", "#F1BF00", "#AA151B"]),
    "Turkey": ("disc", ["#E30A17", "#F8FAFC"]),
    "Mexico": ("v", ["#006847", "#F8FAFC", "#CE1126"]),
    "South Korea": ("disc", ["#F8FAFC", "#0047A0"]),
    "Saudi Arabia": ("h", ["#006C35", "#006C35"]),
    "United Arab Emirates": ("h", ["#00732F", "#F8FAFC", "#111827"]),
    "South Africa": ("h", ["#E03C31", "#007749", "#001489"]),
    "Bolivia": ("h", ["#D52B1E", "#F9E300", "#007934"]),
    "Netherlands": ("h", ["#AE1C28", "#F8FAFC", "#21468B"]),
    "Norway": ("cross", ["#BA0C2F", "#00205B"]),
    "Sweden": ("cross", ["#006AA7", "#FECC02"]),
    "Ukraine": ("h", ["#005BBB", "#FFD500"]),
    "Nigeria": ("v", ["#008751", "#F8FAFC", "#008751"]),
    "Argentina": ("h", ["#74ACDF", "#F8FAFC", "#74ACDF"]),
    "Indonesia": ("h", ["#CE1126", "#F8FAFC"]),
    "Niger": ("h", ["#E05206", "#F8FAFC", "#0DB02B"]),
}

_PERSP_K = 0.36


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _darken(rgb: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(rgb[0] * factor))),
        max(0, min(255, int(rgb[1] * factor))),
        max(0, min(255, int(rgb[2] * factor))),
    )


def _flag_for_country(name: str, fallback_accent: str = "#38bdf8") -> tuple[str, list[str]]:
    if name in _FLAG_SPECS:
        return _FLAG_SPECS[name]
    lower = name.lower()
    for key, spec in _FLAG_SPECS.items():
        if key.lower() == lower or _COUNTRY_ALIASES.get(lower, "").lower() == key.lower():
            return spec
    return ("h", [fallback_accent, "#F8FAFC", fallback_accent])


@lru_cache(maxsize=8)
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


def _ring_area(ring: list[tuple[float, float]]) -> float:
    if len(ring) < 3:
        return 0.0
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


@lru_cache(maxsize=1)
def _load_world_features() -> list[dict[str, Any]]:
    if not _GEOJSON_PATH.exists():
        return []
    raw = json.loads(_GEOJSON_PATH.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for feat in raw.get("features", []):
        props = feat.get("properties", {})
        name = str(props.get("name") or "")
        if name.lower() == "antarctica":
            continue
        rings = _iter_rings(feat.get("geometry", {}))
        if not rings:
            continue
        slim_rings: list[list[tuple[float, float]]] = []
        for ring in rings:
            step = 1 if len(ring) <= 80 else max(1, len(ring) // 70)
            reduced = ring[::step]
            if reduced[-1] != ring[-1]:
                reduced.append(ring[-1])
            if len(reduced) >= 3:
                slim_rings.append(reduced)
        if not slim_rings:
            continue
        main_ring = max(slim_rings, key=_ring_area)
        mxs = [p[0] for p in main_ring]
        mys = [p[1] for p in main_ring]
        out.append(
            {
                "name": name,
                "iso_a3": str(props.get("iso_a3") or ""),
                "rings": slim_rings,
                "cx": (min(mxs) + max(mxs)) * 0.5,
                "cy": (min(mys) + max(mys)) * 0.5,
                "span_x": max(3.0, max(mxs) - min(mxs)),
                "span_y": max(3.0, max(mys) - min(mys)),
            }
        )
    return out


@lru_cache(maxsize=1)
def _load_earth_texture() -> np.ndarray | None:
    if not _EARTH_TEX_PATH.exists():
        return None
    with Image.open(_EARTH_TEX_PATH) as img:
        return np.asarray(img.convert("RGB"), dtype=np.uint8)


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


def _match_single(feature: dict[str, Any], target: str) -> bool:
    tl = target.lower().strip()
    if not tl:
        return False
    name = str(feature.get("name") or "").lower()
    iso = str(feature.get("iso_a3") or "").lower()
    alias = _COUNTRY_ALIASES.get(tl, tl).lower()
    return tl == iso or tl == name or alias == name or (len(tl) >= 4 and tl in name)


def _canonical_match(feature: dict[str, Any], targets: list[str]) -> str | None:
    for t in targets:
        if _match_single(feature, t):
            return t
    return None


def _planet_ellipse_box(width: int, height: int) -> tuple[int, int, int, int]:
    cx = width * 0.5
    rx = width * 1.15
    top_y = height * 0.34
    ry = height * 0.92
    return (int(cx - rx), int(top_y), int(cx + rx), int(top_y + 2 * ry))


@lru_cache(maxsize=4)
def _space_horizon_backdrop(width: int, height: int) -> Image.Image:
    """Create cached starry space sky + curved Earth horizon ring."""
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    arr[:, :, 0] = (4 + 6 * y).astype(np.uint8)
    arr[:, :, 1] = (9 + 15 * y).astype(np.uint8)
    arr[:, :, 2] = (24 + 40 * y).astype(np.uint8)

    img = Image.fromarray(arr)
    draw = ImageDraw.Draw(img)

    rng = np.random.default_rng(42)
    star_xs = rng.integers(10, width - 10, size=95)
    star_ys = rng.integers(10, int(height * 0.42), size=95)
    for sx, sy in zip(star_xs, star_ys, strict=True):
        rad = int(rng.choice([1, 1, 2]))
        bright = int(rng.integers(155, 245))
        draw.ellipse(
            [int(sx) - rad, int(sy) - rad, int(sx) + rad, int(sy) + rad],
            fill=(bright, bright, 255),
        )

    ebox = _planet_ellipse_box(width, height)
    halo_box = (ebox[0] - 10, ebox[1] - 10, ebox[2] + 10, ebox[3] + 10)
    draw.ellipse(halo_box, fill=(22, 118, 178))
    draw.ellipse(ebox, fill=(10, 38, 76), outline=(72, 202, 255), width=5)
    return img


@lru_cache(maxsize=4)
def _planet_clip_mask(width: int, height: int) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse(_planet_ellipse_box(width, height), fill=255)
    return mask


@lru_cache(maxsize=4)
def _warp_grid(width: int, height: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, int]:
    """Precompute third-res inverse perspective grid for crisp, fast Blue Marble warping."""
    gw = max(140, width // 3)
    gh = max(240, height // 3)
    xs = np.linspace(0.0, float(width - 1), gw, dtype=np.float32)
    ys = np.linspace(0.0, float(height - 1), gh, dtype=np.float32)
    px_g, py_g = np.meshgrid(xs, ys)

    y0 = height * 0.74
    hy = height * 0.25
    t = (y0 - py_g) / hy
    valid = (t < (1.0 / _PERSP_K) - 0.12) & (py_g >= height * 0.335)
    denom_t = np.where(valid, np.maximum(0.14, 1.0 - _PERSP_K * t), 1.0)
    dy_g = np.where(valid, t / denom_t, 0.0)
    scale_g = 1.0 / np.maximum(0.45, 1.0 + _PERSP_K * dy_g)
    return px_g, dy_g, scale_g, gw, gh


def _warp_satellite_earth(
    cx: float,
    cy: float,
    span_lon: float,
    width: int,
    height: int,
) -> Image.Image | None:
    """Warp public-domain NASA Blue Marble texture cleanly onto the tilted globe."""
    tex = _load_earth_texture()
    if tex is None:
        return None
    th, tw, _ = tex.shape
    px_g, dy_g, scale_g, gw, gh = _warp_grid(width, height)
    cos_lat = max(0.38, math.cos(math.radians(max(-60.0, min(60.0, cy)))))
    dx_g = (px_g - width * 0.5) / (width * 0.85 * scale_g)
    lon_g = ((cx + dx_g * max(10.0, span_lon) + 180.0) % 360.0) / 360.0
    lat_g = np.clip(cy + dy_g * max(10.0, span_lon) * cos_lat, -89.5, 89.5)
    u = np.clip((lon_g * (tw - 1)).astype(np.int32), 0, tw - 1)
    v = np.clip(((90.0 - lat_g) / 180.0 * (th - 1)).astype(np.int32), 0, th - 1)

    warped = tex[v, u].astype(np.float32)
    # Atmospheric limb haze near distant horizon (dy_g > 1.0)
    haze = np.clip((dy_g - 0.85) * 0.28, 0.0, 0.55)[:, :, None]
    atm_rgb = np.array([42.0, 125.0, 198.0], dtype=np.float32)
    warped = warped * (1.0 - haze) + atm_rgb * haze
    # Slight cinematic contrast boost for deep Blue Marble richness
    warped = np.clip(warped * 0.94, 0, 255).astype(np.uint8)
    small = Image.fromarray(warped)
    return small.resize((width, height), Image.Resampling.BILINEAR)


def _project_tilted_globe(
    lon: float,
    lat: float,
    cx: float,
    cy: float,
    span_lon: float,
    width: int,
    height: int,
) -> tuple[float, float]:
    """Exact projective forward map matching `_warp_satellite_earth`."""
    dx = (lon - cx) / max(10.0, span_lon)
    cos_lat = max(0.38, math.cos(math.radians(max(-60.0, min(60.0, cy)))))
    dy = (lat - cy) / (max(10.0, span_lon) * cos_lat)
    denom = max(0.45, 1.0 + _PERSP_K * dy)
    scale = 1.0 / denom
    px = width * 0.5 + dx * width * 0.85 * scale
    py = height * 0.74 - dy * height * 0.25 * scale
    return (px, py)


def _paint_flag_pattern(img: Image.Image, flag_spec: tuple[str, list[str]]) -> None:
    w, h = img.size
    style, colors = flag_spec
    rgbs = [_hex_to_rgb(c) for c in colors] or [(56, 189, 248)]
    draw = ImageDraw.Draw(img)

    if style == "v":
        n = len(rgbs)
        sw = w / float(n)
        for i, col in enumerate(rgbs):
            draw.rectangle([int(i * sw), 0, int((i + 1) * sw) + 1, h], fill=col)
    elif style == "pak":
        split = int(w * 0.26)
        draw.rectangle([0, 0, split, h], fill=rgbs[0])
        draw.rectangle([split, 0, w, h], fill=rgbs[1])
        cx, cy = int(split + (w - split) * 0.5), int(h * 0.5)
        r = max(4, min(w - split, h) // 4)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(248, 250, 252))
        draw.ellipse(
            [cx - int(r * 0.65), cy - r, cx + int(r * 1.15), cy + int(r * 0.85)],
            fill=rgbs[1],
        )
    elif style == "disc":
        draw.rectangle([0, 0, w, h], fill=rgbs[0])
        r = max(4, min(w, h) // 4)
        draw.ellipse([w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r], fill=rgbs[1])
    elif style == "cross":
        draw.rectangle([0, 0, w, h], fill=rgbs[0])
        bar = max(4, min(w, h) // 5)
        draw.rectangle([w // 2 - bar, 0, w // 2 + bar, h], fill=rgbs[1])
        draw.rectangle([0, h // 2 - bar, w, h // 2 + bar], fill=rgbs[1])
    elif style == "canton_stars":
        draw.rectangle([0, 0, w, h], fill=rgbs[0])
        if len(rgbs) >= 3 and rgbs[0] != rgbs[1]:
            stripe_h = max(3, h // 7)
            for idx in range(7):
                if idx % 2 == 1:
                    draw.rectangle([0, idx * stripe_h, w, (idx + 1) * stripe_h], fill=rgbs[1])
        cw, ch = int(w * 0.44), int(h * 0.50)
        draw.rectangle([0, 0, cw, ch], fill=rgbs[-1] if rgbs[0] != rgbs[1] else rgbs[0])
        star_col = rgbs[-1] if rgbs[0] == rgbs[1] else (248, 250, 252)
        sr = max(2, min(cw, ch) // 7)
        draw.ellipse([cw // 2 - sr, ch // 2 - sr, cw // 2 + sr, ch // 2 + sr], fill=star_col)
    else:
        n = len(rgbs)
        sh = h / float(n)
        for i, col in enumerate(rgbs):
            draw.rectangle([0, int(i * sh), w, int((i + 1) * sh) + 1], fill=col)


def _draw_flag_top_cap(
    canvas: Image.Image,
    ring_pts_list: list[list[tuple[float, float]]],
    flag_spec: tuple[str, list[str]],
) -> None:
    all_x = [p[0] for pts in ring_pts_list for p in pts]
    all_y = [p[1] for pts in ring_pts_list for p in pts]
    if not all_x:
        return
    min_x = max(0, int(min(all_x)) - 2)
    min_y = max(0, int(min(all_y)) - 2)
    max_x = min(canvas.width, int(max(all_x)) + 3)
    max_y = min(canvas.height, int(max(all_y)) + 3)
    bw = max_x - min_x
    bh = max_y - min_y
    if bw <= 2 or bh <= 2:
        return

    mask = Image.new("L", (bw, bh), 0)
    mdraw = ImageDraw.Draw(mask)
    for pts in ring_pts_list:
        local = [(px - min_x, py - min_y) for px, py in pts]
        if len(local) >= 3:
            mdraw.polygon(local, fill=255)

    flag_img = Image.new("RGB", (bw, bh), (20, 40, 80))
    _paint_flag_pattern(flag_img, flag_spec)
    canvas.paste(flag_img, (min_x, min_y), mask)

    cdraw = ImageDraw.Draw(canvas)
    for pts in ring_pts_list:
        if len(pts) >= 3:
            cdraw.line(pts + [pts[0]], fill=(248, 250, 252), width=3, joint="curve")


def _draw_outlined_text(
    draw: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int],
    *,
    anchor: str = "ma",
    stroke_width: int = 4,
) -> None:
    draw.text(
        pos,
        text,
        font=font,
        fill=fill,
        anchor=anchor,
        stroke_width=stroke_width,
        stroke_fill=(4, 9, 24),
    )


def _interpolate_stat_callout(stat_callout: str, t_rise: float) -> str:
    """Animate numbers smoothly upward from 0 -> target during the 3D tower climb."""
    if not stat_callout or t_rise >= 0.999:
        return stat_callout

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0)
        has_comma = "," in raw
        clean = raw.replace(",", "")
        try:
            target = float(clean)
        except ValueError:
            return raw
        val = target * t_rise
        if "." in clean:
            decs = len(clean.split(".", 1)[1])
            formatted = f"{val:,.{decs}f}" if has_comma else f"{val:.{decs}f}"
            return formatted
        iv = int(round(val))
        return f"{iv:,}" if has_comma else str(iv)

    return re.sub(r"\d[\d,]*(?:\.\d+)?", _repl, stat_callout)


def _resolve_camera_target(
    features: list[dict[str, Any]], target_name: str
) -> tuple[float, float, float]:
    feat = next((f for f in features if _match_single(f, target_name)), None)
    if feat is not None:
        return (
            float(feat["cx"]),
            float(feat["cy"]),
            max(22.0, min(56.0, float(feat["span_x"]) * 1.85)),
        )
    return 12.0, 24.0, 68.0


def render_globeat_frame(
    *,
    highlight_countries: list[str],
    hook_eyebrow: str = "",
    country_title: str = "",
    stat_callout: str = "",
    accent_color: str = "#38bdf8",
    country_values: dict[str, float] | None = None,
    rise_progress: float = 1.0,
    camera_zoom: float = 1.0,
    prev_country: str = "",
    cam_t: float = 1.0,
    width: int = 1080,
    height: int = 1920,
) -> Image.Image:
    """Render a 3D satellite-Earth country extrusion frame in @GlobeatMaps style."""
    sky_backdrop = _space_horizon_backdrop(width, height).copy()
    targets = [c.strip() for c in highlight_countries if c.strip()]
    primary_name = targets[0] if targets else ""
    features = _load_world_features()

    cx1, cy1, span1 = _resolve_camera_target(features, primary_name)
    if prev_country and prev_country.lower() != primary_name.lower() and cam_t < 1.0:
        cx0, cy0, span0 = _resolve_camera_target(features, prev_country)
        # Smooth ease-in-out glide across neighboring nations
        e = cam_t * cam_t * (3.0 - 2.0 * cam_t)
        cx = cx0 + (cx1 - cx0) * e
        cy = cy0 + (cy1 - cy0) * e
        base_span = span0 + (span1 - span0) * e
    else:
        cx, cy, base_span = cx1, cy1, span1

    span_lon = base_span / max(0.85, camera_zoom)

    val_map = {k.lower(): max(1.0, float(v)) for k, v in (country_values or {}).items() if v > 0}
    max_val = max(val_map.values(), default=100.0)
    max_tower_px = height * 0.24

    # Compute rank order (#1..#N) if country_values available
    sorted_ranks = sorted(val_map.items(), key=lambda kv: kv[1], reverse=True)
    rank_lookup = {name: idx + 1 for idx, (name, _) in enumerate(sorted_ranks)}

    projected_items: list[
        tuple[float, dict[str, Any], str | None, list[list[tuple[float, float]]]]
    ] = []
    for feat in features:
        matched_key = _canonical_match(feat, targets)
        proj_rings: list[list[tuple[float, float]]] = []
        y_vals: list[float] = []
        on_screen = False
        for ring in feat["rings"]:
            pts = [
                _project_tilted_globe(lon, lat, cx, cy, span_lon, width, height)
                for lon, lat in ring
            ]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if (
                max(xs) >= -120
                and min(xs) <= width + 120
                and max(ys) >= height * 0.30
                and min(ys) <= height + 260
            ):
                on_screen = True
            proj_rings.append(pts)
            y_vals.extend(ys)
        if not on_screen and not matched_key:
            continue
        sort_y = max(y_vals, default=0.0)
        projected_items.append((sort_y, feat, matched_key, proj_rings))

    projected_items.sort(key=lambda item: item[0])

    # Composite real warped NASA Blue Marble satellite Earth inside curved planet disc
    earth_img = _warp_satellite_earth(cx, cy, span_lon, width, height)
    canvas = sky_backdrop.copy()
    if earth_img is not None:
        canvas.paste(earth_img, (0, 0), _planet_clip_mask(width, height))
        edraw = ImageDraw.Draw(canvas)
        for _, _feat, _, proj_rings in projected_items:
            for pts in proj_rings:
                if len(pts) >= 3:
                    clipped = [(px, max(height * 0.36, py)) for px, py in pts]
                    edraw.line(clipped + [clipped[0]], fill=(140, 185, 205), width=1)
    else:
        land_layer = sky_backdrop.copy()
        ldraw = ImageDraw.Draw(land_layer)
        for _, _feat, _, proj_rings in projected_items:
            for pts in proj_rings:
                if len(pts) >= 3:
                    ldraw.polygon(pts, fill=(32, 74, 52), outline=(62, 110, 84))
        canvas.paste(land_layer, (0, 0), _planet_clip_mask(width, height))

    draw = ImageDraw.Draw(canvas)

    # Render extruded 3D country prisms back-to-front with ground shadow & scale tiers
    for _, feat, matched_key, proj_rings in projected_items:
        feat_name = str(feat["name"])
        feat_nl = feat_name.lower()
        is_primary = bool(primary_name and _match_single(feat, primary_name))

        val: float | None = val_map.get(feat_nl)
        if val is None and matched_key:
            val = val_map.get(matched_key.lower())
        if val is None and not matched_key:
            continue

        if val is not None:
            scale_factor = rise_progress if is_primary else 1.0
            tower_h = max(26.0, max_tower_px * (val / max_val)) * scale_factor
        elif is_primary:
            tower_h = max(height * 0.16, max_tower_px * 0.85) * rise_progress
        else:
            tower_h = max(24.0, max_tower_px * 0.45) * rise_progress

        # Soft ground shadow under tower footprint
        for pts in proj_rings:
            if len(pts) >= 3:
                shadow_pts = [(px + 12, py + 9) for px, py in pts]
                draw.polygon(shadow_pts, fill=(8, 18, 36))

        flag_spec = _flag_for_country(feat_name, fallback_accent=accent_color)
        side_rgbs = [_hex_to_rgb(c) for c in flag_spec[1]] or [(56, 189, 248)]
        sat_rgbs = [c for c in side_rgbs if min(c) < 220] or side_rgbs
        wall_lit = _darken(sat_rgbs[0], 0.58)
        wall_shade = _darken(sat_rgbs[-1], 0.42)

        for pts in proj_rings:
            if len(pts) < 3:
                continue
            ring_xs = [p[0] for p in pts]
            min_rx = min(ring_xs)
            span_rx = max(1.0, max(ring_xs) - min_rx)
            for idx in range(len(pts)):
                x0, y0 = pts[idx]
                x1, y1 = pts[(idx + 1) % len(pts)]
                if abs(x1 - x0) + abs(y1 - y0) < 2.0:
                    continue
                if flag_spec[0] == "v":
                    frac = ((x0 + x1) * 0.5 - min_rx) / span_rx
                    col_i = min(len(side_rgbs) - 1, max(0, int(frac * len(side_rgbs))))
                    base_wall = side_rgbs[col_i]
                    if min(base_wall) >= 220:
                        base_wall = (210, 218, 228)
                    col = _darken(base_wall, 0.58 if x1 >= x0 else 0.42)
                elif flag_spec[0] == "pak":
                    frac = ((x0 + x1) * 0.5 - min_rx) / span_rx
                    base_wall = side_rgbs[0] if frac < 0.22 else side_rgbs[1]
                    if min(base_wall) >= 220:
                        base_wall = (210, 218, 228)
                    col = _darken(base_wall, 0.60 if x1 >= x0 else 0.44)
                else:
                    col = wall_lit if x1 >= x0 else wall_shade
                draw.polygon(
                    [(x0, y0), (x1, y1), (x1, y1 - tower_h), (x0, y0 - tower_h)],
                    fill=col,
                )
                # Subtle horizontal measurement tier ticks every 46px along vertical extrusion
                tier_h = 46.0
                num_tiers = int(tower_h // tier_h)
                for ti in range(1, num_tiers + 1):
                    off_y = ti * tier_h
                    draw.line(
                        [(x0, y0 - off_y), (x1, y1 - off_y)],
                        fill=(12, 22, 42),
                        width=2,
                    )

        top_rings = [[(px, py - tower_h) for px, py in pts] for pts in proj_rings]
        _draw_flag_top_cap(canvas, top_rings, flag_spec)
        draw = ImageDraw.Draw(canvas)

    # Top @GlobeatMaps HUD typography + optional rank badge
    eyebrow_font = _load_font(28)
    title_font = _load_font(68)
    stat_font = _load_font(44)
    rank_font = _load_font(30)

    if hook_eyebrow:
        _draw_outlined_text(
            draw,
            (width * 0.5, height * 0.052),
            hook_eyebrow.upper()[:46],
            eyebrow_font,
            fill=(250, 204, 21),
            stroke_width=3,
        )

    display_country = (country_title or primary_name or "WORLD MAP").upper()[:22]
    primary_feat = next((f for f in features if _match_single(f, primary_name)), None)
    rank_num = rank_lookup.get(primary_name.lower())
    if not rank_num and primary_feat is not None:
        rank_num = rank_lookup.get(str(primary_feat["name"]).lower())

    _draw_outlined_text(
        draw,
        (width * 0.5, height * 0.092),
        display_country,
        title_font,
        fill=(248, 250, 252),
        stroke_width=5,
    )

    if rank_num:
        badge_txt = f"#{rank_num}"
        t_box = draw.textbbox(
            (width * 0.5, height * 0.092), display_country, font=title_font, anchor="ma"
        )
        rx = min(width - 96, int(t_box[2]) + 18)
        ry = int(height * 0.096)
        draw.rounded_rectangle([rx, ry, rx + 72, ry + 44], radius=12, fill=(250, 204, 21))
        draw.text((rx + 36, ry + 22), badge_txt, font=rank_font, fill=(10, 15, 30), anchor="mm")

    if stat_callout:
        callout_txt = stat_callout.upper()[:34]
        flag_spec = _flag_for_country(primary_name or display_country, fallback_accent=accent_color)
        bbox = draw.textbbox((0, 0), callout_txt, font=stat_font)
        tw = bbox[2] - bbox[0]
        flag_w, flag_h = 56, 36
        start_x = int((width - (flag_w + 16 + tw)) * 0.5)
        flag_y = int(height * 0.162)

        mini = Image.new("RGB", (flag_w, flag_h), (20, 40, 80))
        _paint_flag_pattern(mini, flag_spec)
        canvas.paste(mini, (start_x, flag_y))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle(
            [start_x, flag_y, start_x + flag_w, flag_y + flag_h],
            outline=(248, 250, 252),
            width=2,
        )
        _draw_outlined_text(
            draw,
            (start_x + flag_w + 16, flag_y + flag_h * 0.5),
            callout_txt,
            stat_font,
            fill=(250, 204, 21),
            anchor="lm",
            stroke_width=4,
        )

    return canvas


def render_map_scene_png(
    *,
    output_png: Path,
    highlight_countries: list[str],
    headline: str = "",
    stat_callout: str = "",
    accent_color: str = "#38bdf8",
    hook_eyebrow: str = "",
    country_values: dict[str, float] | None = None,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """Render a crisp 9:16 3D extruded country infographic frame to PNG."""
    output_png.parent.mkdir(parents=True, exist_ok=True)
    frame = render_globeat_frame(
        highlight_countries=highlight_countries,
        hook_eyebrow=hook_eyebrow,
        country_title=headline,
        stat_callout=stat_callout,
        accent_color=accent_color,
        country_values=country_values,
        rise_progress=1.0,
        camera_zoom=1.04,
        width=width,
        height=height,
    )
    frame.save(output_png)
    return output_png


def render_globeat_scene_clip(
    *,
    output_mp4: Path,
    duration_sec: float,
    highlight_countries: list[str],
    hook_eyebrow: str = "",
    country_title: str = "",
    stat_callout: str = "",
    accent_color: str = "#38bdf8",
    country_values: dict[str, float] | None = None,
    prev_country: str = "",
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """Render smooth camera fly-over, rising 3D tower, and ticking stat counter into MP4."""
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    total_frames = max(15, int(round(duration_sec * fps)))
    rise_frames = max(8, min(total_frames, int(round(fps * 1.15))))
    fly_frames = max(6, min(total_frames, int(round(fps * 0.72))))

    cmd = [
        ffmpeg_exe,
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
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
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    assert proc.stdin is not None
    last_bytes: bytes | None = None
    try:
        for i in range(total_frames):
            t_rise = min(1.0, (i + 1) / float(rise_frames))
            rise_eased = 1.0 - (1.0 - t_rise) ** 3
            rise = 0.16 + 0.84 * rise_eased
            cam_t = min(1.0, (i + 1) / float(fly_frames))
            zoom = 0.96 + 0.08 * max(rise_eased, cam_t)
            if t_rise >= 1.0 and cam_t >= 1.0 and last_bytes is not None:
                proc.stdin.write(last_bytes)
                continue
            live_stat = _interpolate_stat_callout(stat_callout, rise_eased)
            frame = render_globeat_frame(
                highlight_countries=highlight_countries,
                hook_eyebrow=hook_eyebrow,
                country_title=country_title,
                stat_callout=live_stat,
                accent_color=accent_color,
                country_values=country_values,
                rise_progress=rise,
                camera_zoom=zoom,
                prev_country=prev_country,
                cam_t=cam_t,
                width=width,
                height=height,
            )
            last_bytes = frame.tobytes()
            proc.stdin.write(last_bytes)
        proc.stdin.close()
    except BrokenPipeError:
        pass
    stderr = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
    ret = proc.wait(timeout=90)
    if ret != 0 or not output_mp4.exists():
        raise RuntimeError(f"FFmpeg Globeat 3D clip failed: {stderr[-500:]}")
    return output_mp4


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
    zoom_expr = f"min(1.12,1+0.12*on/{frames})" if zoom_in else f"max(1.0,1.12-0.12*on/{frames})"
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
