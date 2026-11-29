# RAAPID Take-Home: Grounded Clinical & Risk-Adjustment GenAI Micro-Service

Start with [assignment alignment](docs/ASSIGNMENT_ALIGNMENT.md) and the [current testing checklist](docs/TESTING_CHECKLIST.md). Current offline verification is 48 passing tests and 10/10 lexical retrieval cases. Saved live results below are historical; the finished walkthrough demonstrates the grounded, refusal, and low-confidence paths.

A small service that answers clinical-coding and payer-policy questions **only** from an ingested corpus of synthetic chart notes and policies. It retrieves the relevant chunks, calls real tools (ICD-10/HCC lookup, payer eligibility, clinical calculator) inside a Gemini function-calling loop, returns a **schema-validated JSON** object with inline citations, and runs every answer through deterministic guardrails that decide whether a human coder must review it.

| Deliverable | Where |
|---|---|
| Task 1 code | `src/`, `prompts/`, `eval/`, `tests/` |
| Task 1 architecture note | [docs/TASK1_ARCHITECTURE_NOTE.md](docs/TASK1_ARCHITECTURE_NOTE.md) |
| Task 2 written answers | [docs/TASK2_WRITTEN_ANSWERS.md](docs/TASK2_WRITTEN_ANSWERS.md) |
| Prompt iterations v1 → v2 → v3 | [prompts/PROMPT_CHANGELOG.md](prompts/PROMPT_CHANGELOG.md) |
| Eval results (live runs) | [eval/results/](eval/results/) |
| How to run & test (with example outputs) | [RUN_AND_TEST.md](RUN_AND_TEST.md) |
| Walkthrough video | [RAAPID_walkthrough_final.mp4](../video-walkthrough/RAAPID_walkthrough_final.mp4) · script in [docs/WALKTHROUGH_DEMO_GUIDE.md](docs/WALKTHROUGH_DEMO_GUIDE.md) |

## How a query flows

```
query
  │ 1. PHI redaction ............ SSN/MRN/DOB/phone/email masked BEFORE any external call
  │ 2. Hybrid retrieval ......... Gemini embeddings + BM25, fused with RRF
  │      ├─ patient scoping ..... other patients' charts excluded; unknown patient → refuse
  │      └─ relevance gate ...... weak match → refuse (0 LLM tokens)
  │ 3. Context budget ........... ≤ 3,500 tokens of ranked chunks
  │ 4. Gemini tool loop ......... lookup_icd10_hcc · check_payer_eligibility · calculate_clinical_score
  │                               (5 s hard timeout per tool; retries + model fallback on 429/5xx)
  │ 5. Parse + repair ........... Pydantic schema; repair call uses Gemini constrained JSON decoding
  │ 6. Guardrails ............... citation allowlist · verbatim-quote check · code fields vs tool output
  │                               · rule-out/resolved scope check · evidence-bounded confidence · HITL
  ▼
GroundedClinicalResponse (JSON)
```

The model **proposes**; deterministic code **verifies**. Citations, quotes, HCC categories, RAF weights and confidence are checked against the corpus and tool outputs rather than trusted.

## Quick start

