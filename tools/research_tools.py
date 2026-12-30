"""Deterministic research fetchers (arXiv, Hacker News, GitHub) with injection sanitization."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

import feedparser
import httpx
import structlog

from models.schemas import ResearchCandidate, ResearchOutput
from tools.safety import is_safe_http_url, sanitize_untrusted_text

logger = structlog.get_logger(__name__)

_OFFLINE_SEED_CANDIDATES: list[dict[str, object]] = [
    {
        "title": "CrewAI Flows Event-Driven Orchestration for Reliable Multi-Agent Pipelines",
        "source_name": "github_releases",
        "source_url": "https://github.com/crewAIInc/crewAI",
        "published_at": "2026-12-28",
        "summary": (
            "CrewAI Flows combine deterministic Python state machines (@start, @listen, @router) "
            "with autonomous agent crews for typed Pydantic state validation and retries."
        ),
        "key_facts": [
            "Flows use @start, @listen, and @router decorators with typed Pydantic state.",
            "Deterministic Python control flow surrounds stochastic LLM crew calls.",
        ],
        "category": "framework",
    },
    {
        "title": "Sandboxing LLM Tool Execution: Least-Privilege Subprocesses & Allowlists",
        "source_name": "arxiv_cs_ai",
        "source_url": "https://arxiv.org/abs/2402.04253",
        "published_at": "2026-12-27",
        "summary": (
            "Agentic coding systems face prompt-injection and credential-exfiltration risks when "
            "running model code; stripped environments and network allowlists reduce blast radius."
        ),
        "key_facts": [
            "Stripped environment variables prevent secret leakage in child processes.",
            "Network egress allowlists block SSRF against cloud metadata endpoints.",
        ],
        "category": "paper",
    },
]


def _make_candidate(
    title: str,
    source_name: str,
    source_url: str,
    published_at: str,
    raw_summary: str,
    key_facts: list[str],
    category: Literal["framework", "paper", "release", "tutorial", "news"],
) -> ResearchCandidate | None:
    if not is_safe_http_url(source_url):
        return None
    sanitized_summary, flagged = sanitize_untrusted_text(raw_summary, source_url=source_url)
    sanitized_facts: list[str] = []
    for fact in key_facts[:6]:
        wrapped_fact, fact_flagged = sanitize_untrusted_text(fact, source_url=source_url)
        flagged = flagged or fact_flagged
        sanitized_facts.append(wrapped_fact)
    if not sanitized_facts:
        sanitized_facts = [sanitized_summary[:200]]

    return ResearchCandidate(
        title=title.strip()[:200],
        source_name=source_name[:80],
        source_url=source_url,  # type: ignore[arg-type]
        published_at=published_at[:40],
        summary=sanitized_summary[:1200],
        key_facts=sanitized_facts,
        category=category,
        injection_flagged=flagged,
    )


def fetch_arxiv_candidates(
    max_results: int = 4, timeout_sec: float = 10.0
) -> list[ResearchCandidate]:
    """Retrieve recent AI agent papers from arXiv Atom feed."""
    url = (
        "https://export.arxiv.org/api/query?"
        f"search_query=all:%22AI+agent%22+OR+all:%22LLM+agent%22&sortBy=submittedDate"
        f"&sortOrder=descending&max_results={max_results}"
    )
    items: list[ResearchCandidate] = []
    try:
        resp = httpx.get(url, timeout=timeout_sec)
        resp.raise_for_status()
        feed = feedparser.parse(resp.text)
        for entry in feed.entries[:max_results]:
            title = str(entry.get("title", "")).replace("\n", " ").strip()
            link = str(entry.get("link", ""))
            summary = str(entry.get("summary", "")).replace("\n", " ").strip()
            published = str(entry.get("published", ""))[:10]
            if len(title) >= 5 and len(summary) >= 20:
                cand = _make_candidate(
                    title=title,
                    source_name="arxiv",
                    source_url=link,
                    published_at=published or datetime.now(UTC).strftime("%Y-%m-%d"),
                    raw_summary=summary,
                    key_facts=[summary[:240]],
                    category="paper",
                )
                if cand is not None:
                    items.append(cand)
    except Exception as exc:  # noqa: BLE001
        logger.warning("arxiv_fetch_failed", error=type(exc).__name__)
    return items


def fetch_hackernews_candidates(
    max_results: int = 4, timeout_sec: float = 10.0
) -> list[ResearchCandidate]:
    """Retrieve recent AI agent stories from Hacker News Algolia API."""
    url = "https://hn.algolia.com/api/v1/search_by_date"
    items: list[ResearchCandidate] = []
    try:
        resp = httpx.get(
            url,
            params={"query": "AI agent", "tags": "story", "hitsPerPage": max_results},
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        hits = resp.json().get("hits", [])
        for hit in hits[:max_results]:
            title = str(hit.get("title") or "").strip()
            story_url = str(
                hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"
            )
            created = str(hit.get("created_at") or "")[:10]
            points = hit.get("points", 0)
            comments = hit.get("num_comments", 0)
            summary = (
                f"{title}. Discussed on Hacker News with {points} points and {comments} comments."
            )
            if len(title) >= 5:
                cand = _make_candidate(
                    title=title,
                    source_name="hackernews",
                    source_url=story_url,
                    published_at=created or datetime.now(UTC).strftime("%Y-%m-%d"),
                    raw_summary=summary,
                    key_facts=[summary],
                    category="news",
                )
                if cand is not None:
                    items.append(cand)
    except Exception as exc:  # noqa: BLE001
        logger.warning("hn_fetch_failed", error=type(exc).__name__)
    return items


def fetch_github_candidates(
    max_results: int = 4, timeout_sec: float = 10.0
) -> list[ResearchCandidate]:
    """Retrieve active AI agent repositories from GitHub public search API."""
    url = "https://api.github.com/search/repositories"
    items: list[ResearchCandidate] = []
    try:
        resp = httpx.get(
            url,
            params={
                "q": "topic:ai-agents stars:>200",
                "sort": "updated",
                "order": "desc",
                "per_page": max_results,
            },
            headers={"Accept": "application/vnd.github+json"},
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        repos = resp.json().get("items", [])
        for repo in repos[:max_results]:
            full_name = str(repo.get("full_name") or "")
            html_url = str(repo.get("html_url") or "")
            desc = str(repo.get("description") or f"Open-source AI agent repo {full_name}")
            stars = int(repo.get("stargazers_count") or 0)
            updated = str(repo.get("pushed_at") or "")[:10]
            summary = f"{full_name} ({stars} GitHub stars): {desc}"
            cand = _make_candidate(
                title=f"{full_name}: {desc[:120]}",
                source_name="github",
                source_url=html_url,
                published_at=updated or datetime.now(UTC).strftime("%Y-%m-%d"),
                raw_summary=summary,
                key_facts=[f"{full_name} has {stars} stars on GitHub.", desc[:220]],
                category="framework",
            )
            if cand is not None:
                items.append(cand)
    except Exception as exc:  # noqa: BLE001
        logger.warning("github_fetch_failed", error=type(exc).__name__)
    return items


def gather_research_candidates(allow_network: bool = True) -> ResearchOutput:
    """Gather sanitized research candidates from live feeds with offline fallback."""
    candidates: list[ResearchCandidate] = []
    sources_checked: list[str] = []

    if allow_network:
        sources_checked.extend(["arxiv", "hackernews", "github"])
        candidates.extend(fetch_arxiv_candidates(max_results=3))
        candidates.extend(fetch_hackernews_candidates(max_results=3))
        candidates.extend(fetch_github_candidates(max_results=3))

    if not candidates:
        sources_checked.append("offline_seed")
        for seed in _OFFLINE_SEED_CANDIDATES:
            cand = _make_candidate(
                title=str(seed["title"]),
                source_name=str(seed["source_name"]),
                source_url=str(seed["source_url"]),
                published_at=str(seed["published_at"]),
                raw_summary=str(seed["summary"]),
                key_facts=[str(x) for x in seed["key_facts"]],  # type: ignore[attr-defined]
                category=seed["category"],  # type: ignore[arg-type]
            )
            if cand is not None:
                candidates.append(cand)

    return ResearchOutput(
        candidates=candidates[:10],
        sources_checked=sources_checked,
        retrieved_at=datetime.now(UTC),
    )
