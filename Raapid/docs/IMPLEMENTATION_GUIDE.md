# RAAPID implementation guide

## 1. Scope and project location

This application answers clinical coding and payer-policy questions using eight synthetic Markdown documents, Gemini generation/embeddings, and local mock tools. It is a decision-support demonstration, not a validated production clinical system.

The canonical application is `E:\Raapid\Raapid`. The workspace root is the Git repository. The older divergent root implementation was archived initially and then permanently removed during the requested assignment cleanup. Existing `.env` files and virtual environments were preserved. Always run commands from the canonical application directory to avoid importing the wrong `src` package.

## 2. Setup

Use Python 3.11 or later. On Windows PowerShell:

```powershell
cd E:\Raapid\Raapid
python -m venv .venv-clean
.\.venv-clean\Scripts\python.exe -m pip install -r requirements.txt
# Only copy if .env does not already exist:
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

On macOS/Linux, use `python3 -m venv .venv-clean` and `.venv-clean/bin/python` for subsequent commands. There is no need to activate the environment when using its interpreter explicitly. Dependencies currently specify minimum versions, so installations are not fully reproducible; capture and review the resolved environment before deployment. Do not copy machine-specific virtual environments between operating systems.

Edit `.env` locally. Set `GEMINI_API_KEY` for live execution. Never include keys in source control or support tickets. Existing environments may lack pytest; installing requirements into the new environment avoids that ambiguity.

## 3. Configuration

| Variable | Default | Purpose |
|---|---|---|
| GEMINI_PRIMARY_MODEL | gemini-flash-lite-latest | Generation model |
| GEMINI_FALLBACK_MODEL | gemini-3-flash-preview | Comma-separated fallback models |
| GEMINI_EMBEDDING_MODEL | gemini-embedding-001 | Dense retrieval model |
| GEMINI_TIMEOUT_SECONDS | 25 | Per-generation HTTP timeout |
| MAX_API_RETRIES | 3 | Generation retries |
| MAX_TOOL_ROUNDS | 8 | Agent turn limit |
| TOOL_TIMEOUT_SECONDS | 5 | Caller wait limit for a tool |
| MAX_REPAIR_ATTEMPTS | 2 | JSON repair budget |
| PROMPT_VERSION | v3 | Versioned system prompt |
| RETRIEVAL_TOP_K | 6 | Retrieved chunk count |
| RETRIEVAL_MIN_SCORE | 0.65 | Dense relevance threshold |
| MAX_CONTEXT_TOKENS | 3500 | Estimated retrieved-context budget |
| CONFIDENCE_REVIEW_THRESHOLD | 0.75 | Human-review routing threshold |
| SERVICE_API_KEY | unset | Optional shared-secret API authentication |
| APP_ENV | development | Production mode is explicitly rejected at API startup |

Model names are configuration defaults, not a guarantee of provider availability. Cost estimates use configurable input/output rates and are not invoices. The context token limit uses a character heuristic and does not include the entire conversation or tool history.

## 4. Request implementation

1. `src/config.py` loads environment-backed settings and paths relative to the canonical source tree.
2. `src/rag/chunker.py` reads Markdown metadata, splits sections, and attaches provenance IDs. Chunk IDs follow section order, so changes to documents can change IDs.
3. `src/rag/vector_store.py` computes BM25 statistics and optionally builds a normalized dense index. Embeddings are cached by model, task type, and text hash. Cache writes use a lock and atomic replacement. Startup embeddings remain sequential; cached runs are faster.
4. `src/agent/pipeline.py` redacts recognized query identifiers, retrieves evidence, refuses unknown synthetic patient IDs or weak matches, and packs context.
5. `src/agent/gemini_client.py` calls Gemini with registered tool declarations, executes calls, records usage, retries eligible failures, and uses configured fallback models. The final budgeted turn requests constrained JSON.
6. `src/agent/output_parser.py` extracts JSON, validates it using Pydantic, and performs bounded repair if needed.
7. `src/guardrails/checker.py` validates citation IDs and contiguous normalized quotes, checks codes against successful tool outputs, checks certainty cues, caps confidence, and routes review.
8. `src/schemas.py` defines the response contract. Responses expose status, evidence, tools, confidence breakdown, review reasons, flags, and telemetry.

## 5. Tools and timeout behavior

`lookup_icd10_hcc` uses a local demonstration reference table. `check_payer_eligibility` uses synthetic patient records. `calculate_clinical_score` implements the supported calculators. Tool success establishes that a function returned, not that an external payer or clinical authority verified the result.

The process has eight tool workers and eight admission slots. Capacity exhaustion returns a structured error immediately; no unbounded task queue builds up. A timeout ends the caller's wait but cannot kill a running Python thread. Slots remain occupied until execution finishes. Truly hung dependencies require process isolation or downstream transport timeouts; a process restart may still be necessary. Keep tool operations idempotent and read-only.

## 6. Run and query

```powershell
.\.venv-clean\Scripts\python.exe -m src.cli -q "Which diabetes codes are supported for SYNTH-PT-101?" --json-only
.\.venv-clean\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

