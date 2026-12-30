"""Free speech-to-text caption timing provider (faster-whisper + forced-alignment fallback)."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Protocol

from models.config import Settings, get_settings
from models.schemas import CaptionCue


class STTProvider(Protocol):
    """Swappable STT caption-timing interface."""

    backend_name: str

    def align_captions(self, audio_path: Path, transcript: str) -> list[CaptionCue]:
        """Produce timed CaptionCue list from audio and reference transcript."""
        ...


class FasterWhisperSTTProvider:
    """Local faster-whisper STT aligner (runs free on CPU/GPU when installed)."""

    backend_name = "faster_whisper"

    def is_available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def align_captions(self, audio_path: Path, transcript: str) -> list[CaptionCue]:
        from faster_whisper import WhisperModel

        model = WhisperModel("tiny", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(audio_path), word_timestamps=True)
        cues: list[CaptionCue] = []
        for seg in segments:
            words = seg.words or []
            if not words:
                text = seg.text.strip()
                if text:
                    cues.append(
                        CaptionCue(
                            start_sec=seg.start,
                            end_sec=max(seg.end, seg.start + 0.3),
                            text=text[:120],
                        )
                    )
                continue
            for i in range(0, len(words), 4):
                chunk = words[i : i + 4]
                text = " ".join(w.word.strip() for w in chunk).strip()
                if text:
                    cues.append(
                        CaptionCue(
                            start_sec=round(float(chunk[0].start), 3),
                            end_sec=round(
                                max(float(chunk[-1].end), float(chunk[0].start) + 0.25), 3
                            ),
                            text=text[:120],
                        )
                    )
        return cues or ProportionalAlignmentSTT().align_captions(audio_path, transcript)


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
