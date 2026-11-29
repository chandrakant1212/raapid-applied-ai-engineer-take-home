# Testing and demonstration checklist

## 1. Prepare the interpreter

Open PowerShell in `E:\Raapid\Raapid`. The current system Python passed the offline suite; using it reproduces this environment:

```powershell
cd E:\Raapid\Raapid
python --version
python -m pytest -q
python -m eval.run_eval --retrieval-only --no-embeddings
```

Expected: 48 passing tests and 10/10 retrieval cases. If pytest is absent, follow the clean-environment setup in `IMPLEMENTATION_GUIDE.md`, installing requirements and using that environment's Python for every command. Avoid mixing interpreters. On this host the sandbox blocked Windows event-loop socket creation; ordinary terminal execution passed. A timeout stack in `socketpair` is an environment issue, not evidence of an API assertion failure.

## 2. Configure live access

Edit the existing project `.env` locally and verify that `GEMINI_API_KEY` is configured. Do not paste it into output or record it. Use `PROMPT_VERSION=v3` and `APP_ENV=development`. Model availability/quota must be checked in the live session. Startup may call the embedding API. Keep all documents synthetic.

## 3. Run the assignment cases

```powershell
python -m src.cli -q "For SYNTH-PT-101, which active diabetes and kidney codes are supported, and is retinopathy active?" --json-only
python -m src.cli -q "What is the reimbursement rate for robotic knee arthroplasty in Florida?" --json-only
python -m src.cli -q "Which diabetes codes apply to SYNTH-PT-999?" --json-only
python -m src.cli -q "Look up the HCC for SYNTH-PT-102 chronic systolic heart failure" --simulate-timeout --json-only
```

For the grounded answer, inspect retrieved citation IDs, verified quotes, successful tool calls, supported diabetes/CKD codes, retinopathy exclusion, and required human review. A model can fail a case: record that outcome rather than treating example wording as guaranteed output. Refusal cases should have `refused_insufficient_context`, zero generation calls, and no proposed codes. Timeout should produce a recorded tool failure and review with reduced confidence; inspect `status`, not only the shell exit code. These commands consume provider requests except where caching/refusal avoids them.

The observed live SYNTH-PT-101 response had two verified quotes and one policy quote assembled across separate bullets. That produced `CITATION_QUOTE_NOT_FOUND_IN_SOURCE` and a 0.70 confidence cap. This is a real guardrail finding, distinct from Swagger's example HTTP 422 response. The v3 prompt now requires one continuous source span and discourages unrelated payer calls. Rerun this query and report the actual result; a prompt change cannot guarantee every future quote will verify.

Final spot check of the revised v3 prompt: the same SYNTH-PT-101 query returned `answered`, both suggested codes verified by lookup, three of three quotes verified, confidence 0.905, no guardrail flags, and required human review. The primary model hit HTTP 429 and the fallback model completed the answer in about 59 seconds. The model still called the payer tool and mentioned medication evidence; this is unnecessary for the question and should be acknowledged if shown. This single run does not replace the ten-case live evaluation.

## 4. Exercise HTTP

```powershell
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/docs`. Check health, corpus, and POST `/v1/query` using the same queries. If `SERVICE_API_KEY` is set, include `X-API-Key`. Missing/wrong keys should return 401 on corpus/query. Health should report eight documents indirectly via corpus and a nonempty chunk index. Confirm the response contains schema fields, telemetry, and review reasons. Stop with Ctrl+C.

## 5. Capture evaluation and walkthrough

```powershell
python -m eval.run_eval --prompt-version v3
```

This runs ten live cases and replaces the v3 report files. Preserve historical reports before running if needed. Review every failed check; offline 10/10 retrieval does not imply 10/10 generated answers. Capture current latency, tokens, repair counts, and estimated cost. The completed walkthrough is at `../video-walkthrough/RAAPID_walkthrough_final.mp4`; it covers architecture, a grounded tool-assisted answer, refusal/low confidence, prompt changes, evaluation, and Task 2 tradeoffs.
