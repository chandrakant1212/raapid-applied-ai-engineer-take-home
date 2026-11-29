# Task 2 - Written Engineering Answers

## 1. Debugging prompt parsing

An unsafe parser such as `raw[raw.find('{'):raw.rfind('}')+1]` fails when valid JSON is followed by prose containing another brace, or when the model response is truncated. I would detect this with JSON decoding and schema validation, record failure type and repair rate by model/prompt version, and avoid logging raw sensitive payloads. Task 1 uses `JSONDecoder.raw_decode` to read one complete object, validates it with Pydantic, and performs one bounded repair attempt. The larger design lesson is to treat generated content as an untrusted protocol: constrain decoding from a defined schema and validate every response, including a repaired one.

## 2. RAG, long context, and fine-tuning

RAG is the default for changing coding guidance and payer rules because its evidence is updateable and citeable. Long context is useful for a longitudinal patient chart where chronology and scattered evidence are important; retrieval still selects the relevant rules and provides source anchors. Fine-tuning is appropriate for repeatable behavior such as extraction or schema adherence once enough adjudicated examples exist, but it should not become the source of current policy. The decision should be driven by false-positive HCC rate, coverage, latency, and cost measurements rather than context size alone.

## 3. Cost and latency estimate

For 50,000 charts per month, assume 7,000 input tokens and 550 output tokens per chart, including context, instructions, and two model turns around a tool call. At illustrative rates of $0.15 per million input tokens and $0.60 per million output tokens, the model cost is about **$69/month**; at $3 and $15 rates, it is about **$1,462.50/month**. Embeddings, retries, and infrastructure are additional costs. Two model turns at one to three seconds each give roughly three to six seconds per chart before queueing. The best cost reduction for retrospective work is asynchronous batching where equivalent inference is supported and validated against a held-out accuracy set.

## 4. Failure-mode audit

First, an uncertain or resolved condition could be suggested as active. Source citations, certainty checks, tool verification, and human coder review reduce this risk, but do not replace clinical adjudication. Second, a timed-out tool could leave work running. Bounded admission, a structured partial result, lower confidence, and review routing prevent silent failure; production should use transport deadlines or killable process isolation. Third, an answer can look plausible while containing fabricated citations, reordered quotes, or recalled code weights. Citation allowlists, contiguous-quote checks, tool-result verification, and missing-information signals make that visible, although provenance alone does not prove every clinical claim.

## 5. Evaluating correctness and hallucination

I would build a representative 200-500-chart set independently labeled by two certified professional coders, with disagreements adjudicated. Evaluation would measure HCC precision/recall, RAF error, unsupported-claim rate, abstention/review rate, citation and tool agreement, and false-positive coding risk. Claims and HCCs should be scored rather than exact wording. An LLM judge may triage likely entailment failures but must be calibrated against human labels. After launch, audit both high-confidence and flagged cases, stratify results by condition and chart length, and track human overrides after any model, prompt, or retrieval change.

## 6. Deployment decision

For a synthetic internal demonstration, I would deploy an immutable container behind an authenticated internal gateway with managed secrets, bounded traffic, request and version telemetry, and a rollback image. I would not use this build with real clinical data yet. It first needs approved model/data agreements, validated de-identification, patient-level access controls, validated coding and eligibility sources, durable audit trails, and a CPC approval workflow. Shadow evaluation and calibrated thresholds should precede operational reliance.
