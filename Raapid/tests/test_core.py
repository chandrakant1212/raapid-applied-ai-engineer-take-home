"""Offline unit tests: chunking, retrieval scoping, tools, parsing/repair, guardrails, client."""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import pytest

from src.agent.output_parser import (
    SchemaRepairError,
    extract_json_text,
    llm_response_json_schema,
    parse_and_validate_payload,
    parse_with_repair,
)
from src.guardrails.checker import apply_guardrails, redact_phi, scan_for_phi_patterns, verify_quote
from src.rag.chunker import chunk_document, load_corpus_chunks, pack_chunks_within_budget
from src.rag.vector_store import HybridVectorStore
from src.schemas import (
    CitationItem,
    LLMGroundedPayload,
    RetrievedChunk,
    SuggestedCodeItem,
    ToolTraceItem,
)
from src.tools.clinical_tools import (
    calculate_clinical_score,
    check_payer_eligibility,
    execute_tool_with_timeout,
    lookup_icd10_hcc,
)

CORPUS_DIR = Path(__file__).resolve().parent.parent / "data" / "corpus"
CHUNKS = load_corpus_chunks(CORPUS_DIR)


def _chunk(doc_prefix: str, section: str):
    return next(c for c in CHUNKS if c.doc_id.startswith(doc_prefix) and c.section == section)


def _retrieved(*chunks) -> list[RetrievedChunk]:
    return [RetrievedChunk(chunk=c, dense_score=0.78, lexical_score=3.0, rrf_score=0.05) for c in chunks]


def _lookup_trace(*codes: str) -> list[ToolTraceItem]:
    traces = []
    for code in codes:
        raw = lookup_icd10_hcc(code)
        traces.append(ToolTraceItem(tool_name="lookup_icd10_hcc", arguments={"code_or_term": code},
                                    status="success", duration_ms=1.0, raw_result=raw))
    return traces


HYBRID_DIAG = {"dense_available": 1.0, "top_dense": 0.78, "top_coverage": 0.6}


# --------------------------------------------------------------------------------------
# Chunking
# --------------------------------------------------------------------------------------
def test_chunker_preserves_sections_and_metadata() -> None:
    assert len(CHUNKS) >= 20
    doc1 = [c for c in CHUNKS if c.doc_id == "doc_01_chart_note_diabetes_ckd"]
    assert doc1 and all(c.patient_id == "SYNTH-PT-101" for c in doc1)
    assert any(c.section == "ASSESSMENT AND PLAN" for c in doc1)
    # Provenance header is embedded with the text so patient/section scope never detaches
    assert all(c.text.startswith(f"[{c.chunk_id} |") for c in CHUNKS)


def test_oversized_section_is_split_with_overlap(tmp_path: Path) -> None:
    para = "Monitor: HbA1c reviewed and eGFR trended over twelve months with stable values. "
    body = "\n\n".join(f"Paragraph {i}. " + para * 3 for i in range(8))
    doc = tmp_path / "long.md"
    doc.write_text(f"# Long note\nDocument ID: long_doc\nDocument Type: chart_note\n\n## PLAN\n{body}\n")
    chunks = [c for c in chunk_document(doc, target_chars=600, overlap_chars=120) if c.section == "PLAN"]
    assert len(chunks) > 1
    assert all(len(c.raw_text) <= 600 + 120 + 2 for c in chunks)
    # Consecutive chunks share overlapping text so a sentence on the boundary is never lost
    assert chunks[0].raw_text[-60:].strip()[:30] in chunks[1].raw_text


def test_budget_packer_prevents_context_overflow() -> None:
    packed, truncated = pack_chunks_within_budget(_retrieved(*CHUNKS), max_context_tokens=500)
    assert truncated is True
    assert sum(item.chunk.token_estimate for item in packed) <= 500


# --------------------------------------------------------------------------------------
# Retrieval
# --------------------------------------------------------------------------------------
def test_lexical_gate_rejects_out_of_corpus_query() -> None:
    store = HybridVectorStore(CHUNKS, embed_fn=None)
    results, diag = store.search(
        "What is the 2026 CMS Medicare reimbursement dollar rate for robotic knee arthroplasty in Florida?",
        top_k=4, min_lexical_score=2.5,
    )
    assert results == [] and diag["passed_gate"] == 0.0


