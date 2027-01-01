"""Semantic & deterministic concept-normalized embeddings for near-duplicate topic blocking."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from typing import Protocol

import numpy as np
import structlog

logger = structlog.get_logger(__name__)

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
        "what",
        "which",
        "where",
        "most",
        "country",
        "countries",
        "world",
        "3d",
    }
)

# Canonical concept buckets so paraphrases ("tourists" vs "travelers") align semantically
_CONCEPT_MAP: dict[str, str] = {
    "tourist": "concept:tourism",
    "tourists": "concept:tourism",
    "tourism": "concept:tourism",
    "visitor": "concept:tourism",
    "visitors": "concept:tourism",
    "traveler": "concept:tourism",
    "travelers": "concept:tourism",
    "vacation": "concept:tourism",
    "vacationers": "concept:tourism",
    "gdp": "concept:wealth",
    "income": "concept:wealth",
    "money": "concept:wealth",
    "rich": "concept:wealth",
    "richest": "concept:wealth",
    "wealth": "concept:wealth",
    "wealthy": "concept:wealth",
    "salary": "concept:wealth",
    "earn": "concept:wealth",
    "earnings": "concept:wealth",
    "population": "concept:population",
    "people": "concept:population",
    "citizen": "concept:population",
    "citizens": "concept:population",
    "resident": "concept:population",
    "residents": "concept:population",
    "inhabitant": "concept:population",
    "inhabitants": "concept:population",
    "dense": "concept:density",
    "density": "concept:density",
    "crowded": "concept:density",
    "concentrate": "concept:density",
    "concentrated": "concept:density",
    "border": "concept:borders",
    "borders": "concept:borders",
    "frontier": "concept:borders",
    "neighbor": "concept:borders",
    "neighbors": "concept:borders",
    "capital": "concept:capitals",
    "capitals": "concept:capitals",
}


class EmbeddingProvider(Protocol):
    """Swappable embedding provider interface."""

    def embed(self, text: str) -> list[float]:
        """Return an L2-normalized embedding vector for text."""
        ...


class HashingEmbeddingProvider:
    """Deterministic offline concept-aware feature-hashing embedder."""

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim

    def embed(self, text: str) -> list[float]:
        normalized = text.lower().strip()
        raw_tokens = _TOKEN_RE.findall(normalized)
        tokens = [t.rstrip("s") if len(t) > 4 else t for t in raw_tokens if t not in _STOPWORDS]
        if not tokens:
            tokens = raw_tokens
        vec = np.zeros(self.dim, dtype=np.float64)

        for idx, tok in enumerate(tokens):
            self._add_feature(vec, f"w:{tok}", 2.0)
            concept = _CONCEPT_MAP.get(tok) or _CONCEPT_MAP.get(
                raw_tokens[idx] if idx < len(raw_tokens) else ""
            )
            if concept:
                self._add_feature(vec, concept, 5.5)
            if idx + 1 < len(tokens):
                self._add_feature(vec, f"b:{tok}_{tokens[idx + 1]}", 0.35)

        for raw_t in raw_tokens:
            if raw_t in _CONCEPT_MAP:
                self._add_feature(vec, _CONCEPT_MAP[raw_t], 2.5)

        compact = " ".join(tokens)
        for i in range(max(0, len(compact) - 3)):
            self._add_feature(vec, f"c:{compact[i : i + 4]}", 0.10)

        norm = float(np.linalg.norm(vec))
        if norm > 0.0:
            vec = vec / norm
        return [round(float(x), 6) for x in vec]

    def _add_feature(self, vec: np.ndarray, feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        bucket = val % self.dim
        vec[bucket] += weight


class HuggingFaceSemanticEmbeddingProvider:
    """True neural sentence embeddings via HF Inference (BAAI/bge-small-en-v1.5) with fallback."""

    def __init__(
        self,
        model_id: str = "BAAI/bge-small-en-v1.5",
        token: str | None = None,
    ) -> None:
        self.model_id = model_id
        self.token = (token or os.environ.get("HF_TOKEN", "")).strip()
        self._fallback = HashingEmbeddingProvider()

    def embed(self, text: str) -> list[float]:
        if not self.token:
            return self._fallback.embed(text)
        try:
            from huggingface_hub import InferenceClient

            client = InferenceClient(token=self.token, timeout=10.0)
            raw = client.feature_extraction(text[:512], model=self.model_id)
            arr = np.asarray(raw, dtype=np.float64)
            if arr.ndim == 2:
                arr = arr.mean(axis=0)
            norm = float(np.linalg.norm(arr))
            if norm > 0.0:
                arr = arr / norm
                return [round(float(x), 6) for x in arr]
        except Exception as exc:  # noqa: BLE001
            logger.warning("hf_semantic_embed_fallback", error=type(exc).__name__)
        return self._fallback.embed(text)


def get_embedding_provider(*, allow_network: bool = False) -> EmbeddingProvider:
    """Return HF neural embeddings when token + network are enabled, else concept hashing."""
    if allow_network and os.environ.get("HF_TOKEN", "").strip():
        return HuggingFaceSemanticEmbeddingProvider()
    return HashingEmbeddingProvider()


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

    Re-embeds historical titles automatically if vector dimensions changed across providers.
    """
    embedder = provider or HashingEmbeddingProvider()
    cand_vec = embedder.embed(candidate_text)
    max_sim = 0.0
    closest_title = ""

    for title, emb_json in historical_records:
        hist_vec: list[float] | None = None
        try:
            parsed = json.loads(emb_json)
            if isinstance(parsed, list) and len(parsed) == len(cand_vec):
                hist_vec = [float(x) for x in parsed]
        except json.JSONDecodeError:
            hist_vec = None
        if hist_vec is None:
            hist_vec = embedder.embed(title)
        sim = cosine_similarity(cand_vec, hist_vec)
        if sim > max_sim:
            max_sim = sim
            closest_title = title

    passed = max_sim < threshold
    return round(max_sim, 4), closest_title, passed, cand_vec
