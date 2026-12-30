"""Optional generative image/video provider interface (disabled by default)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from models.config import Settings, get_settings


class MediaGenProvider(Protocol):
    """Optional media generation interface (off by default)."""

    enabled: bool

    def generate_backdrop(self, prompt: str, output_path: Path) -> Path | None:
        """Generate an optional backdrop asset, or return None when disabled."""
        ...


class NoOpMediaGenProvider:
    """Default disabled media generation provider."""

    enabled: bool = False

    def generate_backdrop(self, prompt: str, output_path: Path) -> Path | None:
        _ = (prompt, output_path)
        return None


def get_media_gen_provider(settings: Settings | None = None) -> MediaGenProvider:
    """Return NoOp provider unless MEDIA_GEN_PROVIDER is explicitly enabled."""
    cfg = settings or get_settings()
    if cfg.MEDIA_GEN_PROVIDER == "none":
        return NoOpMediaGenProvider()
    return NoOpMediaGenProvider()