def test_patient_scoping_excludes_other_patients_charts() -> None:
    store = HybridVectorStore(CHUNKS, embed_fn=None)
    results, _ = store.search("SYNTH-PT-102 heart failure COPD diabetes CKD malnutrition codes", top_k=10)
    patients = {r.chunk.patient_id for r in results if r.chunk.patient_id}
    assert patients == {"SYNTH-PT-102"}


def test_unknown_patient_is_reported() -> None:
    store = HybridVectorStore(CHUNKS, embed_fn=None)
    _, diag = store.search("Which diabetes codes apply to SYNTH-PT-999?", top_k=5)
    assert diag["unknown_patient_ids"] == ["SYNTH-PT-999"]


def test_embedding_failure_at_startup_degrades_to_lexical() -> None:
    def broken_embed(_text: str, _task: str) -> list[float]:
        raise httpx.ConnectError("network down")

    store = HybridVectorStore(CHUNKS, embed_fn=broken_embed)
    assert store.mode == "lexical_only" and "ConnectError" in (store.dense_error or "")
    results, diag = store.search("SYNTH-PT-101 type 2 diabetes chronic kidney disease eGFR", top_k=4)
    assert results and diag["dense_available"] == 0.0


# --------------------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------------------
def test_tools_icd10_eligibility_and_raf_hierarchy() -> None:
    assert lookup_icd10_hcc("E11.22")["matches"][0]["hcc_v28"] == "HCC 37"
    assert lookup_icd10_hcc("chronic systolic heart failure")["matches"][0]["icd10_code"] == "I50.22"
    assert check_payer_eligibility("SYNTH-PT-101", "CGM_E2103")["insulin_claims_last_180_days"] is False
    assert calculate_clinical_score("ckd_stage", {"egfr": 52})["icd10_code"] == "N18.31"
    raf = calculate_clinical_score("raf_total", {"icd10_codes": ["E11.22", "E11.9", "I50.22"]})
    assert "HCC 38" in raf["suppressed_hccs"] and "HCC 37" in raf["active_hccs"]
    assert raf["disease_raf_sum"] == round(0.166 + 0.360, 3)


def test_tool_timeout_returns_promptly() -> None:
    t0 = time.perf_counter()
    payload, trace = execute_tool_with_timeout(
        "lookup_icd10_hcc", {"code_or_term": "E11.22"}, timeout_seconds=0.2, simulate_timeout=True
    )
    elapsed = time.perf_counter() - t0
    assert payload["status"] == "timeout" and trace.status == "timeout"
    # Regression: a `with ThreadPoolExecutor()` block blocked until the hung tool finished.
    assert elapsed < 0.5, f"timeout did not return promptly ({elapsed:.2f}s)"


def test_tool_bad_arguments_become_structured_error() -> None:
    payload, trace = execute_tool_with_timeout("calculate_clinical_score", {"metric": "bmi", "inputs": {}})
    assert payload["status"] == "error" and trace.status == "error" and "KeyError" in trace.result_summary
    payload, trace = execute_tool_with_timeout("drop_database", {})
    assert trace.status == "error" and "Unknown tool" in payload["error"]


# --------------------------------------------------------------------------------------
# Parsing & repair
# --------------------------------------------------------------------------------------
VALID = {
    "status": "answered",
    "answer": "Diabetic CKD documented.",
    "citations": [],
    "suggested_codes": [],
    "confidence": 0.9,
    "missing_information": [],
    "reasoning_summary": "trace",
}


def test_extract_json_ignores_fences_and_trailing_braces() -> None:
    raw = "```json\n" + json.dumps(VALID) + "\n```\nNote: see {appendix} for details."
    assert json.loads(extract_json_text(raw)) == VALID
    raw2 = "Here is the answer: " + json.dumps(VALID) + " (any {questions}?)"
    assert json.loads(extract_json_text(raw2)) == VALID


def test_percentage_confidence_is_coerced_not_rejected() -> None:
    for raw_conf, expected in [(92, 0.92), ("85%", 0.85), ("0.4", 0.4), (-3, 0.0)]:
        payload = parse_and_validate_payload(json.dumps({**VALID, "confidence": raw_conf}))
        assert payload.confidence == expected


def test_unexpected_fields_ignored_and_null_hcc_normalised() -> None:
    code = {"icd10_code": " n18.31 ", "description": "CKD 3a", "hcc_v28": "null", "raf_weight": 0.0,
            "meat_verified": True, "status_flag": "confirmed_active", "rationale": "eGFR 52", "debug": 1}
    payload = parse_and_validate_payload(json.dumps({**VALID, "suggested_codes": [code], "model_notes": "x"}))
    assert payload.suggested_codes[0].icd10_code == "N18.31"
    assert payload.suggested_codes[0].hcc_v28 is None


