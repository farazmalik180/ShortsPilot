"""Integration & e2e dry-run tests for Phase 5: 10 CrewAI agents + ShortsPilotFlow."""

from __future__ import annotations

from pathlib import Path

from agents.analyst import build_analyst_agent
from agents.compliance_gate import build_compliance_gate_agent, run_compliance_gate
from agents.demo_engineer import build_demo_engineer_agent
from agents.fact_checker import build_fact_checker_agent, run_fact_checker
from agents.metadata_specialist import build_metadata_specialist_agent
from agents.publisher import build_publisher_agent
from agents.research_agent import build_research_agent
from agents.script_writer import build_script_writer_agent
from agents.topic_strategist import build_topic_strategist_agent
from agents.video_producer import build_video_producer_agent
from flows.daily_pipeline import ShortsPilotFlow
from models.config import RunMode, Settings
from models.db import (
    AuditLogRecord,
    GateResultRecord,
    UploadRecord,
    create_db_engine,
    get_session,
    init_db,
)
from models.schemas import (
    ClaimLink,
    ContentFormat,
    DemoSpec,
    MetadataPackage,
    ResearchCandidate,
    ResearchOutput,
    ScriptDraft,
    ScriptSegment,
    TopicSelection,
    VideoProductionResult,
)
from tools.safety import CircuitBreakerManager


def test_all_10_crewai_agents_instantiate_with_roles_and_tools() -> None:
    s = Settings()
    builders = [
        build_research_agent,
        build_topic_strategist_agent,
        build_demo_engineer_agent,
        build_script_writer_agent,
        build_fact_checker_agent,
        build_video_producer_agent,
        build_metadata_specialist_agent,
        build_compliance_gate_agent,
        build_publisher_agent,
        build_analyst_agent,
    ]
    agents = [b(s) for b in builders]
    assert len(agents) == 10
    roles = {a.role for a in agents}
    assert len(roles) == 10
    for agent in agents:
        assert agent.goal
        assert agent.backstory
        assert len(agent.tools) >= 1


