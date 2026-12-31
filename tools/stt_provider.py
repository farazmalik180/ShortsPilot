"""Free speech-to-text caption timing provider (faster-whisper + forced-alignment fallback)."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import structlog

from models.config import Settings, get_settings
from models.schemas import CaptionCue

logger = structlog.get_logger(__name__)


class STTProvider(Protocol):
    """Swappable STT caption-timing interface."""

    backend_name: str

    def align_captions(self, audio_path: Path, transcript: str) -> list[CaptionCue]:
        """Produce timed CaptionCue list from audio and reference transcript."""
        ...


class FasterWhisperSTTProvider:
    """Local faster-whisper STT aligner (runs free on CPU/GPU when installed)."""

    backend_name = "faster_whisper"

    def __init__(self) -> None:
        self._model: Any = None

    def is_available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _load_wav_16k(self, audio_path: Path) -> np.ndarray:
        with wave.open(str(audio_path), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            raw = wf.readframes(wf.getnframes())
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            pcm = pcm.reshape(-1, channels).mean(axis=1)
        if rate != 16000 and len(pcm) > 0:
            new_len = max(1, int(round(len(pcm) * 16000.0 / float(rate))))
            pcm = np.interp(
                np.linspace(0.0, 1.0, new_len, endpoint=False),
                np.linspace(0.0, 1.0, len(pcm), endpoint=False),
                pcm,
            ).astype(np.float32)
        return pcm

    def align_captions(self, audio_path: Path, transcript: str) -> list[CaptionCue]:
        try:
            from faster_whisper import WhisperModel

            if self._model is None:
                self._model = WhisperModel("tiny", device="cpu", compute_type="int8")
            audio_16k = self._load_wav_16k(audio_path)
            segments, _ = self._model.transcribe(audio_16k, word_timestamps=True)
            detected_words = [w for seg in segments for w in (seg.words or [])]
            ref_words = [w.strip() for w in transcript.split() if w.strip()]
            cues: list[CaptionCue] = []
            if detected_words and ref_words:
                speech_start = float(detected_words[0].start)
                speech_end = max(float(detected_words[-1].end), speech_start + 0.5)
                groups = [" ".join(ref_words[i : i + 4]) for i in range(0, len(ref_words), 4)]
                weights = [max(3, len(g)) for g in groups]
                total_w = float(sum(weights))
                cursor = speech_start
                span_total = speech_end - speech_start
                for group, w in zip(groups, weights, strict=True):
                    end = min(speech_end, cursor + (w / total_w) * span_total)
                    cues.append(
                        CaptionCue(
                            start_sec=round(cursor, 3),
                            end_sec=round(max(end, cursor + 0.25), 3),
                            text=group[:120],
                        )
                    )
                    cursor = end
            return cues or ProportionalAlignmentSTT().align_captions(audio_path, transcript)
        except Exception as exc:  # noqa: BLE001
            logger.warning("faster_whisper_fallback", error=type(exc).__name__)
            return ProportionalAlignmentSTT().align_captions(audio_path, transcript)


class ProportionalAlignmentSTT:
    """Deterministic syllable-weighted caption aligner bound to exact WAV duration."""

    backend_name = "proportional_alignment"

    def align_captions(self, audio_path: Path, transcript: str) -> list[CaptionCue]:
        with wave.open(str(audio_path), "rb") as wf:
            duration = wf.getnframes() / float(wf.getframerate())

        words = [w.strip() for w in transcript.split() if w.strip()]
        if not words:
            return [CaptionCue(start_sec=0.0, end_sec=max(1.0, duration), text="ShortsPilot")]

        # Group into 4-word Shorts captions for punchy readability
        groups = [" ".join(words[i : i + 4]) for i in range(0, len(words), 4)]
        weights = [max(3, sum(len(w) for w in g.split())) for g in groups]
        total_weight = float(sum(weights))

        cues: list[CaptionCue] = []
        cursor = 0.0
        for group, weight in zip(groups, weights, strict=True):
            span = (weight / total_weight) * duration
            end = min(duration, cursor + span)
            cues.append(
                CaptionCue(
                    start_sec=round(cursor, 3),
                    end_sec=round(max(end, cursor + 0.2), 3),
                    text=group[:120],
                )
            )
            cursor = end
        return cues


def get_stt_provider(settings: Settings | None = None) -> STTProvider:
    """Return configured STT provider, falling back cleanly when faster-whisper isn't installed."""
    cfg = settings or get_settings()
    if cfg.STT_PROVIDER == "faster_whisper":
        fw = FasterWhisperSTTProvider()
        if fw.is_available():
            return fw
    return ProportionalAlignmentSTT()
