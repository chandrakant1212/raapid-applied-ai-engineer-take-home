"""Pipeline + FastAPI integration tests (offline: the LLM is replaced with deterministic fakes)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.agent.gemini_client import AgentRunState, GeminiClientError
from src.agent.pipeline import ClinicalGroundedService
from src.api import _service_holder, app
from src.config import get_settings
from src.schemas import QueryRequest
from src.tools.clinical_tools import execute_tool_with_timeout


@pytest.fixture()
def svc() -> ClinicalGroundedService:
    return ClinicalGroundedService(settings=get_settings(), use_embeddings=False)


def _doc01_ap(svc: ClinicalGroundedService):
    return next(c for c in svc.chunks if c.doc_id.startswith("doc_01") and c.section == "ASSESSMENT AND PLAN")


def _fake_run(raw_text: str, tools: list[tuple[str, dict]] | None = None, seen_prompts: list[str] | None = None):
    def run(**kw):
        state: AgentRunState = kw["state"]
        if seen_prompts is not None:
            seen_prompts.append(kw["user_prompt"])
        for name, args in tools or []:
            state.tool_trace.append(execute_tool_with_timeout(name, args)[1])
        state.raw_text = raw_text
        state.input_tokens, state.output_tokens, state.llm_calls = 300, 45, 2
        state.model_used, state.finish_reason = "mock-gemini", "STOP"
        return state
    return run


def test_out_of_corpus_query_refused_without_llm_call(svc) -> None:
    svc.llm.run_with_tools = lambda **_: pytest.fail("LLM must not be called")  # type: ignore[assignment]
    resp = svc.answer_query(QueryRequest(
        query="What is the Medicare reimbursement fee schedule for robotic knee arthroplasty in Florida?"))
    assert resp.status == "refused_insufficient_context"
    assert resp.human_review_required and resp.confidence == 0.0
    assert resp.telemetry.total_tokens == 0 and resp.telemetry.llm_calls == 0
    assert "EMPTY_OR_LOW_RELEVANCE_RETRIEVAL" in resp.guardrail_flags


def test_unknown_patient_refused_without_llm_call(svc) -> None:
    svc.llm.run_with_tools = lambda **_: pytest.fail("LLM must not be called")  # type: ignore[assignment]
    resp = svc.answer_query(QueryRequest(query="Which type 2 diabetes and CKD codes apply to SYNTH-PT-999?"))
    assert resp.status == "refused_insufficient_context"
    assert "UNKNOWN_PATIENT_ID" in resp.guardrail_flags


def test_phi_is_redacted_before_llm_and_in_response(svc) -> None:
    chunk = _doc01_ap(svc)
    prompts: list[str] = []
    body = {
        "status": "answered", "answer": f"Diabetic CKD stage 3a [{chunk.chunk_id}].",
        "citations": [{"chunk_id": chunk.chunk_id, "quote": "Persistent Stage 3a CKD secondary to Type 2 Diabetes"}],
        "suggested_codes": [], "confidence": 0.9, "missing_information": [], "reasoning_summary": "t",
    }
    svc.llm.run_with_tools = _fake_run(json.dumps(body), seen_prompts=prompts)  # type: ignore[assignment]
    resp = svc.answer_query(QueryRequest(
        query="SYNTH-PT-101 (SSN 123-45-6789) type 2 diabetes chronic kidney disease stage?"))
    assert "123-45-6789" not in prompts[0] and "[REDACTED_SSN]" in prompts[0]
    assert "123-45-6789" not in resp.query
    assert "PHI_PRECHECK_SSN" in resp.guardrail_flags and resp.human_review_required


def test_tool_timeout_end_to_end_routes_to_review(svc) -> None:
    chunk = _doc01_ap(svc)
    body = {
        "status": "answered", "answer": f"E11.22 likely [{chunk.chunk_id}].",
        "citations": [{"chunk_id": chunk.chunk_id, "quote": "Persistent Stage 3a CKD secondary to Type 2 Diabetes"}],
        "suggested_codes": [], "confidence": 0.9, "missing_information": [], "reasoning_summary": "t",
    }

    def run(**kw):
        state = kw["state"]
        _, trace = execute_tool_with_timeout("lookup_icd10_hcc", {"code_or_term": "E11.22"},
                                             timeout_seconds=0.05, simulate_timeout=kw["simulate_tool_timeout"])
        state.tool_trace.append(trace)
        state.raw_text, state.model_used, state.llm_calls = json.dumps(body), "mock", 2
        return state

    svc.llm.run_with_tools = run  # type: ignore[assignment]
    resp = svc.answer_query(QueryRequest(query="SYNTH-PT-101 type 2 diabetes CKD E11.22", simulate_tool_timeout=True))
    assert resp.status == "partial_information"
    assert resp.tool_calls_executed[0].status == "timeout"
    assert "TOOL_EXECUTION_DEGRADED" in resp.guardrail_flags and resp.confidence <= 0.6


def test_llm_outage_fails_closed_but_keeps_audit_trail(svc) -> None:
    def run(**kw):
        state = kw["state"]
        state.tool_trace.append(execute_tool_with_timeout("lookup_icd10_hcc", {"code_or_term": "E11.22"})[1])
        state.input_tokens, state.llm_calls, state.model_used = 500, 1, "mock"
        raise GeminiClientError("All Gemini generation attempts failed: HTTP 503")

    svc.llm.run_with_tools = run  # type: ignore[assignment]
    resp = svc.answer_query(QueryRequest(query="SYNTH-PT-101 type 2 diabetes chronic kidney disease"))
    assert resp.status == "error" and resp.human_review_required
    assert "PIPELINE_ERROR_FALLBACK" in resp.guardrail_flags
    assert [t.tool_name for t in resp.tool_calls_executed] == ["lookup_icd10_hcc"]
    assert resp.telemetry.input_tokens == 500


def test_fastapi_endpoints_and_repair_flow(svc, monkeypatch) -> None:
    chunk = _doc01_ap(svc)
    repaired = {
        "status": "answered", "answer": f"Verified diabetes CKD documentation [{chunk.chunk_id}].",
        "citations": [{"chunk_id": chunk.chunk_id, "doc_id": chunk.doc_id, "section": chunk.section,
                       "quote": "Persistent Stage 3a CKD secondary to Type 2 Diabetes"}],
        "suggested_codes": [], "confidence": 0.88, "missing_information": [], "reasoning_summary": "Repaired.",
    }
    calls = {"repair": 0}

    def fake_repair(**kw):
        calls["repair"] += 1
        assert kw["response_schema"]["properties"]["status"]  # repair is schema-constrained
        return json.dumps(repaired), {"input_tokens": 180, "output_tokens": 90}

    svc.llm.run_with_tools = _fake_run('{"status": "answered", "answer": "Truncated malformed JSON...')  # type: ignore[assignment]
    svc.llm.repair_json = fake_repair  # type: ignore[assignment]
    _service_holder["service"] = svc
    client = TestClient(app)

    assert client.get("/", follow_redirects=False).headers["location"] == "/docs"
    health = client.get("/v1/health").json()
    assert health["indexed_chunks"] == len(svc.chunks) and health["retrieval_mode"] == "lexical_only"
    assert len(client.get("/v1/corpus").json()["documents"]) == 8

    data = client.post("/v1/query", json={"query": "Summarize SYNTH-PT-101 diabetes and kidney findings"}).json()
    assert data["status"] == "answered" and calls["repair"] == 1
    assert data["telemetry"]["repair_attempts"] == 1
    assert data["telemetry"]["total_tokens"] == 300 + 45 + 180 + 90
    assert data["citations"][0]["quote_verified"] is True
    assert data["confidence_breakdown"]["llm_self_reported"] == 0.88

    monkeypatch.setenv("SERVICE_API_KEY", "s3cret")
    assert client.post("/v1/query", json={"query": "SYNTH-PT-101 diabetes"}).status_code == 401
    assert client.post("/v1/query", json={"query": "SYNTH-PT-101 diabetes"},
                       headers={"X-API-Key": "s3cret"}).status_code == 200
