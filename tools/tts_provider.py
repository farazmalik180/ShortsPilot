"""Swappable free/open-source Text-to-Speech interface (Piper TTS + deterministic fallback)."""

from __future__ import annotations

import math
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import structlog

from models.config import Settings, get_settings

logger = structlog.get_logger(__name__)

_DEFAULT_PIPER_REPO = "rhasspy/piper-voices"
_DEFAULT_PIPER_MODEL = "en/en_US/lessac/medium/en_US-lessac-medium.onnx"
_DEFAULT_PIPER_CONFIG = "en/en_US/lessac/medium/en_US-lessac-medium.onnx.json"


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
    """Open-source Piper TTS Python library provider with auto-cached voice model."""

    def __init__(self, model_path: str = "", cache_dir: Path | None = None) -> None:
        self.model_path = model_path
        self.cache_dir = cache_dir or Path("./data/cache/piper")
        self._voice: object | None = None

    def _resolve_model(self) -> Path | None:
        if self.model_path and Path(self.model_path).exists():
            return Path(self.model_path)
        local_model = self.cache_dir / _DEFAULT_PIPER_MODEL
        local_cfg = self.cache_dir / _DEFAULT_PIPER_CONFIG
        if local_model.exists() and local_cfg.exists():
            return local_model
        try:
            from huggingface_hub import hf_hub_download

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            downloaded_onnx = hf_hub_download(
                repo_id=_DEFAULT_PIPER_REPO,
                filename=_DEFAULT_PIPER_MODEL,
                local_dir=str(self.cache_dir),
            )
            hf_hub_download(
                repo_id=_DEFAULT_PIPER_REPO,
                filename=_DEFAULT_PIPER_CONFIG,
                local_dir=str(self.cache_dir),
            )
            return Path(downloaded_onnx)
        except Exception as exc:  # noqa: BLE001
            logger.warning("piper_model_download_failed", error=type(exc).__name__)
            return None

    def is_available(self) -> bool:
        try:
            from piper_tts import PiperVoice  # noqa: F401
        except ImportError:
            return False
        return self._resolve_model() is not None

    def synthesize(self, text: str, output_wav: Path) -> TTSResult:
        from piper_tts import PiperVoice

        model_file = self._resolve_model()
        if model_file is None:
            raise RuntimeError("Piper voice model not available")
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        if self._voice is None:
            self._voice = PiperVoice.load(str(model_file))
        voice = self._voice
        with wave.open(str(output_wav), "wb") as wf:
            voice.synthesize_wav(text, wf)  # type: ignore[attr-defined]
        with wave.open(str(output_wav), "rb") as wf:
            duration = wf.getnframes() / float(wf.getframerate())
        return TTSResult(audio_path=output_wav, duration_sec=round(duration, 3), backend="piper")


class FallbackSpeechProvider:
    """Deterministic offline speech-cadence WAV generator for CI/dev without network or Piper."""

    def __init__(self, sample_rate: int = 22050, words_per_minute: float = 150.0) -> None:
        self.sample_rate = sample_rate
        self.words_per_minute = words_per_minute

    def synthesize(
        self, text: str, output_wav: Path, *, min_duration_sec: float = 25.0
    ) -> TTSResult:
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        words = [w for w in text.split() if w.strip()]
        duration = max(min_duration_sec, min(56.0, (len(words) / self.words_per_minute) * 60.0))
        total_samples = int(duration * self.sample_rate)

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
    """Return configured TTS provider, falling back cleanly if Piper cannot load."""
    cfg = settings or get_settings()
    if cfg.TTS_PROVIDER == "piper":
        piper = PiperTTSProvider(
            model_path=cfg.PIPER_MODEL_PATH,
            cache_dir=cfg.CACHE_DIR / "piper",
        )
        if piper.is_available():
            return piper
    return FallbackSpeechProvider()
