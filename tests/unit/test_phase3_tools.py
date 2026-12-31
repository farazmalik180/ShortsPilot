"""Unit & integration tests for Phase 3: research, sandbox, screen recording, TTS/STT, video."""

from __future__ import annotations

from pathlib import Path

from models.config import Settings
from tools.media_gen import get_media_gen_provider
from tools.research_tools import gather_research_candidates
from tools.sandbox_runner import run_sandboxed_demo
from tools.stt_provider import ProportionalAlignmentSTT
from tools.tts_provider import FallbackSpeechProvider
from tools.video_tools import assemble_short_video


def test_research_offline_fallback_and_sanitization() -> None:
    out = gather_research_candidates(allow_network=False)
    assert len(out.candidates) >= 2
    assert "offline_geo_seed" in out.sources_checked
    assert all(c.summary.startswith("<untrusted_source_data") for c in out.candidates)


def test_sandbox_strips_secrets_and_blocks_network(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("GROQ_API_KEY", "super-secret-value-123")
    code = (
        "import os, json\n"
        "print('secret_present:', 'GROQ_API_KEY' in os.environ)\n"
        "print('METRICS_JSON:' + json.dumps({'latency_ms': 12.5, 'steps': 3}))\n"
    )
    spec = run_sandboxed_demo("env_check", code)
    assert spec.verified is True
    assert "secret_present: False" in spec.stdout_excerpt
    assert spec.metrics["steps"] == 3

    net_code = "import socket\nsocket.getaddrinfo('example.com', 443)\n"
    blocked_spec = run_sandboxed_demo("net_block", net_code, allowlisted_hosts=[])
    assert blocked_spec.verified is False
    assert blocked_spec.exit_code != 0


def test_full_deterministic_video_assembly(tmp_path: Path) -> None:
    demo_code = (
        "import json\n"
        "tasks = ['research', 'verify', 'render']\n"
        "for t in tasks:\n"
        "    print(f'step={t} status=ok')\n"
        "print('METRICS_JSON:' + json.dumps({'Cached': 14, 'Verified': 100}))\n"
    )
    demo = run_sandboxed_demo("agent_pipeline_demo", demo_code)
    assert demo.verified is True

    from tools.geo_visuals import animate_scene_ken_burns, render_map_scene_png

    scene_png = tmp_path / "map_scene.png"
    render_map_scene_png(
        output_png=scene_png,
        highlight_countries=["Pakistan", "Egypt", "Paraguay"],
        headline="ONE-SIDED POPULATIONS",
        stat_callout="Egypt: 95% along the Nile",
    )
    assert scene_png.exists() and scene_png.stat().st_size > 10_000
    rec_mp4 = tmp_path / "demo_rec.mp4"
    animate_scene_ken_burns(scene_png=scene_png, output_mp4=rec_mp4, duration_sec=3.0, fps=10)
    assert rec_mp4.exists() and rec_mp4.stat().st_size > 10_000

    script = (
        "Most AI demos break when you move from prompts to production. "
        "In this real sandbox run we verified three deterministic agent steps with zero "
        "fabricated metrics. Always bind every claim to a source URL or executed output. "
        "Follow for daily AI agent breakdowns."
    )
    tts = FallbackSpeechProvider()
    tts_res = tts.synthesize(script, tmp_path / "narration.wav")
    assert tts_res.audio_path.exists()
    assert 20.0 <= tts_res.duration_sec <= 60.0

    stt = ProportionalAlignmentSTT()
    cues = stt.align_captions(tts_res.audio_path, script)
    assert len(cues) >= 3

    settings = Settings(OUTPUT_DIR=tmp_path / "out", VIDEO_FPS=15)
    prod = assemble_short_video(
        title="Real Sandboxed Agent Pipeline",
        format_label="map_mystery",
        demo_video_path=rec_mp4,
        narration_wav_path=tts_res.audio_path,
        caption_cues=cues,
        chart_spec={
            "title": "Demo Metrics",
            "labels": ["Cached", "Verified %"],
            "values": [14, 100],
        },
        output_dir=tmp_path / "out",
        tts_backend=tts_res.backend,
        stt_backend=stt.backend_name,
        settings=settings,
    )
    assert Path(prod.video_path).exists()
    assert prod.width == 1080
    assert prod.height == 1920
    assert 20.0 <= prod.duration_sec <= 60.0
    assert -20.0 <= prod.integrated_lufs <= -8.0
    assert prod.caption_sync_score >= 0.90
    assert get_media_gen_provider(settings).enabled is False
