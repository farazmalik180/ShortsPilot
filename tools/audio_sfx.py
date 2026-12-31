"""Procedural copyright-free sound design: silence trimming, riser SFX, & cinematic pulse."""

from __future__ import annotations

import math
import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
import numpy as np


def trim_wav_silence(wav_path: Path, threshold: int = 380, pad_ms: int = 75) -> float:
    """Trim excess leading/trailing silence from a 16-bit mono PCM WAV in-place."""
    with wave.open(str(wav_path), "rb") as wf:
        params = wf.getparams()
        raw = wf.readframes(wf.getnframes())

    if params.sampwidth != 2 or not raw:
        return params.nframes / float(max(1, params.framerate))

    samples = np.frombuffer(raw, dtype="<i2")
    if params.nchannels > 1:
        mono = np.abs(samples.reshape(-1, params.nchannels)).max(axis=1)
    else:
        mono = np.abs(samples)

    active = np.where(mono > threshold)[0]
    if len(active) == 0:
        return len(mono) / float(params.framerate)

    pad_frames = int(round((pad_ms / 1000.0) * params.framerate))
    start_f = max(0, int(active[0]) - pad_frames)
    end_f = min(len(mono), int(active[-1]) + pad_frames)

    if params.nchannels > 1:
        trimmed = samples.reshape(-1, params.nchannels)[start_f:end_f].reshape(-1)
    else:
        trimmed = samples[start_f:end_f]

    with wave.open(str(wav_path), "wb") as out_wf:
        out_wf.setparams(params)
        out_wf.writeframes(trimmed.tobytes())

    return len(trimmed) / float(params.framerate * max(1, params.nchannels))


def synthesize_pro_soundtrack(
    *,
    duration_sec: float,
    beat_times_sec: list[float],
    output_wav: Path,
    sample_rate: int = 44100,
) -> Path:
    """Synthesize a copyright-free dark sub-bass pulse bed + synced 3D riser/chime SFX."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    n_samples = max(sample_rate, int(round(duration_sec * sample_rate)))
    t = np.arange(n_samples, dtype=np.float64) / float(sample_rate)

    # 1. Subtle warm cinematic sub-bass pulse bed (~120 BPM = 2 beats/sec)
    beat_phase = (t * 2.0) % 1.0
    pulse_env = np.exp(-beat_phase * 5.2) * 0.65 + 0.35
    bed = (
        0.55 * np.sin(2.0 * math.pi * 55.0 * t)
        + 0.30 * np.sin(2.0 * math.pi * 110.0 * t)
        + 0.15 * np.sin(2.0 * math.pi * 164.81 * t)
    ) * (pulse_env * 0.045)

    # Fade in/out smoothly on bed edges
    fade_n = min(n_samples // 6, int(0.45 * sample_rate))
    if fade_n > 0:
        bed[:fade_n] *= np.linspace(0.0, 1.0, fade_n)
        bed[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)

    mix = bed.copy()

    # 2. Clean rising whoosh + bright crystal chime at every 3D country climb
    rng = np.random.default_rng(7)
    whoosh_len = int(0.55 * sample_rate)
    wt = np.arange(whoosh_len, dtype=np.float64) / float(sample_rate)
    # Rising sine sweep + soft airy shimmer
    sweep_freq = 190.0 + 740.0 * (wt / 0.55) ** 1.7
    whoosh_env = np.sin(math.pi * (wt / 0.55)) ** 1.4
    whoosh = (
        0.55 * np.sin(2.0 * math.pi * np.cumsum(sweep_freq) / sample_rate)
        + 0.25 * rng.uniform(-1.0, 1.0, size=whoosh_len)
    ) * (whoosh_env * 0.055)

    chime_len = int(0.48 * sample_rate)
    ct = np.arange(chime_len, dtype=np.float64) / float(sample_rate)
    chime = (
        0.65 * np.sin(2.0 * math.pi * 880.0 * ct) + 0.35 * np.sin(2.0 * math.pi * 1318.5 * ct)
    ) * (np.exp(-ct * 7.5) * 0.065)

    for bt in beat_times_sec:
        start_w = max(0, int(round(bt * sample_rate)))
        end_w = min(n_samples, start_w + whoosh_len)
        if end_w > start_w:
            mix[start_w:end_w] += whoosh[: end_w - start_w]

        start_c = min(n_samples, start_w + int(0.18 * sample_rate))
        end_c = min(n_samples, start_c + chime_len)
        if end_c > start_c:
            mix[start_c:end_c] += chime[: end_c - start_c]

    pcm = np.clip(mix * 32767.0, -32767, 32767).astype("<i2")
    stereo = np.column_stack((pcm, pcm)).reshape(-1)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(stereo.tobytes())
    return output_wav


def mix_narration_and_sfx(narration_norm_wav: Path, sfx_wav: Path, output_wav: Path) -> Path:
    """Mix -14 LUFS narration cleanly over subtle procedural soundtrack bed + SFX."""
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-i",
            str(narration_norm_wav),
            "-i",
            str(sfx_wav),
            "-filter_complex",
            "[0:a]volume=1.0[voice];[1:a]volume=0.85[sfx];"
            "[voice][sfx]amix=inputs=2:duration=first:normalize=0,"
            "loudnorm=I=-14.0:TP=-1.5:LRA=11[out]",
            "-map",
            "[out]",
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
        raise RuntimeError(f"Audio SFX mix failed: {proc.stderr[-400:]}")
    return output_wav