Requires Python 3.11+ and a free [Google AI Studio](https://aistudio.google.com/apikey) key (only needed for live runs; the test suite is fully offline).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # Windows: copy .env.example .env
# edit .env → GEMINI_API_KEY=...
```

### 1. Offline tests (no API key, ~1 s)
```bash
python -m pytest -q
```
48 tests: chunking/overlap, patient scoping, embedding-outage fallback, tool timeout and capacity, JSON extraction/repair, percentage-confidence coercion, citation and quote verification, code-field correction from tool output, rule-out/resolved scope detection, PHI redaction before the LLM call, 429 fallback, tool-budget exhaustion, API auth.

### 2. Live queries (CLI)
```bash
# Grounded coding answer with tool calls
python -m src.cli -q "For patient SYNTH-PT-101, which active diabetes and kidney ICD-10-CM codes are supported by MEAT criteria, and is diabetic retinopathy active?"

# Refusal: question not covered by the corpus (no LLM call is made)
python -m src.cli -q "What is the 2026 CMS reimbursement rate for robotic knee arthroplasty in Florida?"

# Refusal: patient not in corpus
python -m src.cli -q "Which diabetes codes are supported for SYNTH-PT-999?"

# Failure mode: tool timeout → partial_information, low confidence, human review
python -m src.cli -q "Look up the HCC for SYNTH-PT-102 chronic systolic heart failure" --simulate-timeout

# PHI in the query is redacted before it leaves the process
python -m src.cli -q "SYNTH-PT-102, SSN 123-45-6789: which heart failure code is supported?"
```
Add `--json-only` for raw JSON, `--prompt-version v1|v2|v3` to compare prompts, or run with no `-q` for interactive mode.

### 3. HTTP service
```bash
uvicorn src.api:app --port 8000      # interactive docs at http://127.0.0.1:8000/docs
curl -s localhost:8000/v1/query -H 'Content-Type: application/json' \
     -d '{"query": "Is the 2019 DVT for SYNTH-PT-102 an active HCC?"}' | python -m json.tool
```
`GET /v1/health` (models, retrieval mode, chunk count) · `GET /v1/corpus` · `POST /v1/query`. Set `SERVICE_API_KEY` to require an `X-API-Key` header.

### 4. Evaluation
```bash
python -m eval.run_eval --retrieval-only --no-embeddings   # offline, free: retrieval recall + refusal gating
python -m eval.run_eval --prompt-version v3                # live end-to-end, 10 cases, writes eval/results/
```

## Results (live, `gemini-flash-lite-latest`, 10-case eval)

| Prompt | Pass | Quotes verified | Fabricated citations | Forbidden active codes | JSON repair cases | Avg / p95 latency | LLM calls | Tokens | Est. cost | Failed checks |
|---|---|---|---|---|---|---|---|---|---|---|
| `v1` | **8/10** | 96% | 0 | 0 | 5/10 | 14.0 s / 31.4 s | 33 | 84,623 | $0.0189 | 01:citations; 08:status,tools,content |
| `v2` | **9/10** | 100% | 0 | 0 | 1/10 | 10.4 s / 21.8 s | 33 | 105,362 | $0.0201 | 01:content |
| `v3` | **9/10** | 94% | 0 | 0 | 1/10 | 5.4 s / 9.6 s | 19 | 69,108 | $0.0146 | 01:citations |

Refusal cases (out-of-corpus, unknown patient) make **0 LLM calls**. Latency includes free-tier 429 back-offs where they occurred. Failed checks are listed as `eval_NN:check`.

Every case is scored on 9 independent checks (status, retrieval recall, citations incl. verbatim quote, required tools, code safety, required content, guardrail flags, confidence range, human-review routing), so a failure says *where* the system broke. Full per-case output: `eval/results/eval_report_v*.md|json`.

## Repository layout
```
data/corpus/            8 synthetic docs: 4 chart notes (SYNTH-PT-101..104), 2 coding guidelines, 1 payer policy, 1 compliance policy
prompts/                system_v1.md, system_v2.md, system_v3.md (default), PROMPT_CHANGELOG.md
src/config.py           env-backed settings
src/schemas.py          Pydantic contracts (LLM payload, response, telemetry, confidence breakdown)
src/rag/                chunker.py (section-aware + overlap + budget), vector_store.py (hybrid RRF, gating, scoping)
src/tools/              clinical_tools.py (mock ICD-10/HCC DB, eligibility DB, calculators, timeout executor)
src/agent/              gemini_client.py (REST, retries, fallback, tool loop), output_parser.py, pipeline.py
src/guardrails/         checker.py (PHI, citations, quotes, code checks, certainty scope, confidence, HITL)
src/api.py, src/cli.py  FastAPI service and CLI
eval/                   eval_dataset.json (10 cases), run_eval.py, results/
tests/                  test_core.py (unit), test_api.py (pipeline + HTTP, LLM faked)
```

## Data notice
All documents and patient IDs are synthetic; no real PHI is used. Production PHI requirements are in the architecture note §3.