def test_fact_checker_and_gate_block_fabricated_claims(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    s = Settings(DATABASE_URL=f"sqlite:///{tmp_path / 'gate.db'}", VIDEO_FPS=15)
    research = ResearchOutput(
        candidates=[
            ResearchCandidate(
                title="Countries Where Everyone Lives on One Side",
                source_name="wikipedia",
                source_url="https://en.wikipedia.org/wiki/Population_density",
                published_at="2026-12-28",
                summary="Nile Valley and Balochistan concentration.",
                key_facts=["Egypt concentrates 95 percent along the Nile."],
                category="demographics",
            )
        ],
        sources_checked=["wikipedia"],
        retrieved_at=datetime.now(UTC),
    )
    topic = TopicSelection(
        chosen_title="Countries Where Everyone Lives on One Side",
        chosen_format=ContentFormat.MAP_MYSTERY,
        angle="Testing demographic concentration.",
        source_urls=["https://en.wikipedia.org/wiki/Population_density"],
        max_historical_similarity=0.1,
        dedup_passed=True,
    )
    demo = DemoSpec(
        demo_name="demo",
        python_code="import json\nprint('ok verified')\n",
        exit_code=0,
        stdout_excerpt="ok",
        metrics={"Verified": 1},
        duration_sec=0.1,
        verified=True,
    )
    bad_script = ScriptDraft(
        title_working="Shocking Geography Hack",
        segments=[
            ScriptSegment(
                section="hook",
                spoken_text="This country is 999% empty!",
                visual_cue="visual cue",
                estimated_seconds=10.0,
            ),
            ScriptSegment(
                section="insight",
                spoken_text="Geography shapes cities.",
                visual_cue="visual cue",
                estimated_seconds=10.0,
            ),
            ScriptSegment(
                section="cta",
                spoken_text="Follow for more.",
                visual_cue="visual cue",
                estimated_seconds=10.0,
            ),
        ],
        full_narration="This country is 999% empty! You won't believe this secret hack.",
        claims=[
            ClaimLink(
                claim_text="Population is 999% concentrated in benchmarks.",
                evidence_type="source_url",
                source_url="https://en.wikipedia.org/wiki/Population_density",
            )
        ],
        total_estimated_seconds=30.0,
    )
    fc = run_fact_checker(bad_script, demo, research)
    assert fc.all_claims_verified is False
    assert fc.accuracy_score == 0.0

    video = VideoProductionResult(
        video_path=str(tmp_path / "v.mp4"),
        audio_path=str(tmp_path / "a.wav"),
        duration_sec=32.0,
        width=1080,
        height=1920,
        fps=30.0,
        integrated_lufs=-14.0,
        caption_sync_score=0.95,
        tts_backend="fallback",
        stt_backend="fallback",
    )
    meta = MetadataPackage(
        title="You won't believe this CrewAI hack",
        description="No source links included in this test metadata.",
        tags=["ai", "agents", "shorts"],
        contains_synthetic_media=False,
        is_clickbait_free=False,
    )
    gate = run_compliance_gate(
        topic=topic,
        demo=demo,
        script=bad_script,
        fact_check=fc,
        video=video,
        metadata=meta,
        research=research,
        settings=s,
    )
    assert gate.passed is False
    assert gate.policy_risk_score > s.GATE_MAX_POLICY_RISK


def test_e2e_crewai_flow_dry_run_and_kill_switch(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'e2e.db'}"
    s = Settings(
        DATABASE_URL=db_url,
        OUTPUT_DIR=tmp_path / "outputs",
        CACHE_DIR=tmp_path / "cache",
        SANITIZED_SUMMARY_PATH=tmp_path / "summary.json",
        MODE=RunMode.DRY_RUN,
        VIDEO_FPS=15,
        TTS_PROVIDER="fallback",
        STT_PROVIDER="fallback",
        GROQ_API_KEY=None,
    )
    s.ensure_directories()

    flow = ShortsPilotFlow(settings=s, allow_network=False)
    flow.kickoff()
    state = flow.state

    assert state.blocked_reason == ""
    assert state.demo is not None and state.demo.verified is True
    assert state.fact_check is not None and state.fact_check.all_claims_verified is True
    assert state.gate is not None and state.gate.passed is True
    assert state.publish is not None and state.publish.action == "dry_run"
    assert state.video is not None and Path(state.video.video_path).exists()

    engine = init_db(create_db_engine(db_url))
    with get_session(engine) as session:
        assert session.query(UploadRecord).count() == 1
        assert session.query(GateResultRecord).count() >= 1
        assert session.query(AuditLogRecord).count() >= 5

        # Trip global kill switch and verify next flow run halts immediately
        CircuitBreakerManager(session).trip("global_kill_switch", "maintenance test")

    halted_flow = ShortsPilotFlow(settings=s, allow_network=False)
    halted_flow.kickoff()
    assert "global_kill_switch" in halted_flow.state.blocked_reason
    assert halted_flow.state.publish is None


def test_custom_topic_prompt_shapes_selection(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'prompt.db'}"
    s = Settings(
        DATABASE_URL=db_url,
        OUTPUT_DIR=tmp_path / "outputs",
        CACHE_DIR=tmp_path / "cache",
        SANITIZED_SUMMARY_PATH=tmp_path / "summary.json",
        MODE=RunMode.DRY_RUN,
        VIDEO_FPS=15,
        TTS_PROVIDER="fallback",
        STT_PROVIDER="fallback",
        GROQ_API_KEY=None,
    )
    s.ensure_directories()
    flow = ShortsPilotFlow(
        settings=s,
        allow_network=False,
        topic_prompt="Why Nobody Lives in Northern Canada",
    )
    flow.kickoff()
    assert flow.state.topic is not None
    assert "Northern Canada" in flow.state.topic.chosen_title
    assert flow.state.gate is not None and flow.state.gate.passed is True