def test_repair_recovers_from_truncated_json() -> None:
    prompts: list[str] = []

    def repair(prompt: str):
        prompts.append(prompt)
        return json.dumps(VALID), {"input_tokens": 120, "output_tokens": 80}

    parsed, attempts, usage = parse_with_repair('{"status": "answered", "answer": "Trunc', repair, truncated=True)
    assert parsed.status == "answered" and attempts == 1
    assert usage == {"input_tokens": 120, "output_tokens": 80, "llm_calls": 1}
    assert "SHORTER" in prompts[0]


def test_repair_feeds_back_validation_error_and_gives_up_cleanly() -> None:
    bad = json.dumps({**VALID, "status": "maybe"})
    seen: list[str] = []

    def repair(prompt: str):
        seen.append(prompt)
        return bad, {"input_tokens": 10, "output_tokens": 5}

    with pytest.raises(SchemaRepairError) as exc:
        parse_with_repair(bad, repair, max_repair_attempts=2)
    assert exc.value.attempts == 2 and exc.value.usage["llm_calls"] == 2
    assert "status" in seen[0] and "literal_error" in seen[0]


def test_response_schema_excludes_guardrail_owned_fields() -> None:
    text = json.dumps(llm_response_json_schema())
    assert "quote_verified" not in text and "verified_by_tool" not in text
    assert "status_flag" in text


# --------------------------------------------------------------------------------------
# Guardrails
# --------------------------------------------------------------------------------------
def test_verify_quote_accepts_verbatim_and_rejects_invented() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    assert verify_quote("Persistent Stage 3a CKD secondary to Type 2 Diabetes", chunk.raw_text)
    assert verify_quote("persistent   stage 3a ckd secondary to type 2 diabetes.", chunk.raw_text)
    assert not verify_quote("Patient started on insulin glargine 20 units nightly", chunk.raw_text)


def test_guardrails_strip_fabricated_citations_and_fix_answer_text() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered",
        answer=f"Diabetic CKD [{chunk.chunk_id}]. Insulin started [doc_99_fake#c07].",
        citations=[
            CitationItem(chunk_id=chunk.chunk_id, quote="Persistent Stage 3a CKD secondary to Type 2 Diabetes"),
            CitationItem(chunk_id="doc_99_fake#c07", quote="invented"),
        ],
        confidence=0.95, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), [], [], HYBRID_DIAG)
    assert "UNGROUNDED_CITATION_STRIPPED" in g.flags
    assert "doc_99_fake#c07" not in g.payload.answer
    assert [c.chunk_id for c in g.payload.citations] == [chunk.chunk_id]
    assert g.payload.citations[0].quote_verified is True
    assert g.payload.confidence <= 0.45 and g.human_review_required


def test_guardrails_flag_quote_not_in_source() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered", answer=f"On insulin [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Patient is on basal insulin since 2024")],
        confidence=0.9, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), [], [], HYBRID_DIAG)
    assert "CITATION_QUOTE_NOT_FOUND_IN_SOURCE" in g.flags
    assert g.payload.citations[0].quote_verified is False
    assert g.breakdown.citation_verification_rate == 0.0
    assert g.payload.confidence <= 0.70


def test_guardrails_correct_code_fields_from_tool_and_flag_unverified_codes() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    codes = [
        SuggestedCodeItem(icd10_code="E11.22", description="x", hcc_v28="HCC 18", raf_weight=0.302,
                          meat_verified=True, status_flag="confirmed_active",
                          evidence_chunks=[chunk.chunk_id], rationale="Diabetic CKD confirmed"),
        SuggestedCodeItem(icd10_code="E11.65", description="hyperglycemia", hcc_v28="HCC 37", raf_weight=0.166,
                          meat_verified=True, status_flag="confirmed_active",
                          evidence_chunks=[chunk.chunk_id], rationale="HbA1c 7.4"),
    ]
    payload = LLMGroundedPayload(
        status="answered", answer=f"Codes [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Persistent Stage 3a CKD secondary to Type 2 Diabetes")],
        suggested_codes=codes, confidence=0.95, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), _lookup_trace("E11.22"), [], HYBRID_DIAG)
    by_code = {c.icd10_code: c for c in g.payload.suggested_codes}
    assert by_code["E11.22"].hcc_v28 == "HCC 37" and by_code["E11.22"].raf_weight == 0.166
    assert by_code["E11.22"].verified_by_tool is True
    assert "CODE_FIELDS_CORRECTED_FROM_TOOL:E11.22" in g.flags
    assert by_code["E11.65"].verified_by_tool is False and "CODE_NOT_TOOL_VERIFIED:E11.65" in g.flags
    assert "Certified Professional Coder" in g.human_review_reason


