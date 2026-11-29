# Task 2: Written answers

## 1. Debugging prompt parsing

An illustrative unsafe parser is `raw[raw.find('{'):raw.rfind('}')+1]`. A valid JSON response followed by `Note: see {appendix}` includes trailing prose and fails. Truncation also causes failure. Detect this through JSON parsing and Pydantic validation, record error type and repair rate by model/prompt version, and avoid logging sensitive payloads. Task 1 extracts a complete object using `JSONDecoder.raw_decode`, validates `LLMGroundedPayload`, and performs bounded repair before failing closed. Tests cover trailing braces, truncation, extra fields, and percentage confidence. The underlying flaw is trusting generated text as a protocol: derive decoding constraints from the schema and validate every response, including repairs.

## 2. RAG, long context, and fine-tuning

Use RAG for changing coding rules and payer policies so evidence remains updateable and citeable. Use long context for a patient's longitudinal chart when chronology and dispersed evidence are essential, retaining section anchors and RAG for rules. Added cost and evidence omissions still need measurement. Fine-tune behavior such as extraction or schema adherence after obtaining sufficient adjudicated examples; weights should not be the authoritative source of current rules. Higher volume favors a smaller extractor with retrieval/tools and review. Stricter accuracy favors better chart coverage, retrieval, and adjudication. Choose using measured false-positive HCC rates and cost, not context size alone.

## 3. Cost and latency estimate

Assume 50,000 charts/month, 2,000 context tokens, and one tool interaction. This implementation generally needs two model turns: one requests the tool and one consumes its result. Assume 7,000 input and 550 output tokens total per chart, including repeated instructions/context. At illustrative rates of $0.15/M input and $0.60/M output, cost is 350M x $0.15 + 27.5M x $0.60 = **$69/month**. At illustrative $3/$15 rates it is **$1,462.50/month**. These are assumptions, not verified current prices; embeddings, retries and infrastructure are extra.

Assuming 1-3 seconds/model turn gives roughly 3-6 seconds/chart plus queueing. At six seconds and ten workers, 1,667 charts/day take about 17 minutes before quota overhead. The highest-value change for retrospective workloads is asynchronous batching where equivalent inference is supported at a discount: an assumed 50% discount reduces $69 to $34.50. Validate the same held-out set rather than assuming batching preserves accuracy; verify actual rates and model support before budgeting.

## 4. Failure-mode audit

Task 1 runs redaction, scoped retrieval, context packing, tools, JSON validation/repair, and review guardrails. Three failures and controls:

1. **Unsupported active diagnosis:** uncertain or resolved conditions are proposed as active. Scoped certainty cues, source evidence, lookup checks, and CPC review flag contradictions; heuristic checks do not replace adjudication.
2. **Hung tool:** timeout leaves work running. Bounded admission prevents queue growth; structured failure reduces confidence and routes review. Production requires transport deadlines or killable process isolation because running threads cannot be forcibly cancelled.
3. **Plausible ungrounded output:** fabricated citations, reordered quotes, or recalled code weights appear in valid JSON. Allowlist citations, require contiguous normalized quotes, verify metadata against executed tools, and emit missing-information signals. Provenance alone does not prove claim entailment.

## 5. Evaluating correctness and hallucination

Check schema, citations, quoted evidence, tool agreement, forbidden active codes, and abstention deterministically. Build a representative 200-500-chart set independently labeled by two CPCs with disagreements adjudicated. Measure HCC precision/recall, RAF error, unsupported-claim rate, and review/abstention rates; weight false-positive coding heavily. Score claims and HCCs rather than exact strings. An LLM judge can triage entailment but must be calibrated against human labels. Audit high-confidence samples as well as flagged cases, stratify by condition and chart length, and track overrides/calibration after model or prompt changes. The ten-case set is a smoke test, not evidence of general clinical accuracy.

## 6. Deployment decision

For tomorrow's synthetic internal demo, deploy an immutable container behind an authenticated internal gateway with managed secrets and bounded traffic. Monitor request IDs, model/prompt versions, latency, tokens, failures, refusals and repairs without raw clinical content. Retain the previous image/configuration for rollback. A shared API key is only a demo control. Real-data use is inappropriate as-is: first add approved inference agreements, validated de-identification, patient-level access, validated coding/eligibility sources, durable auditing, and a CPC approval workflow. Run shadow evaluation and calibrate thresholds before reliance. Production mode intentionally fails startup until these controls are implemented and reviewed.
