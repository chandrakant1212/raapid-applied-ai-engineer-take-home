# Task 1: Architecture note

## Architecture and chunking

FastAPI and a CLI share `ClinicalGroundedService`: query redaction -> hybrid retrieval and refusal gate -> context packing -> Gemini function-calling loop -> JSON validation/repair -> guardrails and review signals. Eight synthetic Markdown documents cover four patients, coding guidelines, payer policy, and compliance guidance. No real patient records are needed.

The in-memory retriever combines Gemini embedding cosine similarity with BM25 using reciprocal-rank fusion. Explicit patient IDs exclude other patients' charts; unknown IDs are refused. Weak relevance blocks generation. Embedding failure falls back to lexical retrieval. Documents split at section headings, targeting 950 characters with 160-character overlap for oversized sections. This preserves assessment context and reduces boundary loss. Every chunk has document, section, patient/policy, and chunk IDs.

Ranked chunks fit an estimated 3,500-token context budget with at most three chunks per document. The budget uses a character heuristic and excludes other conversation/tool tokens. Long documents are retrieved in pieces; a larger system would use section summaries to retrieve child spans and a persistent hybrid index.

## Prompts, tools, and output

Prompts v1, v2, and v3 and a changelog are included. V2 strengthens refusal, missing-information, certainty, and tool-verification rules. V3 treats tool results as evidence, requests tool citations and short source quotations, distinguishes documented symptoms from uncertain diagnoses, and requests batching of independent calls. Retrieved documents are explicitly treated as evidence rather than instructions.

The agent executes `lookup_icd10_hcc`, `check_payer_eligibility`, and `calculate_clinical_score` as real Python calls backed by mock data. Results return to the model and an audit trace. Eligible provider failures trigger retry/backoff and model fallback. Tool waits have deadlines and admission is bounded to eight outstanding jobs. Timed-out threads can continue running; production dependencies need transport deadlines or process isolation.

Pydantic defines the JSON contract. Parsing extracts a complete object and validates required fields and enums. On failure, a bounded repair call receives validation errors and a schema derived from the same model. Final-budget and repair turns request constrained JSON. Exhausted repair returns a structured error with manual-review routing. Tests cover malformed output, tool timeout, provider failure, unknown patients, and weak retrieval.

## Grounding, review, and privacy

Citation IDs must belong to retrieved chunks; fabricated references are stripped and flagged. Quotes must occur contiguously after normalization. Code metadata is checked against successful lookup outputs; the model cannot grant itself tool verification. Scoped certainty cues flag uncertain/historical conditions proposed as active. These checks verify provenance and catch specific contradictions, but do not prove every claim is entailed.

Responses expose confidence and its evidence-based breakdown, missing information, guardrail flags, and review reasons. Coding suggestions, coverage/RAF determinations, incomplete answers, low confidence, and failures require review before chart capture or payer submission. The prototype emits review signals, not an approval queue, and submits no claims.

Regex masking covers recognized identifiers in queries only. Corpus text is embedded as supplied. Real-data operation needs validated de-identification at ingestion and inference boundaries, approved provider/data agreements, patient-level authorization, encryption, and redacted audit records. Use synthetic inputs only in this build.

## Evaluation, cost, and productionization

Ten evaluation cases specify expected documents, codes, exclusions, tools, confidence bands, and review decisions. Most recent offline verification: 48 tests passed and lexical retrieval evaluation passed 10/10. Saved pre-hardening live reports record v1 8/10, v2 9/10, and v3 9/10. These are historical results. A revised-v3 live spot check answered the diabetes/CKD query with three verified quotes and no guardrail flags; a fresh ten-case live evaluation and walkthrough remain pending.

Historical v3 telemetry averaged 5.4 seconds/query and estimated $0.0146 across ten cases under configured price assumptions. Refusals avoid generation tokens, but uncached embeddings can still incur requests and cost. Telemetry does not capture all embedding/infrastructure costs. For thousands of documents daily, embed once at ingestion, use persistent search, queued workers, bounded concurrency, quota monitoring, and measure total cost and tail latency.

Inside RAAPID, deploy an immutable container behind identity-based access, managed secrets, and approved inference. Integrate a CPC review queue; monitor latency, repairs, refusals, and overrides. Version image/model/prompts for rollback. Mock reference tables, heuristic certainty/confidence, a small evaluation set, synchronous execution, and lack of claim-level entailment proof remain limitations. Production API mode is blocked pending replacement and validation of synthetic integrations and privacy controls.