def test_guardrails_catch_rule_out_diagnosis_coded_as_active() -> None:
    chunk = _chunk("doc_03", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered", answer=f"Malnutrition is active [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Ordered outpatient registered dietitian consultation")],
        suggested_codes=[SuggestedCodeItem(
            icd10_code="E44.0", description="Moderate protein-calorie malnutrition", hcc_v28="HCC 48",
            raf_weight=0.455, meat_verified=True, status_flag="confirmed_active",
            evidence_chunks=[chunk.chunk_id], rationale="Weight loss and low BMI documented",
        )],
        confidence=0.9, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), _lookup_trace("E44.0"), [], HYBRID_DIAG)
    assert "ACTIVE_CODE_CONTRADICTED_BY_EVIDENCE:E44.0" in g.flags
    assert g.payload.status == "partial_information"
    assert any("rule-out" in m.lower() for m in g.payload.missing_information)
    assert g.payload.confidence <= 0.55


def test_guardrails_do_not_flag_correctly_excluded_codes() -> None:
    chunk = _chunk("doc_03", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered", answer=f"MDD active; malnutrition unconfirmed [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Initiated Sertraline 50 mg PO daily")],
        suggested_codes=[
            SuggestedCodeItem(icd10_code="F33.1", description="MDD", hcc_v28="HCC 155", raf_weight=0.309,
                              meat_verified=True, status_flag="confirmed_active",
                              evidence_chunks=[chunk.chunk_id], rationale="PHQ-9 14, sertraline started"),
            SuggestedCodeItem(icd10_code="E44.0", description="malnutrition", hcc_v28="HCC 48", raf_weight=0.455,
                              meat_verified=False, status_flag="excluded_uncertain",
                              evidence_chunks=[chunk.chunk_id], rationale="Rule-out only"),
        ],
        confidence=0.9, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), _lookup_trace("F33.1", "E44.0"), [], HYBRID_DIAG)
    assert not [f for f in g.flags if f.startswith("ACTIVE_CODE")]
    assert g.payload.status == "answered"
    assert 0.75 <= g.payload.confidence <= 0.9


@pytest.mark.parametrize(
    ("code", "doc_prefix", "expect_conflict"),
    [
        ("E44.0", "doc_03", True),    # "Rule-Out Protein-Calorie Malnutrition"
        ("R63.4", "doc_03", False),   # "Weight Loss / Rule-Out ..." - cue scopes to malnutrition only
        ("F33.1", "doc_03", False),
        ("I82.409", "doc_02", True),  # "History of provoked ... DVT"
        ("I50.22", "doc_02", False),
        ("C18.9", "doc_07", True),    # "Status post right hemicolectomy ... colon adenocarcinoma"
        ("E11.22", "doc_01", False),
        ("N18.31", "doc_01", False),
    ],
)
def test_certainty_cue_scoping_on_corpus(code: str, doc_prefix: str, expect_conflict: bool) -> None:
    from src.guardrails.checker import find_certainty_conflict
    from src.tools.clinical_tools import MOCK_ICD10_HCC_DB

    entry = MOCK_ICD10_HCC_DB[code]
    text = "\n".join(c.raw_text for c in CHUNKS if c.doc_id.startswith(doc_prefix))
    assert bool(find_certainty_conflict(entry["keywords"] + [entry["description"]], text)) is expect_conflict


