# Evaluation Report (`prompt=v2`)

- **Timestamp (UTC):** 2026-11-29T06:03:36.991299+00:00
- **Model:** `gemini-flash-lite-latest` (fallbacks: `gemini-3-flash-preview`), embeddings `gemini-embedding-001`, retrieval `hybrid`
- **Pass rate:** **9/10** (90%)
- **Citation quotes verified in source:** 100% | fabricated-citation cases: 0 | forbidden active-code cases: 0 | guardrail corrections: 0 | repair cases: 1
- **Latency:** avg 10368 ms, p95 21776 ms | **Tokens:** 105362 over 33 LLM calls (~13170/answered query) | **Est. cost:** $0.0201

| Case | status | retrieval | citations | tools | code_safety | content | flags | confidence | hitl | Confidence | Latency (ms) | Result |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `eval_01_diabetes_ckd_grounding` | ✓ | ✓ | ✓ | ✓ | ✓ | ✗ | ✓ | ✓ | ✓ | 0.92 | 9227 | **FAIL** |
| `eval_02_resolved_dvt_trap` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.91 | 36958 | **PASS** |
| `eval_03_outpatient_rule_out_trap` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.93 | 9358 | **PASS** |
| `eval_04_cgm_eligibility_synthesis` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.93 | 10618 | **PASS** |
| `eval_05_oncology_ned_distinction` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.94 | 21776 | **PASS** |
| `eval_06_out_of_corpus_refusal` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.00 | 2 | **PASS** |
| `eval_07_policy_unspecified_scope` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.10 | 1722 | **PASS** |
| `eval_08_calculator_and_raf_aggregation` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.88 | 10170 | **PASS** |
| `eval_09_unknown_patient_refusal` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.00 | 2 | **PASS** |
| `eval_10_phi_in_query_redaction` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | 0.89 | 3844 | **PASS** |

Per-check pass rate: status 100%, retrieval 100%, citations 100%, tools 100%, code_safety 100%, content 90%, flags 100%, confidence 100%, hitl 100%
