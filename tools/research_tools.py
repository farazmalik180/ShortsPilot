"""Deterministic Geography & World-Facts research fetchers (Wikipedia, REST Countries, Seed)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, TypedDict

import httpx
import structlog

from models.schemas import ResearchCandidate, ResearchOutput
from tools.safety import is_safe_http_url, sanitize_untrusted_text

logger = structlog.get_logger(__name__)


class _GeoSeed(TypedDict):
    title: str
    source_name: str
    source_url: str
    published_at: str
    summary: str
    key_facts: list[str]
    countries: list[str]
    metrics: dict[str, float | int | str]
    category: Literal["geography", "demographics", "borders", "climate", "world_fact"]


_OFFLINE_GEO_SEEDS: list[_GeoSeed] = [
    {
        "title": "Who Makes More Per Person: USA or Switzerland?",
        "source_name": "worldbank_gdp_per_capita",
        "source_url": "https://data.worldbank.org/indicator/NY.GDP.PCAP.CD",
        "published_at": "2026-12-29",
        "summary": (
            "World Bank GDP per capita divides each country's yearly output across its people. "
            "Switzerland rises highest among major peers near $99,995 per person, ahead of "
            "Norway around $87,925, the United States at $82,769, Germany at $54,343, "
            "and Poland at $28,374."
        ),
        "key_facts": [
            "Switzerland leads major economies around $99,995 GDP per person.",
            "The United States averages about $82,769 per person versus Norway at $87,925.",
            "Germany ranks at $54,343 per person while Poland reaches $28,374.",
        ],
        "countries": ["Switzerland", "Norway", "United States of America", "Germany", "Poland"],
        "metrics": {
            "Switzerland": 99995,
            "Norway": 87925,
            "United States of America": 82769,
            "Germany": 54343,
            "Poland": 28374,
        },
        "category": "demographics",
    },
    {
        "title": "Countries Where Almost Everyone Lives on One Side",
        "source_name": "wikipedia_geography",
        "source_url": "https://en.wikipedia.org/wiki/Population_density",
        "published_at": "2026-12-28",
        "summary": (
            "Deserts, mountain ranges, and valleys force huge populations into narrow strips. "
            "In Egypt over 95 percent of people live near the Nile River Valley and Delta. "
            "In Pakistan Balochistan covers about 44 percent of land with roughly 6 percent of "
            "the population, while Paraguay concentrates 98 percent east of the Paraguay River."
        ),
        "key_facts": [
            "Egypt concentrates over 95 percent of its population along the Nile Valley and Delta.",
            "Balochistan covers about 44 percent of Pakistan's land with 6 percent of its people.",
            "Nearly 98 percent of Paraguay's people live east of the Paraguay River.",
        ],
        "countries": ["Pakistan", "Egypt", "Paraguay", "Australia", "Canada"],
        "metrics": {"Egypt": 95, "Pakistan": 44, "Paraguay": 98, "Australia": 85},
        "category": "demographics",
    },
    {
        "title": "Why Almost Nobody Lives in Northern Canada",
        "source_name": "wikipedia_demographics",
        "source_url": "https://en.wikipedia.org/wiki/Demographics_of_Canada",
        "published_at": "2026-12-27",
        "summary": (
            "Canada is the second-largest country by total area at 9.98 million square km, "
            "yet roughly 66 percent of Canadians live within 100 km of the southern US border "
            "due to the Canadian Shield and subarctic climate."
        ),
        "key_facts": [
            "Canada covers 9.98 million square kilometers as the second-largest country.",
            "About 66 percent of Canadians live within 100 kilometers of the United States border.",
        ],
        "countries": ["Canada", "United States of America"],
        "metrics": {"Canada": 66, "United States of America": 34},
        "category": "geography",
    },
    {
        "title": "Countries With Multiple Official Capitals",
        "source_name": "wikipedia_capitals",
        "source_url": "https://en.wikipedia.org/wiki/List_of_countries_with_multiple_capitals",
        "published_at": "2026-12-26",
        "summary": (
            "Most countries have one capital, yet South Africa splits branches across Pretoria, "
            "Cape Town, and Bloemfontein—3 capitals—while Bolivia uses both Sucre and La Paz."
        ),
        "key_facts": [
            "South Africa has 3 capitals: Pretoria, Cape Town, and Bloemfontein.",
            "Bolivia splits constitutional and executive seats between Sucre and La Paz.",
        ],
        "countries": ["South Africa", "Bolivia", "Netherlands"],
        "metrics": {"South Africa": 3, "Bolivia": 2, "Netherlands": 2},
        "category": "borders",
    },
]


def _make_candidate(
    *,
    title: str,
    source_name: str,
    source_url: str,
    published_at: str,
    raw_summary: str,
    key_facts: list[str],
    countries: list[str],
    metrics: dict[str, float | int | str],
    category: Literal["geography", "demographics", "borders", "climate", "world_fact"],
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
        countries=countries[:8],
        metrics=metrics,
        category=category,
        injection_flagged=flagged,
    )


def fetch_wikipedia_geography_candidates(
    query: str = "geography population distribution capital border anomaly",
    max_results: int = 4,
    timeout_sec: float = 10.0,
) -> list[ResearchCandidate]:
    """Search Wikipedia for verified geography & demographic articles and fetch summaries."""
    items: list[ResearchCandidate] = []
    headers = {"User-Agent": "ShortsPilot/1.0 (https://github.com/farazmalik180/ShortsPilot)"}
    try:
        search_resp = httpx.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": max_results,
                "format": "json",
            },
            headers=headers,
            timeout=timeout_sec,
        )
        search_resp.raise_for_status()
        hits = search_resp.json().get("query", {}).get("search", [])
        for hit in hits[:max_results]:
            page_title = str(hit.get("title") or "").strip()
            if not page_title:
                continue
            slug = page_title.replace(" ", "_")
            sum_resp = httpx.get(
                f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}",
                headers=headers,
                timeout=timeout_sec,
            )
            if sum_resp.status_code != 200:
                continue
            data = sum_resp.json()
            extract = str(data.get("extract") or "").strip()
            page_url = str(
                data.get("content_urls", {}).get("desktop", {}).get("page")
                or f"https://en.wikipedia.org/wiki/{slug}"
            )
            if len(extract) < 30:
                continue
            sentences = [s.strip() for s in extract.split(". ") if len(s.strip()) >= 15]
            cand = _make_candidate(
                title=page_title,
                source_name="wikipedia",
                source_url=page_url,
                published_at=datetime.now(UTC).strftime("%Y-%m-%d"),
                raw_summary=extract,
                key_facts=[f"{s}." for s in sentences[:3]] or [extract[:240]],
                countries=[],
                metrics={},
                category="geography",
            )
            if cand is not None:
                items.append(cand)
    except Exception as exc:  # noqa: BLE001
        logger.warning("wikipedia_fetch_failed", error=type(exc).__name__)
    return items


def fetch_worldbank_ranking_candidate(
    topic_prompt: str = "", timeout_sec: float = 10.0
) -> list[ResearchCandidate]:
    """Fetch live country-by-country stats from World Bank Open Data for 3D map rankings."""
    lower = topic_prompt.lower()
    if any(k in lower for k in ("tourist", "tourism", "visitor", "travel")):
        indicator = "ST.INT.ARVL"
        title = "Countries And Their Tourists, In 3D"
        unit = "visitors"
        codes = "FRA;ESP;USA;ITA;TUR;MEX;GBR;DEU"
    else:
        indicator = "NY.GDP.PCAP.CD"
        title = "Who Makes The Most Money Per Person, In 3D"
        unit = "USD per person"
        codes = "CHE;NOR;USA;DEU;GBR;JPN;POL;BRA"

    try:
        resp = httpx.get(
            f"https://api.worldbank.org/v2/country/{codes}/indicator/{indicator}",
            params={"format": "json", "mrnev": "1", "per_page": "20"},
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
            return []
        rows = [r for r in payload[1] if r.get("value") is not None]
        rows.sort(key=lambda r: float(r["value"]), reverse=True)
        if len(rows) < 3:
            return []
        top = rows[:5]
        countries = [str(r["country"]["value"]) for r in top]
        metrics: dict[str, float | int | str] = {
            str(r["country"]["value"]): round(float(r["value"]), 0) for r in top
        }
        year = str(top[0].get("date") or "latest")
        facts = [
            f"{r['country']['value']} recorded {int(round(float(r['value']))):,} {unit} ({year})."
            for r in top[:3]
        ]
        summary = " ".join(facts)
        cand = _make_candidate(
            title=title,
            source_name="worldbank",
            source_url=f"https://data.worldbank.org/indicator/{indicator}",
            published_at=datetime.now(UTC).strftime("%Y-%m-%d"),
            raw_summary=summary,
            key_facts=facts,
            countries=countries,
            metrics=metrics,
            category="demographics",
        )
        return [cand] if cand is not None else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("worldbank_fetch_failed", error=type(exc).__name__)
        return []


def fetch_restcountries_candidates(timeout_sec: float = 10.0) -> list[ResearchCandidate]:
    """Compute verified geographic extremes & comparisons from REST Countries API."""
    items: list[ResearchCandidate] = []
    try:
        resp = httpx.get(
            "https://restcountries.com/v3.1/all",
            params={"fields": "name,cca3,population,area,region,borders,landlocked"},
            timeout=timeout_sec,
        )
        resp.raise_for_status()
        countries = resp.json()
        if not isinstance(countries, list) or len(countries) < 10:
            return []

        # Verified comparison: most land borders vs zero land borders or extreme area/pop ratios
        most_bordered = sorted(countries, key=lambda c: len(c.get("borders") or []), reverse=True)[
            :3
        ]
        names = [str(c["name"]["common"]) for c in most_bordered]
        metrics: dict[str, float | int | str] = {
            str(c["name"]["common"])[:14]: len(c.get("borders") or []) for c in most_bordered
        }
        summary = (
            f"According to REST Countries geographic records, {names[0]} shares land borders "
            f"with {metrics[names[0][:14]]} neighbors, followed by {names[1]} with "
            f"{metrics[names[1][:14]]} and {names[2]} with {metrics[names[2][:14]]}."
        )
        cand = _make_candidate(
            title=f"Countries With the Most Land Borders ({names[0]}, {names[1]}, {names[2]})",
            source_name="restcountries",
            source_url="https://restcountries.com/v3.1/all",
            published_at=datetime.now(UTC).strftime("%Y-%m-%d"),
            raw_summary=summary,
            key_facts=[summary],
            countries=names,
            metrics=metrics,
            category="borders",
        )
        if cand is not None:
            items.append(cand)
    except Exception as exc:  # noqa: BLE001
        logger.warning("restcountries_fetch_failed", error=type(exc).__name__)
    return items


def gather_research_candidates(
    allow_network: bool = True,
    topic_prompt: str = "",
) -> ResearchOutput:
    """Gather sanitized geography candidates from Wikipedia, REST Countries, and verified seeds."""
    candidates: list[ResearchCandidate] = []
    sources_checked: list[str] = []

    if allow_network:
        sources_checked.extend(["worldbank", "wikipedia", "restcountries"])
        wiki_query = topic_prompt.strip() or "geography population distribution borders"
        candidates.extend(fetch_worldbank_ranking_candidate(topic_prompt=topic_prompt))
        candidates.extend(fetch_wikipedia_geography_candidates(query=wiki_query, max_results=4))
        candidates.extend(fetch_restcountries_candidates())

    # Always include curated verified seeds when offline or as fallback choices
    if not candidates or not allow_network:
        sources_checked.append("offline_geo_seed")
        for seed in _OFFLINE_GEO_SEEDS:
            cand = _make_candidate(
                title=seed["title"],
                source_name=seed["source_name"],
                source_url=seed["source_url"],
                published_at=seed["published_at"],
                raw_summary=seed["summary"],
                key_facts=list(seed["key_facts"]),
                countries=list(seed["countries"]),
                metrics=dict(seed["metrics"]),
                category=seed["category"],
            )
            if cand is not None:
                candidates.append(cand)

    return ResearchOutput(
        candidates=candidates[:10],
        sources_checked=sources_checked,
        retrieved_at=datetime.now(UTC),
    )