def test_multi_id_and_tool_citations_are_validated() -> None:
    chunk = _chunk("doc_02", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered",
        answer=(f"HF and COPD active [{chunk.chunk_id}, doc_02_chart_note_chf_copd#c99]. "
                "Plan verified [tool:check_payer_eligibility]; RAF [tool:calculate_clinical_score]. "
                "See [Section 2] for context."),
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Chronic Systolic Heart Failure (HFrEF)")],
        confidence=0.9, reasoning_summary="t",
    )
    elig = execute_tool_with_timeout("check_payer_eligibility", {"patient_id": "SYNTH-PT-102"})[1]
    g = apply_guardrails(payload, _retrieved(chunk), [elig], [], HYBRID_DIAG)
    assert f"[{chunk.chunk_id}]" in g.payload.answer and "#c99" not in g.payload.answer
    assert "[tool:check_payer_eligibility]" in g.payload.answer
    assert "tool:calculate_clinical_score" not in g.payload.answer  # never called -> removed
    assert "[Section 2]" in g.payload.answer  # ordinary brackets untouched
    assert "UNGROUNDED_CITATION_STRIPPED" in g.flags


def test_answer_admitting_gap_cannot_be_marked_answered() -> None:
    chunk = _chunk("doc_06", "SECTION 2: EXCLUSIONS & UNSPECIFIED SCOPES")
    payload = LLMGroundedPayload(
        status="answered",
        answer=f"Pediatric thresholds are NOT specified in the excerpt and require manual payer review [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="pediatric dosing thresholds, and gestational diabetes exceptions are NOT specified")],
        confidence=1.0, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), [], [], HYBRID_DIAG)
    assert g.payload.status == "partial_information" and "ANSWER_ADMITS_MISSING_INFO" in g.flags
    assert g.payload.confidence <= 0.70 and g.human_review_required
    # A negative *finding* is not a gap
    finding = payload.model_copy(update={"answer": f"No insulin therapy or hypoglycemia is documented [{chunk.chunk_id}]."})
    assert apply_guardrails(finding, _retrieved(chunk), [], [], HYBRID_DIAG).payload.status == "answered"


def test_tool_failure_downgrades_and_explains() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    _, trace = execute_tool_with_timeout("lookup_icd10_hcc", {"code_or_term": "E11.22"},
                                         timeout_seconds=0.05, simulate_timeout=True)
    payload = LLMGroundedPayload(
        status="answered", answer=f"Diabetic CKD [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Persistent Stage 3a CKD secondary to Type 2 Diabetes")],
        confidence=0.95, reasoning_summary="t",
    )
    g = apply_guardrails(payload, _retrieved(chunk), [trace], [], HYBRID_DIAG)
    assert g.payload.status == "partial_information"
    assert "TOOL_EXECUTION_DEGRADED" in g.flags and g.payload.confidence <= 0.60
    assert any("timeout" in m for m in g.payload.missing_information)


def test_confidence_is_evidence_bounded_not_self_reported() -> None:
    chunk = _chunk("doc_01", "ASSESSMENT AND PLAN")
    payload = LLMGroundedPayload(
        status="answered", answer=f"Diabetic CKD [{chunk.chunk_id}].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Persistent Stage 3a CKD secondary to Type 2 Diabetes")],
        confidence=1.0, reasoning_summary="t",
    )
    weak = apply_guardrails(payload, _retrieved(chunk), [], [], {"dense_available": 1.0, "top_dense": 0.66})
    strong = apply_guardrails(payload, _retrieved(chunk), [], [], {"dense_available": 1.0, "top_dense": 0.80})
    assert weak.payload.confidence < strong.payload.confidence < 1.0
    assert weak.breakdown.llm_self_reported == 1.0


def test_phi_redaction() -> None:
    assert scan_for_phi_patterns("Check SYNTH-PT-101 diabetes status") == []
    redacted, flags = redact_phi("SYNTH-PT-102 SSN 123-45-6789, DOB: 03/14/1952, call (555) 123-4567, a@b.com")
    for raw in ("123-45-6789", "03/14/1952", "555", "a@b.com"):
        assert raw not in redacted
    assert "SYNTH-PT-102" in redacted
    assert {"PHI_PRECHECK_SSN", "PHI_PRECHECK_DOB", "PHI_PRECHECK_PHONE", "PHI_PRECHECK_EMAIL"} <= set(flags)


