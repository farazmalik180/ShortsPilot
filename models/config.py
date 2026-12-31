"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class RunMode(StrEnum):
    """Supported pipeline publishing modes."""

    DRY_RUN = "dry_run"
    PRIVATE_UPLOAD = "private_upload"
    LIVE = "live"


class Settings(BaseSettings):
    """Typed runtime configuration for ShortsPilot."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Scheduling & rollout
    TIMEZONE: str = "Asia/Karachi"
    PUBLISH_TIME: str = "19:00"
    PIPELINE_TIME: str = "14:00"
    MODE: RunMode = RunMode.DRY_RUN

    # Storage & paths
    DATABASE_URL: str = "sqlite:///./data/shortspilot.db"
    OUTPUT_DIR: Path = Path("./outputs")
    CACHE_DIR: Path = Path("./data/cache")
    SANITIZED_SUMMARY_PATH: Path = Path("./dashboard/summary.json")

    # LLM provider (Groq free tier default via LiteLLM)
    LLM_PROVIDER: str = "groq"
    LLM_MODEL: str = "groq/openai/gpt-oss-120b"
    LLM_FAST_MODEL: str = "groq/openai/gpt-oss-20b"
    LLM_FALLBACK_MODEL: str = "groq/qwen/qwen3.8-27b"
    GROQ_API_KEY: SecretStr | None = None
    LLM_MAX_TOKENS_PER_RUN: int = Field(default=60_000, ge=1000)
    LLM_MAX_TOKENS_PER_DAY: int = Field(default=180_000, ge=1000)
    LLM_MAX_RPM: int = Field(default=20, ge=1)
    LLM_CACHE_ENABLED: bool = True

    # Autonomy safeguards & gate thresholds
    BUFFER_MIN_VIDEOS: int = Field(default=2, ge=0)
    BUFFER_TARGET_VIDEOS: int = Field(default=3, ge=1)
    MAX_REGEN_ATTEMPTS: int = Field(default=2, ge=0, le=5)
    DEDUP_SIMILARITY_THRESHOLD: float = Field(default=0.82, ge=0.0, le=1.0)
    GATE_MIN_ORIGINALITY: float = Field(default=0.70, ge=0.0, le=1.0)
    GATE_MIN_ACCURACY: float = Field(default=0.90, ge=0.0, le=1.0)
    GATE_MAX_POLICY_RISK: float = Field(default=0.20, ge=0.0, le=1.0)
    GATE_MIN_TECH_SCORE: float = Field(default=0.85, ge=0.0, le=1.0)
    DAILY_UPLOAD_CAP: int = Field(default=1, ge=1, le=10)
    DAILY_COST_CAP_USD: float = Field(default=0.50, ge=0.0)
    CONSECUTIVE_GATE_FAILURE_TRIP: int = Field(default=3, ge=1)
    CONSECUTIVE_AUTH_ERROR_TRIP: int = Field(default=2, ge=1)
    VIEW_DROP_RATIO_TRIP: float = Field(default=0.20, ge=0.0, le=1.0)

    # Video & audio
    VIDEO_WIDTH: int = Field(default=1080, ge=360)
    VIDEO_HEIGHT: int = Field(default=1920, ge=640)
    VIDEO_FPS: int = Field(default=30, ge=15, le=60)
    VIDEO_MIN_SECONDS: int = Field(default=25, ge=10)
    VIDEO_MAX_SECONDS: int = Field(default=58, le=180)
    TARGET_LUFS: float = Field(default=-14.0, ge=-30.0, le=-5.0)
    TTS_PROVIDER: str = "piper"
    PIPER_MODEL_PATH: str = ""
    STT_PROVIDER: str = "faster_whisper"
    MEDIA_GEN_PROVIDER: str = "none"

    # YouTube Data API v3
    YOUTUBE_CLIENT_SECRETS_PATH: Path = Path("./secrets/client_secrets.json")
    YOUTUBE_TOKEN_PATH: Path = Path("./secrets/youtube_token.json")
    YOUTUBE_CHANNEL_ID: str = ""
    YOUTUBE_CONTAINS_SYNTHETIC_MEDIA: bool = True
    YOUTUBE_IMMEDIATE_PUBLIC: bool = False
    YOUTUBE_CATEGORY_ID: str = "27"
    YOUTUBE_DAILY_UPLOAD_QUOTA_BUCKET: int = Field(default=100, ge=1)

    # Private Control API
    API_HOST: str = "127.0.0.1"
    API_PORT: int = Field(default=8080, ge=1, le=65535)
    API_BEARER_TOKEN: SecretStr = SecretStr("change-me-local-dev-token")

    # Alerts
    ALERT_EMAIL_TO: str = ""
    ALERT_EMAIL_FROM: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: SecretStr | None = None
    TELEGRAM_BOT_TOKEN: SecretStr | None = None
    TELEGRAM_CHAT_ID: str = ""

    # AWS state sync
    AWS_REGION: str = "us-east-1"
    S3_STATE_BUCKET: str = ""
    SSM_PREFIX: str = "/shortspilot"
    SNS_ALERT_TOPIC_ARN: str = ""

    @field_validator("TIMEZONE")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Ensure TIMEZONE is a valid IANA zone name."""
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid IANA timezone: {value}") from exc
        return value

    @field_validator("PUBLISH_TIME", "PIPELINE_TIME")
    @classmethod
    def validate_hhmm(cls, value: str) -> str:
        """Ensure schedule strings use valid 24h HH:MM syntax."""
        parts = value.split(":")
        if len(parts) != 2:
            raise ValueError(f"Expected HH:MM time format, got: {value}")
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"Time out of range: {value}")
        return f"{hour:02d}:{minute:02d}"

    @property
    def zone_info(self) -> ZoneInfo:
        """Return ZoneInfo object for the configured timezone."""
        return ZoneInfo(self.TIMEZONE)

    def ensure_directories(self) -> None:
        """Create local runtime directories if they do not exist."""
        self.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        self.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.SANITIZED_SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
        if self.DATABASE_URL.startswith("sqlite:///"):
            db_file = Path(self.DATABASE_URL.removeprefix("sqlite:///"))
            db_file.parent.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    settings = Settings()
    settings.ensure_directories()
    return settings
