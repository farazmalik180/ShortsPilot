"""Shared CrewAI agent construction and structured execution helpers."""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from crewai import Agent, Crew, Task
from pydantic import BaseModel

from models.config import Settings, get_settings
from tools.llm_provider import LiteLLMProvider, build_crewai_llm

T = TypeVar("T", bound=BaseModel)


def build_crewai_agent(
    *,
    role: str,
    goal: str,
    backstory: str,
    tools: list[Any],
    settings: Settings | None = None,
    fast: bool = False,
) -> Agent:
    """Construct a least-privilege CrewAI Agent without delegation."""
    cfg = settings or get_settings()
    return Agent(
        role=role,
        goal=goal,
        backstory=backstory,
        tools=tools,
        llm=build_crewai_llm(cfg, fast=fast),
        allow_delegation=False,
        verbose=False,
        max_iter=3,
    )


def parse_llm_json_response(raw_text: str, schema: type[T]) -> T | None:
    """Extract and validate JSON payload from an LLM response into a Pydantic model."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        brace_match = re.search(r"(\{.*\})", cleaned, re.DOTALL)
        if brace_match:
            cleaned = brace_match.group(1)
    try:
        data = json.loads(cleaned)
        return schema.model_validate(data)
    except Exception:  # noqa: BLE001
        return None


def run_crewai_task_if_live(
    agent: Agent,
    description: str,
    expected_output: str,
    output_pydantic: type[T],
    settings: Settings,
) -> T | None:
    """Optionally run a single-agent CrewAI Task when GROQ_API_KEY is configured."""
    if not settings.GROQ_API_KEY or not settings.GROQ_API_KEY.get_secret_value().strip():
        return None
    task = Task(
        description=description,
        expected_output=expected_output,
        agent=agent,
        output_pydantic=output_pydantic,
    )
    crew = Crew(agents=[agent], tasks=[task], verbose=False)
    result = crew.kickoff()
    pydantic_out = getattr(result, "pydantic", None)
    if isinstance(pydantic_out, output_pydantic):
        return pydantic_out
    raw = str(getattr(result, "raw", "") or result)
    return parse_llm_json_response(raw, output_pydantic)


def try_provider_json(
    provider: LiteLLMProvider | None,
    prompt: str,
    system_prompt: str,
    schema: type[T],
) -> tuple[T | None, int, float]:
    """Use LiteLLMProvider to request schema-validated JSON when an API key is available."""
    if provider is None:
        return None, 0, 0.0
    if not provider.settings.GROQ_API_KEY or not provider.settings.GROQ_API_KEY.get_secret_value():
        return None, 0, 0.0
    res = provider.complete(
        prompt,
        system_prompt=system_prompt,
        json_schema=schema,
        temperature=0.2,
    )
    parsed = parse_llm_json_response(res.content, schema)
    return parsed, res.total_tokens, res.cost_usd