The root endpoint redirects to `/docs`. `GET /v1/health` reports indexing and model configuration; `GET /v1/corpus` lists document metadata; `POST /v1/query` executes a query. Health does not prove the provider is reachable. Generation failures can be returned as HTTP 200 with `status: error`; consumers must inspect the response status.

```powershell
$headers = @{}
# If configured, supply the same secret without putting it in a script:
if ($env:SERVICE_API_KEY) { $headers['X-API-Key'] = $env:SERVICE_API_KEY }
$body = @{query='Which diabetes codes are supported for SYNTH-PT-101?'} | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/v1/query -Method Post -Headers $headers -ContentType application/json -Body $body
```

The server loads `.env`; the calling PowerShell process does not automatically inherit those values. Configure its header accordingly. Use localhost for the demo. The `simulate_tool_timeout` request field is a demonstration hook and must be removed or restricted before exposing the service.

## 7. Verification

```powershell
.\.venv-clean\Scripts\python.exe -m pytest -q
.\.venv-clean\Scripts\python.exe -m eval.run_eval --retrieval-only --no-embeddings
# Optional live evaluation: incurs provider requests and overwrites versioned reports.
.\.venv-clean\Scripts\python.exe -m eval.run_eval --prompt-version v3
```

Offline tests replace generation with fakes. Retrieval-only evaluation validates document recall and refusal gates, not generated clinical accuracy. Saved live reports predate the hardening changes and should not be treated as measurements of the updated implementation.

The previously observed FastAPI test hang was traced to Windows `socket.socketpair()` during event-loop initialization under the execution sandbox. The current 48 tests pass outside that restriction. Do not weaken API checks to bypass this environment issue. Use `-o faulthandler_timeout=20` to obtain a stack trace when diagnosing a repeat.

## 8. Changes made during cleanup

- Established one canonical application location; removed the obsolete duplicate archive during assignment cleanup.
- Initialized Git without staging or committing secrets or files.
- Required contiguous normalized quotations; removed the unsafe bag-of-words acceptance fallback.
- Reset the model-provided tool-verification flag before checking tool evidence.
- Bounded pending tool work to prevent queue growth after timeouts.
- Used atomic, locked embedding-cache writes within one process.
- Removed raw provider errors from health and pipeline response details.
- Rejected API production startup while mock tools and incomplete de-identification remain.
- Added regression tests for quote reordering and tool admission capacity.

## 9. Extending the application

Add synthetic documents under `data/corpus/` with Document ID, Document Type, Patient ID or Policy ID, and `##` sections. Restart the application to rebuild the index. Add evaluation cases before changing retrieval thresholds. For a new tool, implement its function, add its declaration and registry entry, define timeout/error behavior, and test its outputs and failure modes. Changes to prompts should use a new version and compare the same evaluation cases, including failures and token usage.

## 10. Production work still required

The startup guard prevents accidental production mode; it does not certify development mode or prevent an operator exposing it. Production enablement requires replacing the synthetic tools with validated, versioned sources; validated de-identification across ingestion, queries, tool arguments/results, and logs; provider/privacy approval; identity-based patient authorization; rate and concurrency limits; persistent audit storage; and a real human-review workflow. Query patient scoping is retrieval filtering, not authorization.

Quote existence does not prove claim entailment. Certainty detection and confidence are heuristics. Regex PHI masking does not cover names, all dates, or arbitrary identifiers, and corpus documents are embedded as supplied. Use synthetic data only in this implementation. Multiple processes can lose cache entries despite atomic replacement; use a shared database/cache for multiple workers. Add an end-to-end request deadline, cancellation strategy, provider circuit breakers, and load tests before shared deployment.

Dependency locking, CI, image scanning, deployment manifests, monitoring, and disaster recovery remain operational work. A fresh Git repository has no historical commits; review `git status` and ignored-file rules before creating the first commit. There is no remote configured and no deployment was performed.
