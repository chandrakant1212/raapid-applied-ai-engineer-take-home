"""Pydantic v2 data contracts for ingestion, retrieval, tool tracing, and structured output."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ResponseStatus = Literal["answered", "partial_information", "refused_insufficient_context"]
StatusFlag = Literal[
    "confirmed_active",
    "history_z_code",
    "excluded_uncertain",
    "excluded_resolved",
    "excluded_ruled_out",
]


# --------------------------------------------------------------------------------------
# Corpus / retrieval
# --------------------------------------------------------------------------------------
class DocumentChunk(BaseModel):
    """Single section-aware chunk extracted from a clinical or policy document."""

    chunk_id: str = Field(..., description="Stable ID, e.g. doc_01_chart_note_diabetes_ckd#c03")
    doc_id: str
    doc_type: str = Field(..., description="chart_note | coding_guideline | payer_policy | compliance_policy")
    patient_id: str | None = None
    policy_id: str | None = None
    section: str
    text: str = Field(..., description="Chunk text with provenance header (what is embedded and shown to the LLM)")
    raw_text: str = Field(..., description="Chunk body without header (used for quote verification)")
    char_start: int = Field(..., ge=0)
    char_end: int = Field(..., ge=0)
    token_estimate: int = Field(..., ge=1)


class RetrievedChunk(BaseModel):
    """Ranked chunk returned by the hybrid retriever."""

    chunk: DocumentChunk
    dense_score: float = Field(default=0.0, ge=0.0, le=1.0)
    lexical_score: float = Field(default=0.0, ge=0.0)
    rrf_score: float = Field(default=0.0, ge=0.0)


# --------------------------------------------------------------------------------------
# LLM output contract
# --------------------------------------------------------------------------------------
def _coerce_unit_interval(v: Any) -> float:
    """Accept 0.92, "0.92", 92 or "92%" and return a value in [0, 1].

    LLMs regularly emit percentages. Rejecting them costs a full repair round-trip for a
    value whose meaning is unambiguous, so we normalise instead of failing.
    """
    if isinstance(v, str):
        v = v.strip().rstrip("%").strip()
    try:
        f = float(v)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"confidence must be numeric, got {v!r}") from exc
    if 1.0 < f <= 100.0:
        f = f / 100.0
    return round(max(0.0, min(1.0, f)), 3)


class CitationItem(BaseModel):
    """Grounding reference linking a claim to an originating corpus chunk."""

    model_config = ConfigDict(extra="ignore")

    chunk_id: str = Field(..., description="Exact chunk_id from retrieved context")
    doc_id: str = Field(default="", description="Document ID containing the chunk")
    section: str = Field(default="", description="Section title in source document")
    quote: str = Field(..., min_length=1, description="Verbatim short excerpt supporting the answer")
    quote_verified: bool = Field(
        default=False,
        description="Set by guardrails (never by the LLM): quote found verbatim/near-verbatim in the chunk",
    )


class SuggestedCodeItem(BaseModel):
    """ICD-10-CM / CMS-HCC code recommendation with MEAT & exclusion status."""

    model_config = ConfigDict(extra="ignore")

    icd10_code: str
    description: str
    hcc_v28: str | None = Field(default=None, description="CMS-HCC V28 category or null if non-payment")
    raf_weight: float | None = Field(default=None, ge=0.0)
    meat_verified: bool
    status_flag: StatusFlag
    evidence_chunks: list[str] = Field(default_factory=list)
    rationale: str
    verified_by_tool: bool = Field(
        default=False,
        description="Set by guardrails: code, HCC and RAF weight match a successful lookup_icd10_hcc result",
    )

    @field_validator("icd10_code")
    @classmethod
    def normalise_code(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("hcc_v28", mode="before")
    @classmethod
    def normalise_hcc(cls, v: Any) -> str | None:
        # Models often emit the string "null"/"None"/"" (copied from the prompt template).
        if v is None or (isinstance(v, str) and v.strip().lower() in {"", "null", "none", "n/a"}):
            return None
        return str(v).strip()


class LLMGroundedPayload(BaseModel):
    """JSON object the LLM must return, validated before guardrail enrichment.

    Unknown keys are ignored (logged by the parser) rather than rejected: an extra field is not a
    safety problem, but a missing or mistyped required field is.
    """

    model_config = ConfigDict(extra="ignore")

    status: ResponseStatus
    answer: str = Field(..., min_length=1)
    citations: list[CitationItem] = Field(default_factory=list)
    suggested_codes: list[SuggestedCodeItem] = Field(default_factory=list)
    confidence: float
    missing_information: list[str] = Field(default_factory=list)
    reasoning_summary: str = Field(..., min_length=1)

    @field_validator("confidence", mode="before")
    @classmethod
    def coerce_confidence(cls, v: Any) -> float:
        return _coerce_unit_interval(v)


# --------------------------------------------------------------------------------------
# Tool trace + service response
# --------------------------------------------------------------------------------------
class ToolTraceItem(BaseModel):
    """Audit record of an external tool executed during reasoning."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["success", "timeout", "error"]
    duration_ms: float = Field(..., ge=0.0)
    result_summary: str = ""
    raw_result: dict[str, Any] = Field(default_factory=dict)


