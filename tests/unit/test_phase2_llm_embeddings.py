"""Unit tests for Phase 2: LLM provider abstraction, caching, budgets, and embeddings."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from models.config import Settings
from tools.embedding_tools import HashingEmbeddingProvider, check_topic_duplication
from tools.llm_provider import (
    LiteLLMProvider,
    TokenBudgetExceededError,
    TokenBudgetTracker,
)


def _fake_response(text: str, tokens: int = 100) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(
            prompt_tokens=tokens // 2,
            completion_tokens=tokens - (tokens // 2),
            total_tokens=tokens,
        ),
        _hidden_params={"response_cost": 0.0},
    )


def test_llm_cache_and_429_retry_and_fallback(tmp_path) -> None:  # type: ignore[no-untyped-def]
    calls: list[str] = []

    def flaky_completion(**kwargs):  # type: ignore[no-untyped-def]
        model = kwargs["model"]
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError("429 RateLimitError: too many requests")
        if model == "groq/primary-down":
            raise RuntimeError("503 Service unavailable")
        return _fake_response('{"ok": true}', tokens=80)

    settings = Settings(
        CACHE_DIR=tmp_path / "cache",
        LLM_MODEL="groq/llama-3.3-70b-versatile",
        LLM_FALLBACK_MODEL="groq/llama-3.1-8b-instant",
        LLM_MAX_RPM=120,
    )
    provider = LiteLLMProvider(settings=settings, completion_fn=flaky_completion)

    res1 = provider.complete("Summarize CrewAI Flows", system_prompt="sys", temperature=0.0)
    assert res1.content == '{"ok": true}'
    assert res1.cached is False
    assert len(calls) == 2  # 1st failed with 429, 2nd succeeded

    # Second identical call hits disk cache (no extra network call)
    res2 = provider.complete("Summarize CrewAI Flows", system_prompt="sys", temperature=0.0)
    assert res2.cached is True
    assert len(calls) == 2


def test_llm_fallback_model_used_when_primary_fails(tmp_path) -> None:  # type: ignore[no-untyped-def]
    models_seen: list[str] = []

    def fallback_fn(**kwargs):  # type: ignore[no-untyped-def]
        models_seen.append(kwargs["model"])
        if kwargs["model"] == "groq/primary-model":
            raise RuntimeError("400 bad model")  # non-retryable -> triggers fallback
        return _fake_response("fallback-ok", tokens=50)

    settings = Settings(
        CACHE_DIR=tmp_path / "cache",
        LLM_MODEL="groq/primary-model",
        LLM_FALLBACK_MODEL="groq/fallback-model",
        LLM_CACHE_ENABLED=False,
    )
    provider = LiteLLMProvider(settings=settings, completion_fn=fallback_fn)
    res = provider.complete("hello")
    assert res.content == "fallback-ok"
    assert res.model == "groq/fallback-model"
    assert models_seen == ["groq/primary-model", "groq/fallback-model"]


def test_token_budget_enforced(tmp_path) -> None:  # type: ignore[no-untyped-def]
    tracker = TokenBudgetTracker(
        max_tokens_per_run=1000,
        max_tokens_per_day=1200,
        daily_cost_cap_usd=0.50,
    )
    tracker.record(700, 0.01)
    with pytest.raises(TokenBudgetExceededError):
        tracker.check_available(estimated_tokens=500)


def test_embedding_dedup_blocks_near_duplicates_and_allows_novel() -> None:
    embedder = HashingEmbeddingProvider()
    past_vec = embedder.embed("CrewAI Flows vs LangGraph StateGraph comparison for AI agents")
    history = [("CrewAI Flows vs LangGraph StateGraph", json.dumps(past_vec))]

    sim_dup, matched, passed_dup, _ = check_topic_duplication(
        "CrewAI Flows vs LangGraph StateGraph agent comparison",
        history,
        threshold=0.82,
        provider=embedder,
    )
    assert sim_dup >= 0.82
    assert matched == "CrewAI Flows vs LangGraph StateGraph"
    assert passed_dup is False

    sim_novel, _, passed_novel, _ = check_topic_duplication(
        "Sandboxed Python Tool Execution with Docker Security Policies",
        history,
        threshold=0.82,
        provider=embedder,
    )
    assert sim_novel < 0.82
    assert passed_novel is True


def test_concept_cluster_catches_paraphrase_duplicates() -> None:
    embedder = HashingEmbeddingProvider()
    past_vec = embedder.embed("Countries With Most Tourists")
    history = [("Countries With Most Tourists", json.dumps(past_vec))]

    sim_para, _, passed_para, _ = check_topic_duplication(
        "Countries With Most International Travelers",
        history,
        threshold=0.82,
        provider=embedder,
    )
    assert sim_para >= 0.82
    assert passed_para is False


def test_run_tracer_exports_otlp_payload(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tools.observability import RunTracer

    tracer = RunTracer(run_id="run_trace_test")
    with tracer.span("research_agent", {"candidates": 3}):
        pass
    out = tracer.export(tmp_path / "traces.json")
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["span_count"] == 1
    assert data["otlp"]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] == "research_agent"
