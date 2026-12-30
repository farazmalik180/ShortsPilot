"""LLM provider abstraction with Groq/LiteLLM, fallback, caching, throttling, and token budgets."""

from __future__ import annotations

import hashlib
import json
import random
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

import litellm
import structlog
from pydantic import BaseModel

from models.config import Settings, get_settings

logger = structlog.get_logger(__name__)
T = TypeVar("T", bound=BaseModel)


class TokenBudgetExceededError(RuntimeError):
    """Raised when per-run or per-day LLM token/cost budgets are exhausted."""


@dataclass
class LLMCallResult:
    """Normalized LLM response with token usage and cost metadata."""

    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    cached: bool = False


class LLMProvider(Protocol):
    """Swappable LLM provider interface."""

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        model: str | None = None,
        json_schema: type[BaseModel] | None = None,
        temperature: float = 0.2,
    ) -> LLMCallResult:
        """Execute a completion request."""
        ...


class DiskResponseCache:
    """SQLite-backed deterministic LLM response cache."""

    def __init__(self, cache_dir: Path) -> None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = cache_dir / "llm_cache.sqlite"
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path, timeout=10.0)

    @staticmethod
    def make_key(model: str, system_prompt: str, prompt: str, schema_name: str) -> str:
        raw = json.dumps(
            {"model": model, "system": system_prompt, "prompt": prompt, "schema": schema_name},
            sort_keys=True,
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str) -> str | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT content FROM llm_cache WHERE cache_key = ?", (key,)
            ).fetchone()
            return str(row[0]) if row else None

    def set(self, key: str, model: str, content: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO llm_cache (cache_key, model, content, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (key, model, content, time.time()),
            )


class RateLimiter:
    """Sliding-window requests-per-minute throttler."""

    def __init__(self, max_rpm: int) -> None:
        self.max_rpm = max(1, max_rpm)
        self._timestamps: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                while self._timestamps and now - self._timestamps[0] >= 60.0:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.max_rpm:
                    self._timestamps.append(now)
                    return
                sleep_for = max(0.05, 60.0 - (now - self._timestamps[0]))
            time.sleep(min(sleep_for, 5.0))


class TokenBudgetTracker:
    """Tracks per-run and per-day token consumption and cost caps."""

    def __init__(
        self,
        max_tokens_per_run: int,
        max_tokens_per_day: int,
        daily_cost_cap_usd: float,
        initial_daily_tokens: int = 0,
        initial_daily_cost_usd: float = 0.0,
    ) -> None:
        self.max_tokens_per_run = max_tokens_per_run
        self.max_tokens_per_day = max_tokens_per_day
        self.daily_cost_cap_usd = daily_cost_cap_usd
        self.run_tokens = 0
        self.daily_tokens = initial_daily_tokens
        self.daily_cost_usd = initial_daily_cost_usd
        self._lock = threading.Lock()

    def check_available(self, estimated_tokens: int = 500) -> None:
        with self._lock:
            if self.run_tokens + estimated_tokens > self.max_tokens_per_run:
                raise TokenBudgetExceededError(
                    f"Per-run token budget exceeded: {self.run_tokens}/{self.max_tokens_per_run}"
                )
            if self.daily_tokens + estimated_tokens > self.max_tokens_per_day:
                raise TokenBudgetExceededError(
                    f"Per-day token budget exceeded: {self.daily_tokens}/{self.max_tokens_per_day}"
                )
            if self.daily_cost_usd > self.daily_cost_cap_usd:
                raise TokenBudgetExceededError(
                    f"Daily cost cap exceeded: "
                    f"${self.daily_cost_usd:.4f}/${self.daily_cost_cap_usd:.4f}"
                )

    def record(self, tokens: int, cost_usd: float) -> None:
        with self._lock:
            self.run_tokens += max(0, tokens)
            self.daily_tokens += max(0, tokens)
            self.daily_cost_usd += max(0.0, cost_usd)


class LiteLLMProvider:
    """Groq-first LiteLLM provider with optional fallback, caching, throttling, and 429 retries."""

    def __init__(
        self,
        settings: Settings | None = None,
        budget: TokenBudgetTracker | None = None,
        completion_fn: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.budget = budget or TokenBudgetTracker(
            max_tokens_per_run=self.settings.LLM_MAX_TOKENS_PER_RUN,
            max_tokens_per_day=self.settings.LLM_MAX_TOKENS_PER_DAY,
            daily_cost_cap_usd=self.settings.DAILY_COST_CAP_USD,
        )
        self.cache = (
            DiskResponseCache(self.settings.CACHE_DIR) if self.settings.LLM_CACHE_ENABLED else None
        )
        self.limiter = RateLimiter(self.settings.LLM_MAX_RPM)
        self._completion_fn = completion_fn or litellm.completion

    def _call_with_backoff(
        self,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        max_attempts: int = 4,
    ) -> Any:
        api_key = (
            self.settings.GROQ_API_KEY.get_secret_value()
            if self.settings.GROQ_API_KEY and model.startswith("groq/")
            else None
        )
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            self.limiter.acquire()
            try:
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "timeout": 45,
                }
                if api_key:
                    kwargs["api_key"] = api_key
                return self._completion_fn(**kwargs)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                msg = str(exc).lower()
                is_retryable = any(
                    tok in msg for tok in ("429", "rate limit", "timeout", "temporarily", "503")
                )
                if not is_retryable or attempt == max_attempts - 1:
                    raise
                delay = min(30.0, (2**attempt) + random.uniform(0.1, 0.7))  # noqa: S311
                logger.warning(
                    "llm_retry_backoff",
                    model=model,
                    attempt=attempt + 1,
                    delay_sec=round(delay, 2),
                )
                time.sleep(delay)
        if last_exc:
            raise last_exc
        raise RuntimeError("Unreachable LLM retry state")

    def complete(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        model: str | None = None,
        json_schema: type[BaseModel] | None = None,
        temperature: float = 0.2,
    ) -> LLMCallResult:
        primary_model = model or self.settings.LLM_MODEL
        schema_name = json_schema.__name__ if json_schema else ""

        if self.cache is not None:
            key = self.cache.make_key(primary_model, system_prompt, prompt, schema_name)
            cached_text = self.cache.get(key)
            if cached_text is not None:
                return LLMCallResult(
                    content=cached_text,
                    model=primary_model,
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    cost_usd=0.0,
                    cached=True,
                )

        self.budget.check_available()
        messages: list[dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if json_schema is not None:
            schema_hint = json.dumps(json_schema.model_json_schema())
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"{prompt}\n\nRespond ONLY with valid JSON matching schema:\n{schema_hint}"
                    ),
                }
            )
        else:
            messages.append({"role": "user", "content": prompt})

        models_to_try = [primary_model]
        if self.settings.LLM_FALLBACK_MODEL:
            models_to_try.append(self.settings.LLM_FALLBACK_MODEL)

        last_error: Exception | None = None
        for candidate_model in models_to_try:
            try:
                resp = self._call_with_backoff(candidate_model, messages, temperature)
                content = resp.choices[0].message.content or ""
                usage = getattr(resp, "usage", None)
                prompt_toks = int(getattr(usage, "prompt_tokens", 0) or 0)
                comp_toks = int(getattr(usage, "completion_tokens", 0) or 0)
                total_toks = int(getattr(usage, "total_tokens", prompt_toks + comp_toks) or 0)
                cost = float(getattr(resp, "_hidden_params", {}).get("response_cost", 0.0) or 0.0)
                self.budget.record(total_toks, cost)

                if self.cache is not None:
                    key = self.cache.make_key(primary_model, system_prompt, prompt, schema_name)
                    self.cache.set(key, candidate_model, content)

                return LLMCallResult(
                    content=content,
                    model=candidate_model,
                    prompt_tokens=prompt_toks,
                    completion_tokens=comp_toks,
                    total_tokens=total_toks,
                    cost_usd=cost,
                    cached=False,
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("llm_model_failed", model=candidate_model, error=type(exc).__name__)

        assert last_error is not None
        raise last_error


def build_crewai_llm(settings: Settings | None = None, fast: bool = False) -> Any:
    """Create a CrewAI LLM instance from environment configuration only."""
    from crewai import LLM

    cfg = settings or get_settings()
    model_name = cfg.LLM_FAST_MODEL if fast else cfg.LLM_MODEL
    api_key = cfg.GROQ_API_KEY.get_secret_value() if cfg.GROQ_API_KEY else None
    if api_key:
        return LLM(model=model_name, api_key=api_key, temperature=0.2)
    return LLM(model=model_name, temperature=0.2)