class ConfidenceBreakdown(BaseModel):
    """How the final confidence was computed, so a reviewer can see *why* it is low."""

    llm_self_reported: float = Field(..., ge=0.0, le=1.0)
    retrieval_signal: float = Field(..., ge=0.0, le=1.0)
    citation_verification_rate: float = Field(..., ge=0.0, le=1.0)
    tool_success_rate: float = Field(..., ge=0.0, le=1.0)
    evidence_ceiling: float = Field(..., ge=0.0, le=1.0)
    guardrail_cap: float = Field(..., ge=0.0, le=1.0)
    final: float = Field(..., ge=0.0, le=1.0)


class TelemetryInfo(BaseModel):
    """Operational telemetry for cost, latency, model routing, and repair auditing."""

    model_used: str
    fallback_triggered: bool = False
    prompt_version: str
    latency_ms: float = Field(..., ge=0.0)
    llm_calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    repair_attempts: int = Field(default=0, ge=0)
    finish_reason: str = ""
    retrieval_mode: Literal["hybrid", "lexical_only", "none"] = "none"
    retrieval_top_dense: float = Field(default=0.0, ge=0.0)
    retrieval_top_lexical: float = Field(default=0.0, ge=0.0)
    retrieved_chunk_count: int = Field(default=0, ge=0)
    retrieved_chunk_ids: list[str] = Field(default_factory=list)


class GroundedClinicalResponse(BaseModel):
    """Final validated API response returned by the micro-service."""

    query_id: str
    query: str = Field(..., description="Query as processed (PHI-redacted if any PHI was detected)")
    status: Literal["answered", "partial_information", "refused_insufficient_context", "error"]
    answer: str
    citations: list[CitationItem] = Field(default_factory=list)
    suggested_codes: list[SuggestedCodeItem] = Field(default_factory=list)
    tool_calls_executed: list[ToolTraceItem] = Field(default_factory=list)
    confidence: float = Field(..., ge=0.0, le=1.0)
    confidence_level: Literal["high", "medium", "low"]
    confidence_breakdown: ConfidenceBreakdown | None = None
    missing_information: list[str] = Field(default_factory=list)
    human_review_required: bool
    human_review_reason: str
    guardrail_flags: list[str] = Field(default_factory=list)
    reasoning_summary: str = ""
    telemetry: TelemetryInfo


class QueryRequest(BaseModel):
    """Incoming query payload for POST /v1/query."""

    query: str = Field(..., min_length=3, max_length=2000)
    prompt_version: Literal["v1", "v2", "v3"] | None = None
    top_k: int | None = Field(default=None, ge=1, le=10)
    simulate_tool_timeout: bool = Field(
        default=False,
        description="Test hook to demonstrate deterministic tool-timeout error handling",
    )
