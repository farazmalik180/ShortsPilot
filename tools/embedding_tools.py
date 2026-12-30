"""Lightweight deterministic embedding and near-duplicate topic detection."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Protocol

import numpy as np

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "from",
        "how",
        "in",
        "of",
        "on",
        "or",
        "the",
        "to",
        "using",
        "why",
        "with",
        "ai",
        "agent",
        "agents",
        "llm",
        "llms",
        "model",
        "models",
    }
)


class EmbeddingProvider(Protocol):
    """Swappable embedding provider interface."""

    def embed(self, text: str) -> list[float]:
        """Return an L2-normalized embedding vector for text."""
        ...


class HashingEmbeddingProvider:
    """Deterministic, offline feature-hashing embedder (tokens + char 4-grams)."""

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        normalized = text.lower().strip()
        raw_tokens = _TOKEN_RE.findall(normalized)
        tokens = [t.rstrip("s") if len(t) > 4 else t for t in raw_tokens if t not in _STOPWORDS]
        if not tokens:
            tokens = raw_tokens
        vec = np.zeros(self.dim, dtype=np.float64)

        # Unigrams & bigrams
        for idx, tok in enumerate(tokens):
            self._add_feature(vec, f"w:{tok}", 2.5)
            if idx + 1 < len(tokens):
                self._add_feature(vec, f"b:{tok}_{tokens[idx + 1]}", 0.4)

        # Character 4-grams for morphological robustness without short-syllable collisions
        compact = " ".join(tokens)
        for i in range(max(0, len(compact) - 3)):
            self._add_feature(vec, f"c:{compact[i : i + 4]}", 0.12)

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec = vec / norm
        return [round(float(x), 6) for x in vec]

    def _add_feature(self, vec: np.ndarray, feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        bucket = val % self.dim
        vec[bucket] += weight


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity in [0.0, 1.0] (clamped) for normalized vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    sim = dot / (norm_a * norm_b)
    return max(0.0, min(1.0, sim))


def check_topic_duplication(
    candidate_text: str,
    historical_records: list[tuple[str, str]],
    threshold: float,
    provider: EmbeddingProvider | None = None,
) -> tuple[float, str, bool, list[float]]:
    """Compare candidate against historical (title, embedding_json) pairs.

    Returns (max_similarity, closest_title, passed_dedup, candidate_embedding).
    """
    embedder = provider or HashingEmbeddingProvider()
    cand_vec = embedder.embed(candidate_text)
    max_sim = 0.0
    closest_title = ""

    for title, emb_json in historical_records:
        try:
            hist_vec = json.loads(emb_json)
        except json.JSONDecodeError:
            continue
        if not isinstance(hist_vec, list):
            continue
        sim = cosine_similarity(cand_vec, [float(x) for x in hist_vec])
        if sim > max_sim:
            max_sim = sim
            closest_title = title

    passed = max_sim < threshold
    return round(max_sim, 4), closest_title, passed, cand_vec
