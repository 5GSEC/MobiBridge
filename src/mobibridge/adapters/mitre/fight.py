"""MITRE FiGHT techniques from the published JSON export.

Search is keyword-based by default (no extra dependencies). With an embedder
(e.g. `SentenceTransformerEmbedder`, extra "semantic") it ranks by cosine
similarity; the model is loaded once and corpus embeddings are cached.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from ...models import ScoredTechnique, Technique

Embedder = Callable[[Sequence[str]], Sequence[Sequence[float]]]

STOPWORDS = frozenset(
    "the a an and or of to in on for with by from is are be as at this that its it "
    "can may which their into via".split()
)


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 2 and t not in STOPWORDS]


def technique_from_fight(technique_id: str, raw: dict) -> Technique:
    tactics = raw.get("Tactics") or []
    if isinstance(tactics, str):
        tactics = [t.strip() for t in tactics.split(",") if t.strip()]
    known = {"Name", "Description", "Tactics", "Platform"}
    return Technique(
        id=technique_id,
        name=raw.get("Name", ""),
        description=raw.get("Description", ""),
        tactics=tactics,
        platform=raw.get("Platform"),
        details={k: v for k, v in raw.items() if k not in known},
    )


def search_text(t: Technique) -> str:
    procedures = " ".join(
        f"{p.get('name', '')}: {p.get('description', '')}"
        for p in t.details.get("Procedure Examples", []) or []
        if isinstance(p, dict)
    )
    return f"{t.name}. {t.description}. Tactics: {', '.join(t.tactics)}. {procedures}"


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str = "all-MiniLM-L6-v2"):
        from sentence_transformers import SentenceTransformer  # extra: semantic

        self.model = SentenceTransformer(model_name)

    def __call__(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return self.model.encode(list(texts), normalize_embeddings=True).tolist()


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class FightKnowledge:
    def __init__(self, fight_json: Path, embedder: Embedder | None = None):
        self.path = Path(fight_json)
        self.embedder = embedder
        self._techniques: dict[str, Technique] | None = None
        self._embeddings: list[Sequence[float]] | None = None
        self._doc_tokens: list[Counter[str]] | None = None
        self._idf: dict[str, float] = {}

    def _load(self) -> dict[str, Technique]:
        if self._techniques is None:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._techniques = {tid: technique_from_fight(tid, obj) for tid, obj in raw.items()}
        return self._techniques

    def all(self) -> list[Technique]:
        return list(self._load().values())

    def technique(self, technique_id: str) -> Technique | None:
        return self._load().get(technique_id.strip().upper())

    def search(self, text: str, top_k: int = 5) -> list[ScoredTechnique]:
        techniques = self.all()
        if not techniques or not text.strip():
            return []
        scores = self._semantic(text) if self.embedder else self._keyword(text)
        ranked = sorted(zip(techniques, scores, strict=True), key=lambda p: p[1], reverse=True)
        return [ScoredTechnique(technique=t, score=round(s, 4)) for t, s in ranked[:top_k] if s > 0]

    def _keyword(self, text: str) -> list[float]:
        if self._doc_tokens is None:
            self._doc_tokens = [Counter(tokens(search_text(t))) for t in self.all()]
            n = len(self._doc_tokens)
            df = Counter(tok for doc in self._doc_tokens for tok in doc)
            self._idf = {tok: math.log(1 + n / count) for tok, count in df.items()}
        query = set(tokens(text))
        return [
            sum(self._idf[t] for t in query if t in doc) / math.sqrt(1 + len(doc))
            for doc in self._doc_tokens
        ]

    def _semantic(self, text: str) -> list[float]:
        assert self.embedder is not None
        if self._embeddings is None:
            self._embeddings = list(self.embedder([search_text(t) for t in self.all()]))
        query = self.embedder([text])[0]
        return [_cosine(query, e) for e in self._embeddings]
