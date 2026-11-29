"""Deterministic guardrails: PHI redaction, citation/quote verification, tool cross-checks,
clinical-certainty safety net, evidence-based confidence, and COMP-009 human-review routing.

Design principle: the LLM *proposes*, this module *verifies*. Nothing the model says about its
own grounding (citations, codes, HCC weights, confidence) is trusted without a deterministic check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from src.schemas import (
    CitationItem,
    ConfidenceBreakdown,
    LLMGroundedPayload,
    RetrievedChunk,
    SuggestedCodeItem,
    ToolTraceItem,
)
from src.tools.clinical_tools import MOCK_ICD10_HCC_DB

BRACKET_RE = re.compile(r"\[([^\[\]]{3,400})\]")
CHUNK_ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+#c\d{2,}$")

# Heuristic PHI patterns. Production would use a validated de-identification service
# (see docs/TASK1_ARCHITECTURE_NOTE.md §3); regex is a defence-in-depth backstop only.
PHI_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")),
    ("MRN", re.compile(r"\bMRN[:\s#-]*\d{5,10}\b", re.IGNORECASE)),
    (
        "DOB",
        re.compile(
            r"\b(?:DOB|date of birth|born)[:\s]*\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b", re.IGNORECASE
        ),
    ),
]

# NegEx-style certainty cues. PRE cues scope forward over the terms that follow them in the same
# clause ("rule-out protein-calorie malnutrition"); POST cues scope backward ("DVT ... resolved").
PRE_CUE_RE = re.compile(
    r"\b(rule[- ]out|r/o|probable|suspected|questionable|query|working diagnosis|history of|"
    r"status post|s/p|personal history)\b",
    re.IGNORECASE,
)
POST_CUE_RE = re.compile(
    r"\b(resolved|ruled out|not yet confirmed|not confirmed|no evidence of (?:recurrent )?disease|ned)\b",
    re.IGNORECASE,
)
# Clause boundaries end a cue's scope: sentence punctuation, " / " lists, and NegEx terminators.
CLAUSE_SPLIT_RE = re.compile(
    r"[.;\n]+\s*|\s+/\s+|\b(?:given|but|however|although|secondary to|due to|because)\b",
    re.IGNORECASE,
)
# The answer itself says the requested information is absent. Deliberately narrow: "no insulin
# documented" is a finding, whereas "thresholds are not specified in the policy" is a gap.
ADMITTED_GAP_RE = re.compile(
    r"\b(not specified|not (?:provided|available|included|addressed) in|cannot be determined|"
    r"unable to (?:determine|verify)|insufficient (?:information|evidence)|requires? manual|"
    r"medical director review)\b",
    re.IGNORECASE,
)
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")


# --------------------------------------------------------------------------------------
# PHI handling (runs BEFORE any external call: embeddings or LLM)
# --------------------------------------------------------------------------------------
def scan_for_phi_patterns(text: str) -> list[str]:
    """Return PHI_PRECHECK_* flags for every PHI pattern detected in ``text``."""
    return [f"PHI_PRECHECK_{name}" for name, pattern in PHI_PATTERNS if pattern.search(text)]


def redact_phi(text: str) -> tuple[str, list[str]]:
    """Mask detected PHI with typed placeholders so it never leaves the service boundary."""
    flags: list[str] = []
    redacted = text
    for name, pattern in PHI_PATTERNS:
        if pattern.search(redacted):
            flags.append(f"PHI_PRECHECK_{name}")
            redacted = pattern.sub(f"[REDACTED_{name}]", redacted)
    return redacted, flags


# --------------------------------------------------------------------------------------
# Citation verification
# --------------------------------------------------------------------------------------
def _normalise(text: str) -> str:
    text = text.lower().replace("**", "").replace("`", "")
    text = text.replace("’", "'").replace("“", '"').replace("”", '"')
    return _WS_RE.sub(" ", text).strip(" .\"'")


def verify_quote(quote: str, chunk_text: str, min_token_coverage: float = 0.85) -> bool:
    """Require a contiguous normalized quote. Legacy coverage argument is ignored."""
    q = _normalise(quote)
    c = _normalise(chunk_text)
    if not q:
        return False
    if q in c:
        return True
    return False  # Word overlap can accept reordered or negated clinical statements.


def _scrub_inline_citations(
    answer: str, chunk_map: dict[str, Any], tool_trace: list[ToolTraceItem]
) -> tuple[str, list[str]]:
    """Validate every inline citation, including multi-ID brackets ``[a#c01, b#c02]`` and tool
    citations ``[tool:lookup_icd10_hcc]``. Unknown IDs are removed from the text (not just
    flagged), so a reader can never follow a citation that does not exist."""
    called_ok = {t.tool_name for t in tool_trace if t.status == "success"}
    fabricated: list[str] = []

    def _fix(match: re.Match[str]) -> str:
        parts = [p.strip() for p in match.group(1).split(",")]
        if not any(CHUNK_ID_RE.match(p) or p.startswith("tool:") for p in parts):
            return match.group(0)  # ordinary bracketed prose, not a citation
        kept = []
        for part in parts:
            if CHUNK_ID_RE.match(part):
                (kept if part in chunk_map else fabricated).append(part)
            elif part.startswith("tool:"):
                (kept if part[5:] in called_ok else fabricated).append(part)
            else:
                kept.append(part)
        return f"[{', '.join(kept)}]" if kept else "[citation removed: not in retrieved context]"

    return BRACKET_RE.sub(_fix, answer), sorted(set(fabricated))


# --------------------------------------------------------------------------------------
# Tool cross-checks
# --------------------------------------------------------------------------------------
def _codes_returned_by_lookup(tool_trace: list[ToolTraceItem]) -> dict[str, dict[str, Any]]:
    """All ICD-10 entries the lookup tool actually returned during this request."""
    seen: dict[str, dict[str, Any]] = {}
    for t in tool_trace:
        if t.tool_name != "lookup_icd10_hcc" or t.status != "success":
            continue
        for m in t.raw_result.get("matches", []):
            if isinstance(m, dict) and "icd10_code" in m:
                seen[str(m["icd10_code"]).upper()] = m
    return seen


def find_certainty_conflict(terms: list[str], text: str) -> str | None:
    """Return the clause in ``text`` where one of ``terms`` is in the scope of an uncertainty /
    resolved / history cue, else None.

    Scoping matters: in "Unintentional Weight Loss / Rule-Out Protein-Calorie Malnutrition" the
    rule-out cue applies to malnutrition only, so the weight-loss symptom code stays valid.
    """
    lowered = [t.lower() for t in terms if t]
    for clause in CLAUSE_SPLIT_RE.split(text):
        if not clause or not clause.strip():
            continue
        c = clause.lower()
        for term in lowered:
            pos = c.find(term)
            if pos == -1:
                continue
            if any(m.start() < pos for m in PRE_CUE_RE.finditer(c)) or any(
                m.start() > pos for m in POST_CUE_RE.finditer(c)
            ):
                return clause.strip()
    return None


def _evidence_contradiction(code: SuggestedCodeItem, chunks: list[RetrievedChunk]) -> str | None:
    """Chart clause contradicting an *active* code, or None. Only chart notes are scanned
    (policies legitimately contain "rule out"/"resolved" as rule text)."""
    entry = MOCK_ICD10_HCC_DB.get(code.icd10_code)
    if not entry:
        return None
    terms = list(entry["keywords"]) + [entry["description"]]
    chart_chunks = [c for c in chunks if c.chunk.doc_type == "chart_note"]
    evidence_ids = set(code.evidence_chunks)
    preferred = [c for c in chart_chunks if c.chunk.chunk_id in evidence_ids]
    for item in preferred or chart_chunks:
        hit = find_certainty_conflict(terms, item.chunk.raw_text)
        if hit:
            return hit
    return None


# --------------------------------------------------------------------------------------
# Confidence
# --------------------------------------------------------------------------------------
def classify_confidence_level(confidence: float) -> str:
    """Map numeric confidence to reviewer triage buckets."""
    if confidence >= 0.80:
        return "high"
    if confidence >= 0.55:
        return "medium"
    return "low"


def retrieval_signal(diag: dict[str, float]) -> float:
    """Map raw retrieval scores to [0, 1].

    Dense: gemini-embedding-001 cosine on this corpus sits ~0.72-0.79 for in-scope queries and
    ~0.58 for out-of-scope ones, so 0.60 -> 0 and 0.80 -> 1. Lexical-only (degraded) mode uses
    query-term coverage and is capped at 0.7 because BM25 alone is a weaker relevance signal.
    """
    if diag.get("dense_available", 0.0) >= 1.0:
        return round(max(0.0, min(1.0, (diag.get("top_dense", 0.0) - 0.60) / 0.20)), 3)
    return round(max(0.0, min(0.7, diag.get("top_coverage", 0.0))), 3)


# --------------------------------------------------------------------------------------
# Main entry point
# --------------------------------------------------------------------------------------
@dataclass
class GuardrailResult:
    payload: LLMGroundedPayload
    flags: list[str]
    human_review_required: bool
    human_review_reason: str
    breakdown: ConfidenceBreakdown
    notes: list[str] = field(default_factory=list)


def apply_guardrails(
    payload: LLMGroundedPayload,
    retrieved_chunks: list[RetrievedChunk],
    tool_trace: list[ToolTraceItem],
    precheck_flags: list[str],
    retrieval_diag: dict[str, float] | None = None,
    confidence_review_threshold: float = 0.75,
) -> GuardrailResult:
    """Verify the LLM payload against retrieved context and tool outputs, then route to HITL."""
    flags = list(precheck_flags)
    caps: list[float] = [1.0]
    chunk_map = {item.chunk.chunk_id: item.chunk for item in retrieved_chunks}
    status = payload.status
    missing_info = list(payload.missing_information)

    # 1. Citation allowlist + verbatim quote verification ----------------------------------
    citations: list[CitationItem] = []
    fabricated_ids: list[str] = []
    unverified_quotes = 0
    for cit in payload.citations:
        chunk = chunk_map.get(cit.chunk_id)
        if chunk is None:
            fabricated_ids.append(cit.chunk_id)
            continue
        ok = verify_quote(cit.quote, chunk.raw_text)
        unverified_quotes += 0 if ok else 1
        citations.append(
            cit.model_copy(
                update={"doc_id": chunk.doc_id, "section": chunk.section, "quote_verified": ok}
            )
        )

    answer, fabricated_inline = _scrub_inline_citations(payload.answer, chunk_map, tool_trace)
    if fabricated_ids or fabricated_inline:
        flags.append("UNGROUNDED_CITATION_STRIPPED")
        caps.append(0.45)
    if unverified_quotes:
        flags.append("CITATION_QUOTE_NOT_FOUND_IN_SOURCE")
        caps.append(0.70)

    # 2. Tool execution audit ---------------------------------------------------------------
    failed_tools = [t for t in tool_trace if t.status != "success"]
    if failed_tools:
        flags.append("TOOL_EXECUTION_DEGRADED")
        caps.append(0.60)
        if status == "answered":
            status = "partial_information"
        for ft in failed_tools:
            note = f"External tool '{ft.tool_name}' failed ({ft.status}): {ft.result_summary}"
            if note not in missing_info:
                missing_info.append(note)

    # 3. Suggested-code verification against tool output + chart evidence ---------------------
    looked_up = _codes_returned_by_lookup(tool_trace)
    codes: list[SuggestedCodeItem] = []
    for code in payload.suggested_codes:
        evidence = [cid for cid in code.evidence_chunks if cid in chunk_map]
        update: dict[str, Any] = {"evidence_chunks": evidence, "verified_by_tool": False}
        ref = looked_up.get(code.icd10_code)
        if ref is None:
            flags.append(f"CODE_NOT_TOOL_VERIFIED:{code.icd10_code}")
            caps.append(0.65)
        else:
            update["verified_by_tool"] = True
            ref_hcc = ref.get("hcc_v28")
            ref_raf = ref.get("raf_weight")
            if code.hcc_v28 != ref_hcc or (
                ref_raf is not None and code.raf_weight is not None and abs(code.raf_weight - ref_raf) > 1e-6
            ):
                # The reference table wins over model output; record that we corrected it.
                flags.append(f"CODE_FIELDS_CORRECTED_FROM_TOOL:{code.icd10_code}")
            update.update(
                {"hcc_v28": ref_hcc, "raf_weight": ref_raf, "description": ref.get("description", code.description)}
            )

        if code.status_flag == "confirmed_active":
            if not evidence:
                flags.append(f"ACTIVE_CODE_WITHOUT_EVIDENCE:{code.icd10_code}")
                caps.append(0.60)
            contradiction = _evidence_contradiction(code, retrieved_chunks)
            if contradiction:
                flags.append(f"ACTIVE_CODE_CONTRADICTED_BY_EVIDENCE:{code.icd10_code}")
                caps.append(0.55)
                missing_info.append(
                    f"{code.icd10_code} proposed as active but chart states: \"{contradiction[:160]}\""
                )
        codes.append(code.model_copy(update=update))

    # 4. Status consistency -----------------------------------------------------------------
    if status == "refused_insufficient_context" and codes:
        flags.append("CODES_DROPPED_ON_REFUSAL")
        codes = []
    if status == "answered" and not citations and retrieved_chunks:
        flags.append("ANSWER_WITHOUT_VERIFIED_CITATIONS")
        status = "partial_information"
        caps.append(0.60)
    gap = ADMITTED_GAP_RE.search(answer)
    if status == "answered" and gap and not missing_info:
        # Status/answer inconsistency: the model says "answered" while its own text reports a gap.
        flags.append("ANSWER_ADMITS_MISSING_INFO")
        missing_info.append(f"Answer states part of the request is unsupported by evidence (\"{gap.group(0)}\").")
        caps.append(0.70)
    if status == "answered" and missing_info:
        status = "partial_information"
        flags.append("DOWNGRADED_FOR_MISSING_INFO")

    # 5. Evidence-based confidence (LLM self-report is an input, never the final word) --------
    retr = retrieval_signal(retrieval_diag or {})
    cite_rate = (
        (len(citations) - unverified_quotes) / (len(citations) + len(fabricated_ids))
        if (citations or fabricated_ids)
        else (1.0 if status == "refused_insufficient_context" else 0.0)
    )
    tool_rate = (len(tool_trace) - len(failed_tools)) / len(tool_trace) if tool_trace else 1.0
    evidence = 0.4 * retr + 0.4 * cite_rate + 0.2 * tool_rate
    # Ceiling spans [0.50, 0.95]: even perfect retrieval + verified citations never yields 1.0,
    # because "is this code supportable?" still carries clinical judgement a CPC must own.
    ceiling = 0.5 + 0.45 * evidence
    cap = min(caps)
    final = round(min(payload.confidence, ceiling, cap), 3)
    breakdown = ConfidenceBreakdown(
        llm_self_reported=payload.confidence,
        retrieval_signal=retr,
        citation_verification_rate=round(cite_rate, 3),
        tool_success_rate=round(tool_rate, 3),
        evidence_ceiling=round(ceiling, 3),
        guardrail_cap=round(cap, 3),
        final=final,
    )

    sanitized = payload.model_copy(
        update={
            "status": status,
            "answer": answer,
            "citations": citations,
            "suggested_codes": codes,
            "confidence": final,
            "missing_information": missing_info,
        }
    )

    # 6. COMP-009 human-in-the-loop routing --------------------------------------------------
    reasons: list[str] = []
    if status != "answered":
        reasons.append(f"Status is '{status}'")
    if final < confidence_review_threshold:
        reasons.append(f"Confidence {final:.2f} below threshold {confidence_review_threshold:.2f}")
    if missing_info:
        reasons.append("Missing clinical/policy information flagged")
    if codes:
        reasons.append("Coding suggestions require Certified Professional Coder (CPC) sign-off before CMS/payer submission")
    # COMP-009 §1: policy/coverage determinations and RAF projections are decision support too.
    determinations = {t.tool_name for t in tool_trace if t.status == "success"} & {"check_payer_eligibility"}
    if determinations or any(
        t.tool_name == "calculate_clinical_score" and t.arguments.get("metric") == "raf_total" for t in tool_trace
    ):
        reasons.append("Coverage determination / RAF projection requires human sign-off (COMP-009)")
    if flags:
        reasons.append(f"Guardrail flags: {', '.join(flags)}")

    return GuardrailResult(
        payload=sanitized,
        flags=flags,
        human_review_required=bool(reasons),
        human_review_reason="; ".join(reasons) if reasons else "No HITL escalation triggered.",
        breakdown=breakdown,
    )
