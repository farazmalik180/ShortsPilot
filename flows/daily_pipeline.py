"""CrewAI Flow orchestrating the autonomous daily ShortsPilot pipeline."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import structlog
from crewai.flow.flow import Flow, listen, router, start
from pydantic import PrivateAttr
from sqlalchemy.orm import Session

from agents.analyst import run_analyst
from agents.compliance_gate import run_compliance_gate
from agents.demo_engineer import run_demo_engineer
from agents.fact_checker import run_fact_checker
from agents.metadata_specialist import run_metadata_specialist
from agents.publisher import run_publisher
from agents.research_agent import run_research_agent
from agents.script_writer import run_script_writer
from agents.topic_strategist import run_topic_strategist
from agents.video_producer import run_video_producer
from dashboard.export_summary import export_sanitized_summary
from models.config import Settings, get_settings
from models.db import (
    ClaimRecord,
    DemoRecord,
    GateResultRecord,
    RunRecord,
    TopicRecord,
    VideoRecord,
    create_db_engine,
    get_session,
    init_db,
)
from models.schemas import MetadataPackage, PipelineFlowState
from tools.alerts import AlertService
from tools.embedding_tools import get_embedding_provider
from tools.llm_provider import LiteLLMProvider, TokenBudgetTracker
from tools.observability import RunTracer
from tools.safety import (
    AuditLogger,
    BufferManager,
    CircuitBreakerManager,
    get_daily_spend_and_tokens,
)
from tools.youtube_client import YouTubeClient

logger = structlog.get_logger(__name__)


class ShortsPilotFlow(Flow[PipelineFlowState]):
    """Event-driven CrewAI Flow with safety gates, max-2 retries, and buffer fallback."""

    _cfg: Settings = PrivateAttr()
    _external_session: Session | None = PrivateAttr(default=None)
    _allow_network: bool = PrivateAttr(default=True)
    _youtube_client: YouTubeClient | None = PrivateAttr(default=None)
    _buffer_only: bool = PrivateAttr(default=False)
    _topic_prompt: str = PrivateAttr(default="")
    _llm_provider: LiteLLMProvider | None = PrivateAttr(default=None)

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session: Session | None = None,
        allow_network: bool = True,
        youtube_client: YouTubeClient | None = None,
        buffer_only: bool = False,
        topic_prompt: str = "",
    ) -> None:
        super().__init__()
        self._cfg = settings or get_settings()
        self._external_session = session
        self._allow_network = allow_network
        self._youtube_client = youtube_client
        self._buffer_only = buffer_only
        self._topic_prompt = topic_prompt
        self._llm_provider = None

    @property
    def cfg(self) -> Settings:
        return self._cfg

    @property
    def allow_network(self) -> bool:
        return self._allow_network

    @property
    def youtube_client(self) -> YouTubeClient | None:
        return self._youtube_client

    @property
    def buffer_only(self) -> bool:
        return self._buffer_only

    @property
    def llm_provider(self) -> LiteLLMProvider | None:
        return self._llm_provider

    @llm_provider.setter
    def llm_provider(self, value: LiteLLMProvider | None) -> None:
        self._llm_provider = value

    @start()
    def preflight_checks(self) -> str:
        """Initialize run record, check kill switch, circuit breakers, and daily token caps."""
        now_tz = datetime.now(self.cfg.zone_info)
        self.state.run_id = f"run_{now_tz.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.state.run_date = now_tz.strftime("%Y-%m-%d")
        self.state.mode = self.cfg.MODE.value

        with self._db_session() as session:
            cb = CircuitBreakerManager(session)
            blocked, reasons = cb.is_blocked()
            daily_cost, daily_tokens = get_daily_spend_and_tokens(session, self.state.run_date)

            if daily_tokens >= self.cfg.LLM_MAX_TOKENS_PER_DAY:
                cb.trip("abnormal_token_spend", f"Daily token limit reached: {daily_tokens}")
                blocked, reasons = cb.is_blocked()

            if daily_cost > self.cfg.DAILY_COST_CAP_USD:
                cb.trip("abnormal_token_spend", f"Daily cost cap exceeded: ${daily_cost:.4f}")
                blocked, reasons = cb.is_blocked()

            session.add(
                RunRecord(
                    id=self.state.run_id,
                    run_date=self.state.run_date,
                    mode=self.state.mode,
                    status="blocked" if blocked else "running",
                    error_summary="; ".join(reasons) if blocked else "",
                )
            )
            AuditLogger(session).log(
                self.state.run_id,
                "flow_preflight",
                "preflight",
                {"mode": self.state.mode, "daily_tokens": daily_tokens},
                "blocked" if blocked else "ok",
            )

            if blocked:
                self.state.blocked_reason = "; ".join(reasons)
                AlertService(self.cfg).send_alert(
                    "Pipeline Blocked by Safety Control",
                    f"Run {self.state.run_id} halted: {self.state.blocked_reason}",
                    severity="CRITICAL",
                )
                return "blocked"

            tracker = TokenBudgetTracker(
                max_tokens_per_run=self.cfg.LLM_MAX_TOKENS_PER_RUN,
                max_tokens_per_day=self.cfg.LLM_MAX_TOKENS_PER_DAY,
                daily_cost_cap_usd=self.cfg.DAILY_COST_CAP_USD,
                initial_daily_tokens=daily_tokens,
                initial_daily_cost_usd=daily_cost,
            )
            self.llm_provider = LiteLLMProvider(settings=self.cfg, budget=tracker)
            return "proceed"

    @router(preflight_checks)
    def route_after_preflight(self, status: str) -> str:
        return "halt" if status == "blocked" else "run_agents"

    @listen("halt")
    def finish_halted(self) -> PipelineFlowState:
        return cast(PipelineFlowState, self.state)

    @listen("run_agents")
    def execute_production_and_gates(self) -> PipelineFlowState:
        """Execute research, strategy, demo, script/fact-check/video/gate loop, publish, analyst."""
        run_dir = self.cfg.OUTPUT_DIR / self.state.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        tracer = RunTracer(run_id=self.state.run_id)
        try:
            return self._execute_with_tracer(run_dir, tracer)
        finally:
            tracer.export(run_dir / "traces.json")

    def _execute_with_tracer(self, run_dir: Path, tracer: RunTracer) -> PipelineFlowState:
        with self._db_session() as session:
            audit = AuditLogger(session)
            cb = CircuitBreakerManager(session)

            # 1. Research Agent
            with tracer.span("research_agent") as sp_res:
                research = run_research_agent(
                    self.cfg,
                    allow_network=self.allow_network,
                    topic_prompt=self._topic_prompt,
                )
                sp_res["attributes"]["candidates"] = len(research.candidates)
            self.state.research = research
            audit.log(
                self.state.run_id,
                "research_agent",
                "gather_sources",
                {"sources": research.sources_checked},
                f"Retrieved {len(research.candidates)} sanitized candidates",
            )

            # 2. Topic Strategist
            embedder = get_embedding_provider(allow_network=self.allow_network)
            with tracer.span("topic_strategist") as sp_top:
                topic, vec = run_topic_strategist(
                    research,
                    session,
                    self.cfg,
                    topic_prompt=self._topic_prompt,
                    embedder=embedder,
                )
                sp_top["attributes"]["title"] = topic.chosen_title[:80]
                sp_top["attributes"]["dedup_passed"] = topic.dedup_passed
            self.state.topic = topic
            session.add(
                TopicRecord(
                    run_id=self.state.run_id,
                    title=topic.chosen_title,
                    format=topic.chosen_format.value,
                    embedding_json=json.dumps(vec),
                    similarity_max=topic.max_historical_similarity,
                    selected=topic.dedup_passed,
                    source_urls_json=json.dumps(topic.source_urls),
                )
            )
            audit.log(
                self.state.run_id,
                "topic_strategist",
                "select_topic",
                {"title": topic.chosen_title, "format": topic.chosen_format.value},
                f"dedup_passed={topic.dedup_passed} sim={topic.max_historical_similarity}",
            )

            if not topic.dedup_passed:
                self._handle_generation_failure(
                    session, "Topic deduplication blocked all candidates."
                )
                return cast(PipelineFlowState, self.state)

            # 3. Geo Data & Visual Engineer (sandboxed verification + map preview)
            with tracer.span("demo_engineer") as sp_demo:
                demo, d_tok, d_cost = run_demo_engineer(
                    topic,
                    run_dir,
                    self.cfg,
                    llm_provider=self.llm_provider,
                    research=research,
                )
                sp_demo["attributes"]["verified"] = demo.verified
                sp_demo["attributes"]["tokens"] = d_tok
            self.state.demo = demo
            self.state.tokens_used += d_tok
            self.state.estimated_cost_usd += d_cost
            session.add(
                DemoRecord(
                    run_id=self.state.run_id,
                    demo_name=demo.demo_name,
                    script_code=demo.python_code,
                    exit_code=demo.exit_code,
                    stdout_excerpt=demo.stdout_excerpt,
                    recording_path=demo.recording_path,
                    duration_sec=demo.duration_sec,
                    verified=demo.verified,
                )
            )
            audit.log(
                self.state.run_id,
                "demo_engineer",
                "execute_sandbox",
                {"demo_name": demo.demo_name},
                f"verified={demo.verified} exit_code={demo.exit_code}",
                tokens=d_tok,
                cost_usd=d_cost,
            )

            if not demo.verified:
                self._handle_generation_failure(
                    session, f"Sandbox demo failed (exit={demo.exit_code}): {demo.stderr_excerpt}"
                )
                return cast(PipelineFlowState, self.state)

            # 4-8. Script -> FactCheck -> Video -> Metadata -> Compliance Gate (max 2 regens)
            feedback = ""
            passed_video_db_id: int | None = None
            for attempt in range(self.cfg.MAX_REGEN_ATTEMPTS + 1):
                self.state.regen_attempt = attempt
                attempt_dir = run_dir / f"attempt_{attempt}"

                with tracer.span(
                    f"produce_and_gate_attempt_{attempt}",
                    {"attempt": attempt},
                ) as sp_attempt:
                    script, s_tok, s_cost = run_script_writer(
                        topic,
                        demo,
                        research,
                        self.cfg,
                        feedback=feedback,
                        llm_provider=self.llm_provider,
                    )
                    self.state.script = script
                    self.state.tokens_used += s_tok
                    self.state.estimated_cost_usd += s_cost

                    fact_check = run_fact_checker(script, demo, research)
                    self.state.fact_check = fact_check

                    video = run_video_producer(topic, demo, script, attempt_dir, self.cfg)
                    self.state.video = video

                    metadata, m_tok, m_cost = run_metadata_specialist(
                        topic, script, research, self.cfg, llm_provider=self.llm_provider
                    )
                    self.state.metadata = metadata
                    self.state.tokens_used += m_tok
                    self.state.estimated_cost_usd += m_cost

                    gate = run_compliance_gate(
                        topic=topic,
                        demo=demo,
                        script=script,
                        fact_check=fact_check,
                        video=video,
                        metadata=metadata,
                        research=research,
                        settings=self.cfg,
                    )
                    self.state.gate = gate
                    sp_attempt["attributes"]["gate.passed"] = gate.passed
                    sp_attempt["attributes"]["tokens"] = s_tok + m_tok

                vid_row = VideoRecord(
                    run_id=self.state.run_id,
                    title=metadata.title,
                    description=metadata.description,
                    tags_json=json.dumps(metadata.tags),
                    script_text=script.full_narration,
                    video_path=video.video_path,
                    duration_sec=video.duration_sec,
                    width=video.width,
                    height=video.height,
                    lufs=video.integrated_lufs,
                    buffer_status="buffered" if gate.passed else "rejected",
                )
                session.add(vid_row)
                session.flush()

                for v in fact_check.verdicts:
                    session.add(
                        ClaimRecord(
                            video_id=vid_row.id,
                            claim_text=v.claim_text,
                            source_url=v.source_url,
                            demo_verified=demo.verified,
                            verdict="supported" if v.supported else "rejected",
                            rationale=v.rationale,
                        )
                    )
                session.add(
                    GateResultRecord(
                        video_id=vid_row.id,
                        originality_score=gate.originality_score,
                        accuracy_score=gate.accuracy_score,
                        policy_risk_score=gate.policy_risk_score,
                        tech_score=gate.tech_score,
                        passed=gate.passed,
                        reasons_json=json.dumps(gate.reasons),
                    )
                )
                audit.log(
                    self.state.run_id,
                    "compliance_gate",
                    f"evaluate_attempt_{attempt}",
                    {"video_id": vid_row.id},
                    f"passed={gate.passed} reasons={gate.reasons}",
                    tokens=s_tok + m_tok,
                    cost_usd=s_cost + m_cost,
                )

                cb.record_gate_outcome(gate.passed, self.cfg.CONSECUTIVE_GATE_FAILURE_TRIP)

                if gate.passed:
                    passed_video_db_id = vid_row.id
                    break
                feedback = "; ".join(gate.reasons)

            if passed_video_db_id is None or self.state.gate is None or not self.state.gate.passed:
                self._handle_generation_failure(
                    session,
                    f"Gate rejected after {self.cfg.MAX_REGEN_ATTEMPTS + 1} attempts: {feedback}",
                )
                return cast(PipelineFlowState, self.state)

            # 9. Publisher (either keep in buffer when buffer_only=True, or publish/schedule)
            assert self.state.metadata is not None
            assert self.state.video is not None
            buf = BufferManager(session)
            if self.buffer_only:
                from models.schemas import PublishReceipt

                self.state.publish = PublishReceipt(
                    action="buffered",
                    privacy_status="private",
                    contains_synthetic_media=self.state.metadata.contains_synthetic_media,
                    reconciled=False,
                    notes=f"Stored in approved buffer (depth={buf.count_buffered()}).",
                )
            else:
                receipt = run_publisher(
                    session=session,
                    video_db_id=passed_video_db_id,
                    video_path=Path(self.state.video.video_path),
                    metadata=self.state.metadata,
                    gate=self.state.gate,
                    run_date=self.state.run_date,
                    settings=self.cfg,
                    youtube_client=self.youtube_client,
                )
                self.state.publish = receipt
                buf.mark_status(
                    passed_video_db_id,
                    "scheduled" if receipt.action == "scheduled_live" else "published",
                )
                audit.log(
                    self.state.run_id,
                    "publisher",
                    receipt.action,
                    {"video_id": passed_video_db_id},
                    f"yt_id={receipt.youtube_video_id} privacy={receipt.privacy_status}",
                )

            # 10. Analyst
            analyst_rep = run_analyst(session, self.cfg)
            self.state.analyst = analyst_rep
            audit.log(
                self.state.run_id,
                "analyst",
                "update_learning_memory",
                {"videos": analyst_rep.videos_analyzed},
                analyst_rep.hook_insights,
            )

            run_row = session.get(RunRecord, self.state.run_id)
            if run_row is not None:
                run_row.status = "completed"
                run_row.finished_at = datetime.now(UTC)
                run_row.tokens_used = self.state.tokens_used
                run_row.estimated_cost_usd = self.state.estimated_cost_usd

            AlertService(self.cfg).send_alert(
                f"Daily Pipeline Complete ({self.state.mode})",
                (
                    f"Run: {self.state.run_id}\n"
                    f"Topic: {topic.chosen_title}\n"
                    f"Action: {self.state.publish.action if self.state.publish else 'none'}\n"
                    f"Buffer Depth: {buf.count_buffered()}"
                ),
                severity="INFO",
            )
            session.flush()
            export_sanitized_summary(settings=self.cfg, session=session)
            return cast(PipelineFlowState, self.state)

    def _handle_generation_failure(self, session: Session, reason: str) -> None:
        """Fallback to pre-approved buffered Short if available; otherwise skip day and alert."""
        buf = BufferManager(session)
        buffered = buf.pop_next_buffered() if not self.buffer_only else None

        if buffered is not None and self.state.gate is not None:
            meta = MetadataPackage(
                title=buffered.title,
                description=buffered.description,
                tags=json.loads(buffered.tags_json or '["ai agents", "python", "shorts"]'),
                contains_synthetic_media=self.cfg.YOUTUBE_CONTAINS_SYNTHETIC_MEDIA,
            )
            from models.schemas import GateDecision

            approved_gate = GateDecision(
                passed=True,
                originality_score=1.0,
                accuracy_score=1.0,
                policy_risk_score=0.0,
                tech_score=1.0,
                reasons=["Pre-approved buffered Short fallback"],
            )
            receipt = run_publisher(
                session=session,
                video_db_id=buffered.id,
                video_path=Path(buffered.video_path),
                metadata=meta,
                gate=approved_gate,
                run_date=self.state.run_date,
                settings=self.cfg,
                youtube_client=self.youtube_client,
            )
            self.state.publish = receipt
            self.state.used_buffer_fallback = True
            buf.mark_status(
                buffered.id,
                "scheduled" if receipt.action == "scheduled_live" else "published",
            )
            AlertService(self.cfg).send_alert(
                "Used Buffered Video Fallback",
                f"Today's generation failed ({reason}); published buffered video #{buffered.id}.",
                severity="WARN",
            )
        else:
            from models.schemas import PublishReceipt

            self.state.blocked_reason = reason
            self.state.publish = PublishReceipt(
                action="skipped",
                privacy_status="private",
                notes=f"Skipped day (buffer empty): {reason}",
            )
            AlertService(self.cfg).send_alert(
                "Daily Short Skipped (Gate Failed & Buffer Empty)",
                f"Run {self.state.run_id} skipped: {reason}",
                severity="ERROR",
            )

        run_row = session.get(RunRecord, self.state.run_id)
        if run_row is not None:
            run_row.status = "fallback_published" if self.state.used_buffer_fallback else "skipped"
            run_row.finished_at = datetime.now(UTC)
            run_row.error_summary = reason[:1000]
            run_row.tokens_used = self.state.tokens_used
            run_row.estimated_cost_usd = self.state.estimated_cost_usd

    def _db_session(self):  # type: ignore[no-untyped-def]
        if self._external_session is not None:
            from contextlib import nullcontext

            return nullcontext(self._external_session)
        engine = init_db(create_db_engine(self.cfg.DATABASE_URL))
        return get_session(engine)


def run_daily_pipeline(
    *,
    settings: Settings | None = None,
    allow_network: bool = True,
    buffer_only: bool = False,
    topic_prompt: str = "",
) -> PipelineFlowState:
    """Convenience entrypoint executing the full CrewAI ShortsPilotFlow."""
    flow = ShortsPilotFlow(
        settings=settings,
        allow_network=allow_network,
        buffer_only=buffer_only,
        topic_prompt=topic_prompt,
    )
    flow.kickoff()
    return cast(PipelineFlowState, flow.state)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ShortsPilot autonomous daily pipeline")
    parser.add_argument("--offline", action="store_true", help="Disable live web fetchers")
    parser.add_argument("--buffer-only", action="store_true", help="Generate into buffer only")
    parser.add_argument("--prompt", default="", help="Optional custom topic prompt")
    args = parser.parse_args()

    state = run_daily_pipeline(
        allow_network=not args.offline,
        buffer_only=args.buffer_only,
        topic_prompt=args.prompt,
    )
    print(state.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
