"""FastAPI micro-service exposing grounded clinical RAG & risk-adjustment endpoints."""

from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse

from src.agent.pipeline import ClinicalGroundedService
from src.config import get_settings
from src.schemas import GroundedClinicalResponse, QueryRequest

_service_holder: dict[str, ClinicalGroundedService] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    if os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError("Production mode is disabled: synthetic tools and regex de-identification require replacement and validation.")
    _service_holder["service"] = ClinicalGroundedService(settings=settings, use_embeddings=True)
    yield
    _service_holder.clear()


app = FastAPI(
    title="RAAPID Grounded Clinical & Risk-Adjustment Micro-Service",
    version="1.0.0",
    description=(
        "Grounded RAG micro-service with hybrid vector+BM25 retrieval, real tool calling, "
        "JSON schema validation/repair, and COMP-009 HITL guardrails."
    ),
    lifespan=lifespan,
)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Optional shared-secret auth: enforced only when SERVICE_API_KEY is set.

    A stand-in for the OIDC/RBAC layer described in docs/TASK2_WRITTEN_ANSWERS.md; it keeps the
    demo frictionless locally while making an unauthenticated deployment an explicit choice.
    """
    expected = os.getenv("SERVICE_API_KEY")
    if expected and not (x_api_key and secrets.compare_digest(x_api_key, expected)):
        raise HTTPException(status_code=401, detail="Missing or invalid X-API-Key header")


def _get_service() -> ClinicalGroundedService:
    svc = _service_holder.get("service")
    if svc is None:
        svc = ClinicalGroundedService(settings=get_settings(), use_embeddings=True)
        _service_holder["service"] = svc
    return svc


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """Redirect browser root requests to interactive OpenAPI documentation."""
    return RedirectResponse(url="/docs")


@app.get("/v1/health")
def health() -> dict[str, Any]:
    svc = _get_service()
    return {
        "status": "ok",
        "primary_model": svc.settings.primary_model,
        "fallback_models": svc.settings.fallback_model_list,
        "embedding_model": svc.settings.embedding_model,
        "retrieval_mode": svc.vector_store.mode,
        "dense_index_degraded": bool(svc.vector_store.dense_error),
        "prompt_version": svc.settings.prompt_version,
        "indexed_chunks": len(svc.chunks),
    }


@app.get("/v1/corpus", dependencies=[Depends(require_api_key)])
def list_corpus() -> dict[str, Any]:
    svc = _get_service()
    docs: dict[str, dict[str, Any]] = {}
    for ch in svc.chunks:
        entry = docs.setdefault(
            ch.doc_id,
            {
                "doc_id": ch.doc_id,
                "doc_type": ch.doc_type,
                "patient_id": ch.patient_id,
                "policy_id": ch.policy_id,
                "chunk_count": 0,
            },
        )
        entry["chunk_count"] += 1
    return {"documents": list(docs.values()), "total_chunks": len(svc.chunks)}


@app.post("/v1/query", response_model=GroundedClinicalResponse, dependencies=[Depends(require_api_key)])
def query_service(request: QueryRequest) -> GroundedClinicalResponse:
    svc = _get_service()
    try:
        return svc.answer_query(request)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