# --------------------------------------------------------------------------------------
# Gemini client
# --------------------------------------------------------------------------------------
class _FakeHttp:
    def __init__(self, handler):
        self.handler = handler

    def __call__(self, **_kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def post(self, url, **kw):
        return self.handler(url, kw.get("json", {}))


def test_client_falls_back_on_rate_limit_and_counts_thinking_tokens(monkeypatch) -> None:
    from src.agent.gemini_client import GeminiAgentClient

    calls: list[str] = []

    def handler(url, _payload):
        calls.append(url)
        if "model-a" in url:
            return httpx.Response(429, text='{"error":"quota"}', headers={"Retry-After": "0"})
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "thoughtsTokenCount": 7},
        })

    monkeypatch.setattr(httpx, "Client", _FakeHttp(handler))
    client = GeminiAgentClient(api_key="k", primary_model="model-a", fallback_models=["model-b"], max_retries=2)
    state = client.run_with_tools("sys", "user", max_tool_rounds=2)
    assert state.model_used == "model-b" and state.fallback_triggered
    assert state.raw_text == "ok" and state.output_tokens == 12
    assert any("model-a" in u for u in calls) and any("model-b" in u for u in calls)


def test_client_executes_real_tool_calls_in_loop(monkeypatch) -> None:
    from src.agent.gemini_client import GeminiAgentClient

    turns = iter([
        {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"name": "lookup_icd10_hcc", "args": {"code_or_term": "E11.22"}}}]}}]},
        {"candidates": [{"content": {"parts": [{"text": json.dumps(VALID)}]}, "finishReason": "STOP"}]},
    ])
    sent: list[dict] = []

    def handler(_url, payload):
        sent.append(payload)
        return httpx.Response(200, json={**next(turns), "usageMetadata": {"promptTokenCount": 1}})

    monkeypatch.setattr(httpx, "Client", _FakeHttp(handler))
    state = GeminiAgentClient(api_key="k", primary_model="m").run_with_tools("sys", "user")
    assert [t.tool_name for t in state.tool_trace] == ["lookup_icd10_hcc"]
    fn_resp = sent[1]["contents"][-1]["parts"][0]["functionResponse"]
    assert fn_resp["response"]["result"]["data"]["matches"][0]["hcc_v28"] == "HCC 37"
    assert state.llm_calls == 2


def test_client_raises_on_non_retryable_error(monkeypatch) -> None:
    from src.agent.gemini_client import GeminiAgentClient, GeminiClientError

    monkeypatch.setattr(httpx, "Client", _FakeHttp(lambda *_: httpx.Response(400, text="bad request")))
    with pytest.raises(GeminiClientError, match="HTTP 400"):
        GeminiAgentClient(api_key="k", primary_model="m", fallback_models=["n"]).run_with_tools("s", "u")


def test_tool_budget_exhaustion_forces_schema_constrained_answer(monkeypatch) -> None:
    from src.agent.gemini_client import GeminiAgentClient

    sent: list[dict] = []

    def handler(_url, payload):
        sent.append(payload)
        if "tools" in payload:  # model keeps asking for tools while they are offered
            parts = [{"functionCall": {"name": "lookup_icd10_hcc", "args": {"code_or_term": f"E11.{len(sent)}"}}}]
        else:
            parts = [{"text": json.dumps(VALID)}]
        return httpx.Response(200, json={"candidates": [{"content": {"parts": parts}}]})

    monkeypatch.setattr(httpx, "Client", _FakeHttp(handler))
    state = GeminiAgentClient(api_key="k", primary_model="m").run_with_tools(
        "sys", "user", response_schema={"type": "object"}, max_tool_rounds=3
    )
    final = sent[-1]
    assert "tools" not in final and final["generationConfig"]["responseJsonSchema"] == {"type": "object"}
    assert "budget exhausted" in final["contents"][-1]["parts"][0]["text"]
    assert len(state.tool_trace) == 2 and json.loads(state.raw_text) == VALID


def test_coverage_determination_requires_human_signoff() -> None:
    chunk = _chunk("doc_06", "SECTION 1: COVERAGE CRITERIA FOR THERAPEUTIC CGM")
    payload = LLMGroundedPayload(
        status="answered", answer=f"Does not meet CGM criteria [{chunk.chunk_id}] [tool:check_payer_eligibility].",
        citations=[CitationItem(chunk_id=chunk.chunk_id, quote="Confirmed diagnosis of Diabetes Mellitus (Type 1 or Type 2).")],
        confidence=0.9, reasoning_summary="t",
    )
    elig = execute_tool_with_timeout("check_payer_eligibility", {"patient_id": "SYNTH-PT-101"})[1]
    g = apply_guardrails(payload, _retrieved(chunk), [elig], [], HYBRID_DIAG)
    assert g.payload.status == "answered" and g.human_review_required
    assert "COMP-009" in g.human_review_reason
