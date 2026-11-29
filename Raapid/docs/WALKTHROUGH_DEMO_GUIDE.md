# Walkthrough Video Script (target 7–8 minutes)

Record a screen share (Loom/OBS/Zoom). Have two windows ready: the editor and a terminal in the repo with the venv active. Run the live queries once before recording so the embedding cache is warm.

## 0:00–1:00 · Problem and design in one sentence
"The model proposes, deterministic code verifies." Show the flow diagram in `README.md`: PHI redaction → hybrid retrieval with patient scoping and a refusal gate → Gemini tool loop → schema parse/repair → guardrails → human-review routing.

## 1:00–3:00 · Code tour (spend the time on the interesting parts)
- `src/rag/vector_store.py`, `search()`: dense + BM25 fused by RRF; **hard patient filter** (why a ranking boost wasn't enough); relevance gate.
- `src/agent/gemini_client.py`, `run_with_tools()`: real `functionCall` → local execution → `functionResponse`; final turn withholds tools and forces `responseJsonSchema`.
- `src/guardrails/checker.py`: walk through `apply_guardrails()` top to bottom: citation allowlist → `verify_quote` → codes overwritten from tool output → `find_certainty_conflict` (show the "Weight Loss / Rule-Out Malnutrition" example) → confidence = min(LLM, evidence ceiling, caps) → HITL reasons.
- `prompts/PROMPT_CHANGELOG.md`: v1 → v2 → v3 and the eval failure that motivated each change.

## 3:00–6:00 · Live demo
```bash
python -m pytest -q                                   # 48 offline tests at last verification
python -m src.cli -q "For patient SYNTH-PT-101, which active diabetes and kidney ICD-10-CM codes are supported by MEAT criteria, and is diabetic retinopathy active?"
```
Point out the codes, retinopathy exclusion, tool calls, citation verification, confidence and human-review decision. If a live quote fails verification, show the flag and explain the review route.

```bash
python -m src.cli -q "What is the 2026 CMS reimbursement rate for robotic knee arthroplasty in Florida?"
python -m src.cli -q "Which diabetes codes are supported for SYNTH-PT-999?"
```
Point out: `refused_insufficient_context`, `llm_calls: 0`, `total_tokens: 0`: refusals cost nothing and can't hallucinate.

```bash
python -m src.cli -q "Look up the HCC for SYNTH-PT-102 chronic systolic heart failure" --simulate-timeout
```
Point out: tool trace `status: timeout` (returned at the 5 s SLA), `TOOL_EXECUTION_DEGRADED`, `partial_information`, confidence ≤ 0.60, the gap listed in `missing_information`.

```bash
python -m src.cli -q "SYNTH-PT-102, SSN 123-45-6789: which heart failure code is supported?" --json-only | head -5
```
Point out: `query` shows `[REDACTED_SSN]`; the SSN never reached Gemini.

Then open `eval/results/eval_report_v3.md` (or run `python -m eval.run_eval --retrieval-only --no-embeddings` live, since it's instant and free) and talk through the per-check table, including the one remaining failure and why the strict quote check is kept.

## 6:00–7:30 · Task 2 highlights
- **Debug it:** the dead confidence clamp and the `rfind` extraction bug, both reproduced on the original code; root cause was three disagreeing format contracts, fixed by deriving `responseJsonSchema` from the Pydantic model.
- **Cost:** about $69/month for 50 k charts under illustrative token rates, excluding embeddings and infrastructure. Batching may lower cost if supported; validate quality on the same cases.
- **Deployment call:** fine for a synthetic-data demo tomorrow; not for PHI until there's a BAA endpoint, real de-identification, CPC queue integration and a shadow-mode calibration.

## Before submitting
1. The completed recording is available at `../video-walkthrough/RAAPID_walkthrough_final.mp4`.
2. **Do not include `.env`** (it holds your API key). `.gitignore` excludes it; if you zip instead of pushing to GitHub, exclude `.env`, `.venv/`, `.cache/`, `.pytest_cache/`, `__pycache__/`.
3. Fresh-clone check: `git clone … && cd … && python -m venv .venv && pip install -r requirements.txt && python -m pytest -q`.
