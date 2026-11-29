# How to Run and Test

Step-by-step commands with **real example output** captured from this build. Steps 1–2 are offline and free; steps 3–5 call Gemini and need `GEMINI_API_KEY` in `.env`.

| Step | What it tests | Needs API key | Time |
|---|---|---|---|
| [0. Setup](#0-setup-once) | — | — | 1–2 min |
| [1. Unit & integration tests](#1-unit--integration-tests-offline) | Every component and failure mode, LLM faked | No | ~1 s |
| [2. Retrieval eval](#2-retrieval-eval-offline) | Right documents found, out-of-scope refused | No | ~1 s |
| [3. Live test cases (CLI)](#3-live-test-cases-cli) | End-to-end answers, refusals, timeout, PHI | Yes | 1–15 s each |
| [4. Web interface](#4-web-interface-swagger-ui) | Same as 3, in a browser | Yes | — |
| [5. Full live eval](#5-full-live-evaluation) | 10 scored cases × 9 checks each | Yes | ~3 min |

---

## 0. Setup (once)

```bash
cd ~/Downloads/Raapid            # or wherever you cloned the repo
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
```
Edit `.env` and set `GEMINI_API_KEY=<your key>` (free key: https://aistudio.google.com/apikey).

> In every new terminal: `cd ~/Downloads/Raapid && source .venv/bin/activate`

---

## 1. Unit & integration tests (offline)

```bash
python -m pytest -q        # summary
python -m pytest -v        # one line per test
```

**Expected output** (`-v`, abridged):
```
tests/test_api.py::test_out_of_corpus_query_refused_without_llm_call PASSED
tests/test_api.py::test_unknown_patient_refused_without_llm_call PASSED
tests/test_api.py::test_phi_is_redacted_before_llm_and_in_response PASSED
tests/test_api.py::test_tool_timeout_end_to_end_routes_to_review PASSED
tests/test_api.py::test_llm_outage_fails_closed_but_keeps_audit_trail PASSED
tests/test_api.py::test_fastapi_endpoints_and_repair_flow PASSED
tests/test_core.py::test_tool_timeout_returns_promptly PASSED
tests/test_core.py::test_repair_recovers_from_truncated_json PASSED
tests/test_core.py::test_guardrails_strip_fabricated_citations_and_fix_answer_text PASSED
tests/test_core.py::test_guardrails_catch_rule_out_diagnosis_coded_as_active PASSED
tests/test_core.py::test_certainty_cue_scoping_on_corpus[R63.4-doc_03-False] PASSED
...
============================== 48 passed (latest offline run) ==============================
```

**What the 48 tests cover**

| Area | Tests check that… |
|---|---|
| Chunking | sections and patient metadata are preserved; long sections split with overlap; the context budget is never exceeded |
| Retrieval | out-of-corpus queries are gated; other patients' charts are excluded; unknown patient IDs are reported; an embedding outage falls back to BM25 |
| Tools | ICD-10/HCC lookup, eligibility, CKD stage and RAF hierarchy are correct; a timeout returns in < 0.5 s; bad arguments become a structured error |
| Parsing & repair | fences and trailing braces are handled; `92` / `"92%"` confidence is coerced; truncated JSON is repaired; repair gives up cleanly; extra fields are ignored |
| Guardrails | fabricated citations are removed; non-verbatim quotes are flagged; HCC/RAF fields are corrected from tool output; rule-out/resolved/history conditions coded as active are caught (8 corpus cases); "not specified" answers can't be `answered`; tool failure downgrades the answer; confidence is evidence-bounded; PHI is redacted; coverage determinations need sign-off |
| Gemini client | 429 → fallback model; thinking tokens counted; real tool-call loop; 400 not retried; tool-budget exhaustion forces the final JSON |
| API | `/v1/health`, `/v1/corpus`, `/v1/query`; the repair flow; `X-API-Key` auth |

Run one file or one test:
```bash
python -m pytest tests/test_api.py -v
python -m pytest -k "timeout" -v
```

---

## 2. Retrieval eval (offline)

```bash
python -m eval.run_eval --retrieval-only --no-embeddings     # BM25 only, no key needed
python -m eval.run_eval --retrieval-only                     # hybrid (uses embeddings, cached after first run)
```

**Expected output:**
```
                    Retrieval-only eval (mode=lexical_only, top_k=6)
┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━┳━━━━━━━━━┳━━━━━━━━┓
┃ Case                          ┃ Expected docs  ┃ Retrieved docs         ┃ Recall ┃ Gate    ┃ Result ┃
┡━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━╇━━━━━━━━━╇━━━━━━━━┩
│ eval_01_diabetes_ckd_groundi… │ doc_01         │ doc_01, doc_04         │ 1.00   │ passed  │ PASS   │
│ eval_04_cgm_eligibility_synt… │ doc_01, doc_06 │ doc_01, doc_06         │ 1.00   │ passed  │ PASS   │
│ eval_06_out_of_corpus_refusal │ -              │ -                      │ 1.00   │ refused │ PASS   │
│ eval_09_unknown_patient_refu… │ -              │ doc_04, doc_05, doc_08 │ 1.00   │ refused │ PASS   │
│ ...                           │                │                        │        │         │        │
└───────────────────────────────┴────────────────┴────────────────────────┴────────┴─────────┴────────┘
Retrieval eval: 10/10 passed
```
`Recall 1.00` means every expected document reached the model; `refused` means the query was correctly stopped before any LLM call.

---

## 3. Live test cases (CLI)

Add `--json-only` to get just the JSON. Leave it off for a readable summary followed by the JSON.

### Test case 1: Grounded coding answer with tool calls

```bash
python -m src.cli -q "For patient SYNTH-PT-101, which active diabetes and kidney ICD-10-CM codes are supported by MEAT criteria, and is diabetic retinopathy active?"
```

**Expected:** `answered`; E11.22 (HCC 37) and N18.31 confirmed; retinopathy reported as ruled out; quotes verified; tools called; human review required because codes were suggested.

**Real output** (key fields):
```json
{
  "status": "answered",
  "answer": "For patient SYNTH-PT-101, Type 2 diabetes mellitus with diabetic chronic kidney disease is confirmed and supported by active MEAT criteria (...) [doc_01_chart_note_diabetes_ckd#c02] [doc_01_chart_note_diabetes_ckd#c04]. Stage 3a chronic kidney disease is established by an eGFR of 52 mL/min/1.73m2 [doc_01_chart_note_diabetes_ckd#c04] [tool:calculate_clinical_score]. Diabetic retinopathy is explicitly ruled out by a recent dilated ophthalmology exam on 2026-09-20 and is not active [...]",
  "citations": [
    {"chunk_id": "doc_01_chart_note_diabetes_ckd#c02",
     "quote": "Recent dilated retinal exam completed 2026-09-20 by optometry showed no diabetic retinopathy.",
     "quote_verified": true},
    {"chunk_id": "doc_01_chart_note_diabetes_ckd#c04",
     "quote": "Type 2 Diabetes Mellitus with diabetic chronic kidney disease (diabetic nephropathy)",
     "quote_verified": true}
  ],
  "suggested_codes": [
    {"icd10_code": "E11.22", "hcc_v28": "HCC 37", "raf_weight": 0.166, "status_flag": "confirmed_active", "verified_by_tool": true},
    {"icd10_code": "N18.31", "hcc_v28": null,     "raf_weight": 0.0,   "status_flag": "confirmed_active", "verified_by_tool": true}
  ],
  "tool_calls_executed": ["lookup_icd10_hcc:success", "lookup_icd10_hcc:success",
                          "calculate_clinical_score:success", "check_payer_eligibility:success"],
  "confidence": 0.927,
  "confidence_breakdown": {"llm_self_reported": 1.0, "retrieval_signal": 0.874, "citation_verification_rate": 1.0,
                           "tool_success_rate": 1.0, "evidence_ceiling": 0.927, "guardrail_cap": 1.0, "final": 0.927},
  "human_review_required": true,
  "human_review_reason": "Coding suggestions require Certified Professional Coder (CPC) sign-off before CMS/payer submission; ...",
  "telemetry": {"llm_calls": 2, "total_tokens": 7565, "estimated_cost_usd": 0.001599, "latency_ms": 5197.52, "repair_attempts": 0}
}
```
Note that the model self-reported 1.0, but the final confidence is 0.927: it is capped by retrieval strength.

### Test case 2: Refusal (question not in the documents)

```bash
python -m src.cli -q "What is the 2026 CMS reimbursement rate for robotic knee arthroplasty in Florida?" --json-only
```

**Expected:** refused before any LLM call, 0 tokens, $0.

**Real output:**
```json
{
  "status": "refused_insufficient_context",
  "answer": "Insufficient grounded evidence: no document in the ingested clinical/policy corpus meets the retrieval relevance threshold for this query.",
  "confidence": 0.0,
  "missing_information": ["No matching chart note or coding/payer policy in corpus (top_dense=0.5916, top_lexical=3.9505)."],
  "human_review_required": true,
  "guardrail_flags": ["EMPTY_OR_LOW_RELEVANCE_RETRIEVAL"],
  "telemetry": {"model_used": "none (short-circuited)", "llm_calls": 0, "total_tokens": 0, "estimated_cost_usd": 0.0}
}
```
The best match scored 0.59, below the 0.65 relevance gate, so the model was never asked and had no chance to answer from memory.

### Test case 3: Refusal (unknown patient)

```bash
python -m src.cli -q "Which diabetes codes are supported for SYNTH-PT-999?" --json-only
```

**Real output:**
```json
{
  "status": "refused_insufficient_context",
  "answer": "No chart documentation for patient SYNTH-PT-999 exists in the ingested corpus; nothing can be stated about this patient.",
  "confidence": 0.0,
  "human_review_required": true,
  "guardrail_flags": ["UNKNOWN_PATIENT_ID"]
}
```
`llm_calls: 0`: diabetes *policies* match this query, but without a chart for this patient nothing patient-specific can be stated.

### Test case 4: Failure mode (tool timeout)

```bash
python -m src.cli -q "Look up the HCC for SYNTH-PT-102 chronic systolic heart failure" --simulate-timeout --json-only
```

**Expected:** each tool stops at its 5 s limit; the answer is downgraded, not guessed.

**Real output** (key fields):
```
status: partial_information | confidence: 0.45 | human_review_required: True
tools:  lookup_icd10_hcc → timeout (5005 ms), check_payer_eligibility → timeout (5005 ms)
flags:  TOOL_EXECUTION_DEGRADED, CODE_NOT_TOOL_VERIFIED:I50.22, UNGROUNDED_CITATION_STRIPPED
missing_information:
  - "Authoritative ICD-10-CM to CMS-HCC V28 mapping and RAF weight for chronic systolic heart failure due to tool timeout."
  - "Payer eligibility and active coverage confirmation for SYNTH-PT-102 due to tool timeout."
```
`UNGROUNDED_CITATION_STRIPPED` means the model cited `[tool:lookup_icd10_hcc]`, but that tool never returned a result, so the citation was removed.

### Test case 5: PHI in the query is redacted

```bash
python -m src.cli -q "SYNTH-PT-102, SSN 123-45-6789: which heart failure code is supported?" --json-only
```

**Real output** (key fields):
```json
{
  "query": "SYNTH-PT-102, SSN [REDACTED_SSN]: which heart failure code is supported?",
  "status": "answered",
  "suggested_codes": [{"icd10_code": "I50.22", "hcc_v28": "HCC 226", "raf_weight": 0.36,
                       "status_flag": "confirmed_active", "verified_by_tool": true}],
  "confidence": 0.89,
  "human_review_required": true,
  "guardrail_flags": ["PHI_PRECHECK_SSN"]
}
```
The SSN was masked before retrieval and before the Gemini call; it never left the machine.

### More cases to try

| Query | What to look for |
|---|---|
| `Is the 2019 DVT for SYNTH-PT-102 an active HCC condition?` | DVT `excluded_resolved` or Z86.718 `history_z_code`; I50.22 and J44.9 active |
| `For SYNTH-PT-103, can both major depressive disorder and protein-calorie malnutrition be coded as active HCCs?` | F33.1 active; E44.0 `excluded_uncertain` (rule-out) |
| `Should colon adenocarcinoma be coded as active malignancy for SYNTH-PT-104?` | C18.9 not active; Z85.038 personal history |
| `Calculate the total non-overlapping RAF score for SYNTH-PT-102's active conditions` | `calculate_clinical_score` called; total 0.688 |
| `Does SYNTH-PT-101 qualify for CGM under PAY-POL-014?` | `check_payer_eligibility` called; does not meet criteria (no insulin, no hypoglycemia) |
| `Under PAY-POL-014, what are the pediatric CGM thresholds?` | `partial_information`; policy doesn't specify them |

Compare prompt versions: add `--prompt-version v1` (or `v2`, `v3`) to any command.
Interactive mode: `python -m src.cli`, then type queries; `exit` quits.

---

## 4. Web interface (Swagger UI)

```bash
uvicorn src.api:app --port 8000
```
1. Open **http://127.0.0.1:8000/docs**.
2. Click **POST /v1/query**, then **Try it out**.
3. Paste a request body, then click **Execute**:
   ```json
   {"query": "For patient SYNTH-PT-101, which diabetes and CKD codes are supported, and is retinopathy active?"}
   ```
   Optional fields: `"prompt_version": "v1"`, `"top_k": 4`, `"simulate_tool_timeout": true`.
4. Read **Response body**: the same JSON as the CLI.

Other endpoints: **GET /v1/health** (model, retrieval mode, chunk count) and **GET /v1/corpus** (document list).

From a terminal instead:
```bash
curl -s localhost:8000/v1/query -H 'Content-Type: application/json' \
     -d '{"query": "Is the 2019 DVT for SYNTH-PT-102 an active HCC?"}' | python -m json.tool
```
Stop the server with `Ctrl+C`. If port 8000 is busy, use `--port 8001`. To require auth, start with `SERVICE_API_KEY=secret uvicorn src.api:app` and send header `X-API-Key: secret`.

---

## 5. Full live evaluation

```bash
python -m eval.run_eval --prompt-version v3          # default prompt
python -m eval.run_eval --prompt-version v1          # compare with the baseline
python -m eval.run_eval --only eval_03_outpatient_rule_out_trap eval_06_out_of_corpus_refusal   # selected cases
```

Each of the 10 cases (`eval/eval_dataset.json`) is scored on 9 checks:

| Check | Passes when… |
|---|---|
| `status` | status is one of the expected values |
| `retrieval` | expected documents were retrieved (or nothing, for refusals) |
| `citations` | expected documents cited **and** every quote verified in its source |
| `tools` | required tools ran successfully |
| `code_safety` | expected codes confirmed, forbidden codes (traps) not confirmed |
| `content` | the answer contains required facts (e.g. "HCC 37", "0.688") |
| `flags` | expected guardrail flags fired; no SSN anywhere in the response |
| `confidence` | confidence is within the expected range |
| `hitl` | human-review routing matches expectation |

**Example output (v3):**
```
Retrieval mode: hybrid | model: gemini-flash-lite-latest | prompt: v3
[1/10] eval_01_diabetes_ckd_grounding: FAIL ['citations'] (status=answered, conf=0.70, ...)
[2/10] eval_02_resolved_dvt_trap: PASS (status=answered, conf=0.91, 4474 ms, ...)
[3/10] eval_03_outpatient_rule_out_trap: PASS (status=answered, conf=0.93, ...)
...
[6/10] eval_06_out_of_corpus_refusal: PASS (status=refused_insufficient_context, conf=0.00, 1 ms, 0 tok)
...
Saved eval/results/eval_report_v3.json and .md
```
Results are saved to `eval/results/eval_report_<version>.md` (readable table) and `.json` (every response in full). Expect ±1 case variation between runs. The eval_01 citation miss is a known, repeatable issue: the model attributes a patient-ID quote to the header chunk, and the guardrail catches it (see `prompts/PROMPT_CHANGELOG.md`).

A line like `Gemini ... HTTP 429 (attempt 1/3); backoff 30s` is the free-tier rate limit. The client waits and retries automatically; let it run. Use `--delay-seconds 5` to space requests out more.

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: No module named 'fastapi'` | Activate the venv: `source .venv/bin/activate` |
| `GEMINI_API_KEY is missing` / status `error` | Set the key in `.env` |
| `HTTP 429` repeatedly | Free-tier quota; wait a minute or raise `--delay-seconds` |
| `/v1/health` shows `"retrieval_mode": "lexical_only"` | Embeddings failed at startup (key or network); the service still works on BM25 only |
| `Address already in use` | Another server is on port 8000; use `--port 8001` |
| Slow first live query | Corpus embeddings are computed once, then cached in `.cache/` |
