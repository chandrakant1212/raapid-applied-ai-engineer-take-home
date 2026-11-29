# Task 1 - Grounded GenAI Micro-Service

## Deliverables

- [Runnable code, prompts, tests, and evaluation assets](Raapid/)
- [Walkthrough video](video-walkthrough/RAAPID_walkthrough_final.mp4)
- [Run and test guide](Raapid/RUN_AND_TEST.md)
- [Detailed architecture note](Raapid/docs/TASK1_ARCHITECTURE_NOTE.md)

## Architecture

The service answers coding and payer-policy questions from an eight-document synthetic corpus: four chart notes, coding guidance, payer policy, and compliance guidance. FastAPI and a command-line interface use the same pipeline: redact identifiers in the incoming query, retrieve scoped evidence, call the model and tools, validate the structured response, then apply deterministic guardrails before returning the result.

Retrieval combines lexical BM25 and Gemini-embedding similarity with reciprocal-rank fusion. If a query contains a known synthetic patient ID, the retriever excludes all other patient charts. Unknown IDs and weak matches are refused before model generation. Documents are split on section headings; oversized sections target 950 characters with 160-character overlap. Retrieved context is capped at roughly 3,500 tokens with no more than three chunks from one document. An embedding outage falls back to lexical retrieval.

## Prompt and reasoning design

The repository includes three prompt versions and a [changelog](Raapid/prompts/PROMPT_CHANGELOG.md). The final version treats retrieved chunks and tool outputs as evidence, requires source citations and short quotations, distinguishes documented facts from uncertain or historical conditions, and asks the model to use functions when verification is needed.

The function-calling loop executes three real local Python functions: ICD-10/HCC lookup, payer-eligibility lookup, and a clinical-score calculator. Results are supplied back to the model and recorded in a tool trace. Pydantic defines the response contract. If model output is malformed, the parser extracts a complete JSON object, validates it, and makes one bounded repair attempt using the validation errors. Failure after repair returns a structured result that requires human review.

## Grounding and guardrails

The service does not trust model assertions by themselves. Citation IDs must exist in retrieved chunks, quoted text must occur as one continuous normalized passage, and suggested-code metadata is checked against successful tool results. Certainty checks flag a diagnosis proposed as active when the source says it is historical, resolved, or ruled out. PHI-like identifiers in a query are masked before external model use.

Every response includes an evidence-based confidence assessment, missing information, guardrail flags, and reasons for human review. Suggested coding, coverage, RAF, low-confidence, and partial-information outputs must be reviewed by a human coder before any chart or payer workflow. This project is a decision-support prototype; it does not submit claims or alter patient records.

## Evaluation results

The evaluation set contains ten cases with expected sources, codes, exclusions, tools, confidence bands, and review decisions. The latest offline verification passed **48 tests**, and lexical retrieval passed **10/10** evaluation cases. Historical live reports show prompt versions v1, v2, and v3 passing 8/10, 9/10, and 9/10 respectively. The walkthrough demonstrates a grounded diabetes/CKD response, an insufficient-context refusal, and a reduced-confidence tool-timeout result. Detailed saved reports are in [Raapid/eval/results](Raapid/eval/results).

## Limitations and production path

The prototype uses mock clinical reference tables, a small synthetic corpus, heuristic certainty/confidence checks, synchronous execution, and a ten-case smoke-test evaluation. Citation verification proves provenance but not full clinical entailment. It should not be used with real data as delivered.

For a RAAPID production path, I would use an immutable container behind identity-based access and managed secrets; replace mock integrations with validated coding and eligibility sources; apply approved de-identification and patient authorization controls; persist a hybrid search index; use durable audit logs without raw clinical text; and add a CPC approval queue. Before release, I would run shadow evaluation on independently adjudicated records, measure HCC precision/recall and unsupported-claim rates, calibrate review thresholds, version model/prompt/index releases, and maintain a rollback path.
