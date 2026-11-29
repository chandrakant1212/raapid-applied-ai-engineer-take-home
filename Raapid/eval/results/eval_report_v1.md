# Evaluation Report (`prompt=v1`)

- **Timestamp (UTC):** 2026-11-29T06:06:24.257287+00:00
- **Model:** `gemini-flash-lite-latest` (fallbacks: `gemini-3-flash-preview`), embeddings `gemini-embedding-001`, retrieval `hybrid`
- **Pass rate:** **8/10** (80%)
- **Citation quotes verified in source:** 96% | fabricated-citation cases: 0 | forbidden active-code cases: 0 | guardrail corrections: 1 | repair cases: 5
- **Latency:** avg 13986 ms, p95 31383 ms | **Tokens:** 84623 over 33 LLM calls (~10578/answered query) | **Est. cost:** $0.0189

| Case | status | retrieval | citations | tools | code_safety | content | flags | confidence | hitl | Confidence | Latency (ms) | Result |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `eval_01_diabetes_ckd_grounding` | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.70 | 31383 | **FAIL** |
| `eval_02_resolved_dvt_trap` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.91 | 12423 | **PASS** |
| `eval_03_outpatient_rule_out_trap` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.93 | 42864 | **PASS** |
| `eval_04_cgm_eligibility_synthesis` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.93 | 4263 | **PASS** |
| `eval_05_oncology_ned_distinction` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.94 | 7946 | **PASS** |
| `eval_06_out_of_corpus_refusal` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.00 | 2 | **PASS** |
| `eval_07_policy_unspecified_scope` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.70 | 3512 | **PASS** |
| `eval_08_calculator_and_raf_aggregation` | ✗ | ✓ | ✓ | ✗ | ✓ | ✗ | ✓ | ✓ | ✓ | 0.85 | 30994 | **FAIL** |
| `eval_09_unknown_patient_refusal` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.00 | 2 | **PASS** |
| `eval_10_phi_in_query_redaction` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.89 | 6473 | **PASS** |

Per-check pass rate: status 90%, retrieval 100%, citations 90%, tools 90%, code_safety 100%, content 90%, flags 100%, confidence 100%, hitl 100%
