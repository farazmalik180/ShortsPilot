"""Swappable free/open-source Text-to-Speech interface (Piper TTS + deterministic fallback)."""

from __future__ import annotations

import math
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from models.config import Settings, get_settings


@dataclass
class TTSResult:
    """Generated audio file metadata."""

    audio_path: Path
    duration_sec: float
    backend: str


class TTSProvider(Protocol):
    """Swappable TTS interface."""

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        """Synthesize spoken narration into a WAV file."""
        ...


class PiperTTSProvider:
    """Open-source Piper TTS CLI/library provider."""

    def __init__(self, model_path: str) -> None:
        self.model_path = model_path

    def is_available(self) -> bool:
        return (
            bool(self.model_path)
            and Path(self.model_path).exists()
            and shutil.which("piper") is not None
        )

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        if not self.is_available():
            raise RuntimeError("Piper binary or voice model not available")
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            ["piper", "--model", self.model_path, "--output_file", str(output_wav)],
            input=text,
            text=True,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not output_wav.exists():
            raise RuntimeError(f"Piper TTS failed: {proc.stderr[:300]}")
        with wave.open(str(output_wav), "rb") as wf:
            duration = wf.getnframes() / float(wf.getframerate())
        return TTSResult(audio_path=output_wav, duration_sec=round(duration, 3), backend="piper")


class FallbackSpeechProvider:
    """Deterministic offline speech-cadence WAV generator for CI/dev without Piper ONNX models."""

    def __init__(self, sample_rate: int = 22050, words_per_minute: float = 150.0) -> None:
        self.sample_rate = sample_rate
        self.words_per_minute = words_per_minute

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        words = [w for w in text.split() if w.strip()]
        duration = max(25.0, min(56.0, (len(words) / self.words_per_minute) * 60.0))
        total_samples = int(duration * self.sample_rate)

        # Vectorized gentle speech-cadence WAV synthesis (<50ms for 30s audio)
        t = np.arange(total_samples, dtype=np.float64) / self.sample_rate
        word_samples = max(1, total_samples // max(1, len(words)))
        word_pos = (np.arange(total_samples) % word_samples) / float(word_samples)
        env = np.where(word_pos < 0.85, np.sin(math.pi * np.minimum(1.0, word_pos / 0.85)), 0.05)
        f0 = 155.0 + 25.0 * np.sin(2.0 * math.pi * 1.3 * t)
        val = (
            0.55 * np.sin(2.0 * math.pi * f0 * t)
            + 0.25 * np.sin(2.0 * math.pi * (2.0 * f0) * t)
            + 0.12 * np.sin(2.0 * math.pi * (3.0 * f0) * t)
        )
        pcm = np.clip(env * val * 7000.0, -32767, 32767).astype("<i2")

        with wave.open(str(output_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm.tobytes())

        return TTSResult(
            audio_path=output_wav,
            duration_sec=round(duration, 3),
            backend="deterministic_fallback",
        )


def get_tts_provider(settings: Settings | None = None) -> TTSProvider:
    """Return configured TTS provider, falling back cleanly if Piper assets are absent."""
    cfg = settings or get_settings()
    if cfg.TTS_PROVIDER == "piper":
        piper = PiperTTSProvider(cfg.PIPER_MODEL_PATH)
        if piper.is_available():
            return piper
    return FallbackSpeechProvider()
