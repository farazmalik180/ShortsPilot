"""SQLAlchemy 2.0 ORM models and SQLite session utilities."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from models.config import get_settings


def _utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base for all ShortsPilot ORM tables."""


class RunRecord(Base):
    """Pipeline execution record."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_date: Mapped[str] = mapped_column(String(16), index=True)
    mode: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error_summary: Mapped[str] = mapped_column(Text, default="")


class TopicRecord(Base):
    """Selected or candidate topic with serialized embedding vector for deduplication."""

    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    title: Mapped[str] = mapped_column(String(256))
    format: Mapped[str] = mapped_column(String(64))
    embedding_json: Mapped[str] = mapped_column(Text)
    similarity_max: Mapped[float] = mapped_column(Float, default=0.0)
    selected: Mapped[bool] = mapped_column(Boolean, default=True)
    source_urls_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class DemoRecord(Base):
    """Sandboxed demo execution record."""

    __tablename__ = "demos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    demo_name: Mapped[str] = mapped_column(String(128))
    script_code: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int] = mapped_column(Integer)
    stdout_excerpt: Mapped[str] = mapped_column(Text, default="")
    recording_path: Mapped[str] = mapped_column(String(512), default="")
    duration_sec: Mapped[float] = mapped_column(Float, default=0.0)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class VideoRecord(Base):
    """Produced video asset and buffer lifecycle status."""

    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), index=True)
    title: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    script_text: Mapped[str] = mapped_column(Text)
    video_path: Mapped[str] = mapped_column(String(512))
    duration_sec: Mapped[float] = mapped_column(Float)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    lufs: Mapped[float] = mapped_column(Float)
    buffer_status: Mapped[str] = mapped_column(String(32), default="generating", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class ClaimRecord(Base):
    """Claim-to-source provenance and fact-checker verdict."""

    __tablename__ = "claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id"), index=True)
    claim_text: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(String(1024), default="")
    demo_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verdict: Mapped[str] = mapped_column(String(32))
    rationale: Mapped[str] = mapped_column(Text, default="")


class GateResultRecord(Base):
    """Compliance & quality gate evaluation result."""

    __tablename__ = "gate_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id"), index=True)
    originality_score: Mapped[float] = mapped_column(Float)
    accuracy_score: Mapped[float] = mapped_column(Float)
    policy_risk_score: Mapped[float] = mapped_column(Float)
    tech_score: Mapped[float] = mapped_column(Float)
    passed: Mapped[bool] = mapped_column(Boolean)
    reasons_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class UploadRecord(Base):
    """Idempotent YouTube upload & schedule ledger."""

    __tablename__ = "upload_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("videos.id"), unique=True)
    youtube_video_id: Mapped[str] = mapped_column(String(64), index=True)
    mode: Mapped[str] = mapped_column(String(32))
    privacy_status: Mapped[str] = mapped_column(String(32))
    publish_at: Mapped[str] = mapped_column(String(64), default="")
    contains_synthetic_media: Mapped[bool] = mapped_column(Boolean, default=True)
    reconciled_status: Mapped[str] = mapped_column(String(64), default="pending")
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class AuditLogRecord(Base):
    """Immutable audit log of agent decisions, sources, scores, and costs."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_name: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(128))
    input_hash: Mapped[str] = mapped_column(String(64))
    output_summary: Mapped[str] = mapped_column(Text)
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


class CircuitBreakerRecord(Base):
    """Circuit breaker & global kill-switch state."""

    __tablename__ = "circuit_breakers"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    tripped: Mapped[bool] = mapped_column(Boolean, default=False)
    reason: Mapped[str] = mapped_column(Text, default="")
    tripped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reset_by: Mapped[str] = mapped_column(String(64), default="")


class LearningMemoryRecord(Base):
    """Analyst learning memory consumed by Topic Strategist."""

    __tablename__ = "learning_memory"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric_window: Mapped[str] = mapped_column(String(64), default="last_30_days")
    best_formats_json: Mapped[str] = mapped_column(Text, default="[]")
    hook_insights: Mapped[str] = mapped_column(Text, default="")
    avoid_topics_json: Mapped[str] = mapped_column(Text, default="[]")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create SQLAlchemy engine with SQLite pragmas when applicable."""
    url = database_url or get_settings().DATABASE_URL
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    engine = create_engine(url, connect_args=connect_args, future=True)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: object, _connection_record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return engine


def init_db(engine: Engine | None = None) -> Engine:
    """Create all database tables if they do not exist."""
    eng = engine or create_db_engine()
    Base.metadata.create_all(eng)
    return eng


@contextmanager
def get_session(engine: Engine | None = None) -> Generator[Session, None, None]:
    """Yield a transactional SQLAlchemy session."""
    eng = engine or init_db()
    factory = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
