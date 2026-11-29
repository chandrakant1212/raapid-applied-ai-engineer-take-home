"""In-memory hybrid vector + BM25 lexical store using Gemini embeddings and RRF."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import os
import tempfile
from threading import RLock
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import httpx
import numpy as np

from src.schemas import DocumentChunk, RetrievedChunk

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", re.IGNORECASE)
STOPWORDS = frozenset({
    "the", "a", "an", "is", "are", "was", "were", "in", "on", "at", "for",
    "of", "to", "and", "or", "with", "this", "that", "what", "which", "who",
    "how", "does", "do", "can", "be", "has", "have", "had", "from", "by",
})


def tokenize(text: str) -> list[str]:
    """Tokenize text while preserving clinical IDs and ICD-10 codes like E11.22 or SYNTH-PT-101."""
    tokens: list[str] = []
    for raw in TOKEN_RE.findall(text.lower()):
        if raw in STOPWORDS or len(raw) < 2:
            continue
        tokens.append(raw)
        # Also emit sub-parts for hyphenated/dotted clinical tokens so partial matches hit
        if "-" in raw or "." in raw:
            for part in re.split(r"[-.]", raw):
                if len(part) >= 2 and part not in STOPWORDS:
                    tokens.append(part)
    return tokens


class GeminiEmbeddingClient:
    """Minimal REST client for Gemini embedContent with local disk caching."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-embedding-001",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        cache_path: Path | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.cache_path = cache_path
        self.timeout_seconds = timeout_seconds
        self._cache_lock = RLock()
        self._cache: dict[str, list[float]] = self._load_cache()

    def _load_cache(self) -> dict[str, list[float]]:
        if not self.cache_path or not self.cache_path.exists():
            return {}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception as exc:  # pragma: no cover - defensive disk recovery
            logger.warning("Failed to load embedding cache: %s", exc)
        return {}

    def _save_cache(self) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self._cache_lock:
            fd, name = tempfile.mkstemp(dir=self.cache_path.parent, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(self._cache, stream)
                os.replace(name, self.cache_path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)

    def _cache_key(self, text: str, task_type: str) -> str:
        digest = hashlib.sha256(f"{self.model}:{task_type}:{text}".encode("utf-8")).hexdigest()
        return digest

    def embed(self, text: str, task_type: str = "RETRIEVAL_DOCUMENT") -> list[float]:
        """Embed a single text string, using disk cache when available."""
        key = self._cache_key(text, task_type)
        if key in self._cache:
            return self._cache[key]

        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured for embeddings.")

        url = f"{self.base_url}/models/{self.model}:embedContent"
        headers = {
            "Content-Type": "application/json",
            "X-goog-api-key": self.api_key,
        }
        payload = {
            "content": {"parts": [{"text": text}]},
            "taskType": task_type,
        }
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            values = resp.json()["embedding"]["values"]

        with self._cache_lock:
            self._cache[key] = values
            self._save_cache()
        return values


class HybridVectorStore:
    """In-memory dense cosine + BM25 lexical hybrid retriever with RRF fusion."""

    def __init__(
        self,
        chunks: list[DocumentChunk],
        embed_fn: Callable[[str, str], list[float]] | None = None,
    ) -> None:
        self.chunks = chunks
        self.embed_fn = embed_fn
        self._dense_matrix: np.ndarray | None = None
        self.dense_error: str | None = None
        self.known_patient_ids: set[str] = {c.patient_id.upper() for c in chunks if c.patient_id}

        # Precompute BM25 index structures in memory
        self._doc_tokens: list[list[str]] = [tokenize(c.text) for c in chunks]
        self._doc_tfs: list[Counter[str]] = [Counter(toks) for toks in self._doc_tokens]
        self._doc_lens: list[int] = [len(toks) for toks in self._doc_tokens]
        self._avg_dl: float = (
            sum(self._doc_lens) / len(self._doc_lens) if self._doc_lens else 1.0
        )
        df: Counter[str] = Counter()
        for tf in self._doc_tfs:
            for term in tf.keys():
                df[term] += 1
        n_docs = max(1, len(chunks))
        self._idf: dict[str, float] = {
            term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))
            for term, freq in df.items()
        }

        if self.embed_fn and chunks:
            try:
                self._build_dense_index()
            except Exception as exc:  # network / quota / auth failure at startup
                # Degrade to BM25-only instead of refusing to start; telemetry reports the mode
                # and the confidence model treats lexical-only retrieval as a weaker signal.
                self._dense_matrix = None
                self.dense_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Dense index build failed; running in lexical-only mode: %s", exc)

    @property
    def mode(self) -> str:
        return "hybrid" if self._dense_matrix is not None else "lexical_only"

    def _build_dense_index(self) -> None:
        """Compute L2-normalized embedding matrix for all corpus chunks."""
        vectors: list[list[float]] = []
        assert self.embed_fn is not None
        for chunk in self.chunks:
            vectors.append(self.embed_fn(chunk.text, "RETRIEVAL_DOCUMENT"))
        mat = np.array(vectors, dtype=np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        self._dense_matrix = mat / norms

    def _bm25_scores(self, query: str, k1: float = 1.5, b: float = 0.75) -> list[float]:
        q_tokens = tokenize(query)
        scores: list[float] = []
        for idx, tf in enumerate(self._doc_tfs):
            dl = max(1, self._doc_lens[idx])
            score = 0.0
            for term in q_tokens:
                if term not in tf:
                    continue
                idf = self._idf.get(term, 0.0)
                f = tf[term]
                denom = f + k1 * (1.0 - b + b * (dl / self._avg_dl))
                score += idf * ((f * (k1 + 1.0)) / denom)
            scores.append(score)
        return scores

    def _dense_scores(self, query: str) -> list[float]:
        if self._dense_matrix is None or self.embed_fn is None:
            return [0.0] * len(self.chunks)
        q_vec = np.array(self.embed_fn(query, "RETRIEVAL_QUERY"), dtype=np.float32)
        q_norm = float(np.linalg.norm(q_vec))
        if q_norm > 0:
            q_vec = q_vec / q_norm
        sims = (self._dense_matrix @ q_vec).tolist()
        return [max(0.0, float(s)) for s in sims]

    def search(
        self,
        query: str,
        top_k: int = 6,
        min_dense_score: float = 0.65,
        min_lexical_score: float = 1.0,
        max_chunks_per_doc: int = 3,
    ) -> tuple[list[RetrievedChunk], dict[str, Any]]:
        """Retrieve relevant chunks using dense + BM25 RRF fusion and relevance gating.

        Patient scoping: if the query names one or more synthetic patient IDs, chart notes for
        *other* patients are excluded outright (a ranking boost alone still lets a neighbouring
        patient's chart leak into context - a cross-patient contamination risk). Policies and
        guidelines remain eligible. Patient IDs that are not in the corpus are reported in
        ``diagnostics["unknown_patient_ids"]`` so the caller can refuse deterministically.

        Returns (selected_chunks, diagnostics).
        """
        patient_mentions = set(re.findall(r"SYNTH-PT-\d+", query.upper()))
        unknown_patients = sorted(patient_mentions - self.known_patient_ids)
        if not self.chunks:
            return [], {
                "top_dense": 0.0, "top_lexical": 0.0, "top_coverage": 0.0,
                "dense_available": 0.0, "passed_gate": 0.0, "unknown_patient_ids": unknown_patients,
            }

        lexical = self._bm25_scores(query)
        try:
            dense = self._dense_scores(query)
            dense_available = self._dense_matrix is not None
        except Exception as exc:
            logger.warning("Dense embedding query failed; degrading to BM25 lexical mode: %s", exc)
            dense = [0.0] * len(self.chunks)
            dense_available = False

        n = len(self.chunks)
        q_unique = set(tokenize(query))
        coverages = [
            (len(q_unique.intersection(tf.keys())) / len(q_unique)) if q_unique else 0.0
            for tf in self._doc_tfs
        ]
        dense_order = sorted(range(n), key=lambda i: dense[i], reverse=True)
        lex_order = sorted(range(n), key=lambda i: lexical[i], reverse=True)
        dense_rank = {idx: rank + 1 for rank, idx in enumerate(dense_order)}
        lex_rank = {idx: rank + 1 for rank, idx in enumerate(lex_order)}

        # Boost chunks matching explicitly mentioned patient IDs or policy IDs
        policy_mentions = set(re.findall(r"(?:PAY-POL|POL-HCC|POL-COD|COMP)-\d+", query.upper()))

        candidates: list[RetrievedChunk] = []
        in_scope: list[int] = []
        rrf_k = 20.0
        for idx, chunk in enumerate(self.chunks):
            if (
                patient_mentions
                and chunk.patient_id
                and chunk.patient_id.upper() not in patient_mentions
            ):
                continue  # hard patient scoping (see docstring)
            in_scope.append(idx)
            rrf = 0.0
            if dense_available:
                rrf += 1.2 / (rrf_k + dense_rank[idx])
            if lexical[idx] > 0:
                rrf += 1.0 / (rrf_k + lex_rank[idx])
            if patient_mentions and chunk.patient_id and chunk.patient_id.upper() in patient_mentions:
                rrf += 0.040
            if policy_mentions and chunk.policy_id and chunk.policy_id.upper() in policy_mentions:
                rrf += 0.055
            candidates.append(
                RetrievedChunk(
                    chunk=chunk,
                    dense_score=round(dense[idx], 4),
                    lexical_score=round(lexical[idx], 4),
                    rrf_score=round(rrf, 5),
                )
            )

        candidates.sort(key=lambda item: item.rrf_score, reverse=True)
        # Gate on in-scope chunks only, so another patient's chart can't make a query "pass"
        top_dense = max((dense[i] for i in in_scope), default=0.0)
        top_lex = max((lexical[i] for i in in_scope), default=0.0)
        top_coverage = max((coverages[i] for i in in_scope), default=0.0)

        # Relevance gate: reject out-of-corpus queries when BOTH dense and lexical signals are weak
        if dense_available:
            passed = (top_dense >= min_dense_score) or (
                top_lex >= min_lexical_score * 3.5 and top_coverage >= 0.30 and top_dense >= 0.50
            )
        else:
            passed = (top_lex >= min_lexical_score) and (top_coverage >= 0.25)

        diagnostics: dict[str, Any] = {
            "top_dense": round(top_dense, 4),
            "top_lexical": round(top_lex, 4),
            "top_coverage": round(top_coverage, 4),
            "dense_available": 1.0 if dense_available else 0.0,
            "passed_gate": 1.0 if passed else 0.0,
            "unknown_patient_ids": unknown_patients,
        }
        if not passed:
            return [], diagnostics

        # Filter out weak tail chunks and enforce per-document diversity for multi-doc synthesis
        filtered: list[RetrievedChunk] = []
        per_doc_counts: Counter[str] = Counter()
        for item in candidates:
            if len(filtered) >= top_k:
                break
            if per_doc_counts[item.chunk.doc_id] >= max_chunks_per_doc:
                continue
            if dense_available and item.dense_score < max(0.50, min_dense_score - 0.12) and item.lexical_score == 0.0:
                continue
            if not dense_available and item.lexical_score <= 0.0:
                continue
            filtered.append(item)
            per_doc_counts[item.chunk.doc_id] += 1

        return filtered, diagnostics
