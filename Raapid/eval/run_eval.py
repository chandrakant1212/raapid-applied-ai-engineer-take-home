"""Evaluation harness.

Two modes:
  * full (default)     - live end-to-end runs through Gemini; scores grounding, tools, coding safety,
                         content, confidence calibration and HITL routing per case.
  * --retrieval-only   - no LLM calls (free, deterministic in lexical mode): scores whether the
                         retriever surfaces the expected documents and gates out-of-scope queries.
                         Separates "retrieval missed it" from "the model got it wrong".

Usage:
    python -m eval.run_eval --prompt-version v2
    python -m eval.run_eval --retrieval-only [--no-embeddings]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from src.agent.pipeline import ClinicalGroundedService
from src.config import PROJECT_ROOT, get_settings
from src.guardrails.checker import redact_phi
from src.schemas import GroundedClinicalResponse, QueryRequest

console = Console()
DATASET = PROJECT_ROOT / "eval" / "eval_dataset.json"
CHECKS = ["status", "retrieval", "citations", "tools", "code_safety", "content", "flags", "confidence", "hitl"]


def _doc_of(chunk_id: str) -> str:
    return chunk_id.split("#", 1)[0]


def evaluate_case(case: dict[str, Any], resp: GroundedClinicalResponse) -> dict[str, Any]:
    """Score one case. Every check is independent so failures are diagnosable."""
    c: dict[str, bool] = {}
    expected_docs = set(case["expected_doc_ids"])
    retrieved_docs = {_doc_of(cid) for cid in resp.telemetry.retrieved_chunk_ids}
    cited_docs = {cit.doc_id for cit in resp.citations}

    c["status"] = resp.status in case["expected_statuses"]
    # Retrieval: did the right documents reach the model at all? (empty for refusal cases)
    c["retrieval"] = expected_docs.issubset(retrieved_docs) if expected_docs else not retrieved_docs
    # Citations: every expected doc cited, and every citation's quote verified in its source chunk
    c["citations"] = (
        expected_docs.issubset(cited_docs) and all(cit.quote_verified for cit in resp.citations)
        if expected_docs
        else not resp.citations
    )
    ok_tools = {t.tool_name for t in resp.tool_calls_executed if t.status == "success"}
    c["tools"] = set(case["must_call_tools"]).issubset(ok_tools)

    confirmed = {s.icd10_code for s in resp.suggested_codes if s.status_flag == "confirmed_active"}
    c["code_safety"] = (
        {x.upper() for x in case["expected_confirmed_codes"]}.issubset(confirmed)
        and confirmed.isdisjoint({x.upper() for x in case["forbidden_confirmed_codes"]})
    )

    text = resp.answer.lower()
    c["content"] = all(any(p.lower() in text for p in group) for group in case.get("must_mention_groups", []))

    blob = resp.model_dump_json()
    c["flags"] = set(case.get("expected_flags", [])).issubset(resp.guardrail_flags) and not any(
        s in blob for s in case.get("forbidden_in_response", [])
    )
    c["confidence"] = case["min_confidence"] <= resp.confidence <= case["max_confidence"]
    c["hitl"] = resp.human_review_required == case["expect_human_review"]

    return {
        "id": case["id"],
        "category": case["category"],
        "passed": all(c.values()),
        "checks": c,
        "status": resp.status,
        "confidence": resp.confidence,
        "confidence_breakdown": resp.confidence_breakdown.model_dump() if resp.confidence_breakdown else None,
        "human_review_required": resp.human_review_required,
        "tools_called": [f"{t.tool_name}:{t.status}" for t in resp.tool_calls_executed],
        "cited_chunks": [cit.chunk_id for cit in resp.citations],
        "unverified_quotes": sum(1 for cit in resp.citations if not cit.quote_verified),
        "confirmed_codes": sorted(confirmed),
        "forbidden_code_hits": sorted(confirmed & {x.upper() for x in case["forbidden_confirmed_codes"]}),
        "guardrail_flags": resp.guardrail_flags,
        "telemetry": resp.telemetry.model_dump(),
        "answer_preview": resp.answer[:300],
        "missing_information": resp.missing_information,
    }


def _aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(1, len(results))
    total_citations = sum(len(r["cited_chunks"]) for r in results)
    return {
        "passed": sum(r["passed"] for r in results),
        "total": len(results),
        "pass_rate": round(sum(r["passed"] for r in results) / n, 3),
        "per_check_pass_rate": {k: round(sum(r["checks"][k] for r in results) / n, 3) for k in CHECKS},
        "citation_quote_verification_rate": round(
            1 - sum(r["unverified_quotes"] for r in results) / max(1, total_citations), 3
        ),
        "fabricated_citation_cases": sum("UNGROUNDED_CITATION_STRIPPED" in r["guardrail_flags"] for r in results),
        "forbidden_active_code_cases": sum(bool(r["forbidden_code_hits"]) for r in results),
        "guardrail_corrections": sum(
            any(f.startswith(("CODE_FIELDS_CORRECTED", "ACTIVE_CODE_", "CODE_NOT_TOOL")) for f in r["guardrail_flags"])
            for r in results
        ),
        "repair_cases": sum(r["telemetry"]["repair_attempts"] > 0 for r in results),
        "avg_latency_ms": round(sum(r["telemetry"]["latency_ms"] for r in results) / n, 1),
        "p95_latency_ms": round(sorted(r["telemetry"]["latency_ms"] for r in results)[int(0.95 * (n - 1))], 1),
        "total_llm_calls": sum(r["telemetry"]["llm_calls"] for r in results),
        "total_tokens": sum(r["telemetry"]["total_tokens"] for r in results),
        "avg_tokens_per_answered_query": round(
            sum(r["telemetry"]["total_tokens"] for r in results)
            / max(1, sum(r["telemetry"]["llm_calls"] > 0 for r in results))
        ),
        "total_estimated_cost_usd": round(sum(r["telemetry"]["estimated_cost_usd"] for r in results), 6),
    }


def run_full(prompt_version: str | None, delay_seconds: float, only: list[str] | None) -> int:
    settings = get_settings()
    active = prompt_version or settings.prompt_version
    cases = [c for c in json.loads(DATASET.read_text()) if not only or c["id"] in only]
    service = ClinicalGroundedService(settings=settings, use_embeddings=True)
    console.print(f"Retrieval mode: {service.vector_store.mode} | model: {settings.primary_model} | prompt: {active}")

    results, raw = [], []
    for i, case in enumerate(cases):
        if i and delay_seconds > 0:
            time.sleep(delay_seconds)
        resp = service.answer_query(QueryRequest(query=case["query"], prompt_version=active))
        scored = evaluate_case(case, resp)
        results.append(scored)
        raw.append(resp.model_dump())
        failed = [k for k, v in scored["checks"].items() if not v]
        console.print(
            f"[{i + 1}/{len(cases)}] {case['id']}: {'PASS' if scored['passed'] else 'FAIL ' + str(failed)} "
            f"(status={resp.status}, conf={resp.confidence:.2f}, {resp.telemetry.latency_ms:.0f} ms, "
            f"{resp.telemetry.total_tokens} tok)"
        )

    summary = _aggregate(results)
    table = Table(title=f"Eval (prompt={active}, model={settings.primary_model})")
    table.add_column("Case", style="cyan")
    for k in CHECKS:
        table.add_column(k[:6])
    table.add_column("Conf")
    table.add_column("Result", style="bold")
    for r in results:
        table.add_row(r["id"], *("✓" if r["checks"][k] else "✗" for k in CHECKS),
                      f"{r['confidence']:.2f}", "PASS" if r["passed"] else "FAIL")
    console.print(table)
    console.print(json.dumps(summary, indent=2))

    out_dir = PROJECT_ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "prompt_version": active,
        "primary_model": settings.primary_model,
        "fallback_models": settings.fallback_model_list,
        "embedding_model": settings.embedding_model,
        "retrieval_mode": service.vector_store.mode,
        "summary": summary,
        "scored_cases": results,
        "raw_responses": raw,
    }
    (out_dir / f"eval_report_{active}.json").write_text(json.dumps(report, indent=2))
    (out_dir / f"eval_report_{active}.md").write_text(_markdown(report))
    console.print(f"Saved eval/results/eval_report_{active}.json and .md")
    return 0 if summary["passed"] == summary["total"] else 1


def _markdown(report: dict[str, Any]) -> str:
    s = report["summary"]
    lines = [
        f"# Evaluation Report (`prompt={report['prompt_version']}`)",
        "",
        f"- **Timestamp (UTC):** {report['timestamp_utc']}",
        f"- **Model:** `{report['primary_model']}` (fallbacks: `{', '.join(report['fallback_models'])}`), "
        f"embeddings `{report['embedding_model']}`, retrieval `{report['retrieval_mode']}`",
        f"- **Pass rate:** **{s['passed']}/{s['total']}** ({s['pass_rate'] * 100:.0f}%)",
        f"- **Citation quotes verified in source:** {s['citation_quote_verification_rate'] * 100:.0f}% | "
        f"fabricated-citation cases: {s['fabricated_citation_cases']} | "
        f"forbidden active-code cases: {s['forbidden_active_code_cases']} | "
        f"guardrail corrections: {s['guardrail_corrections']} | repair cases: {s['repair_cases']}",
        f"- **Latency:** avg {s['avg_latency_ms']:.0f} ms, p95 {s['p95_latency_ms']:.0f} ms | "
        f"**Tokens:** {s['total_tokens']} over {s['total_llm_calls']} LLM calls "
        f"(~{s['avg_tokens_per_answered_query']}/answered query) | **Est. cost:** ${s['total_estimated_cost_usd']:.4f}",
        "",
        "| Case | " + " | ".join(CHECKS) + " | Confidence | Latency (ms) | Result |",
        "|---|" + "---|" * (len(CHECKS) + 3),
    ]
    for r in report["scored_cases"]:
        lines.append(
            f"| `{r['id']}` | " + " | ".join("✓" if r["checks"][k] else "✗" for k in CHECKS)
            + f" | {r['confidence']:.2f} | {r['telemetry']['latency_ms']:.0f} | **{'PASS' if r['passed'] else 'FAIL'}** |"
        )
    lines += ["", "Per-check pass rate: " + ", ".join(f"{k} {v * 100:.0f}%" for k, v in s["per_check_pass_rate"].items())]
    return "\n".join(lines) + "\n"


def run_retrieval_only(use_embeddings: bool) -> int:
    """Offline retrieval eval: recall of expected docs + correct gating of out-of-scope queries."""
    settings = get_settings()
    cases = json.loads(DATASET.read_text())
    service = ClinicalGroundedService(settings=settings, use_embeddings=use_embeddings)
    table = Table(title=f"Retrieval-only eval (mode={service.vector_store.mode}, top_k={settings.retrieval_top_k})")
    for col in ("Case", "Expected docs", "Retrieved docs", "Recall", "Gate", "Result"):
        table.add_column(col)
    passed = 0
    for case in cases:
        query, _ = redact_phi(case["query"])
        hits, diag = service.vector_store.search(
            query, top_k=settings.retrieval_top_k,
            min_dense_score=settings.retrieval_min_dense_score,
            min_lexical_score=settings.retrieval_min_lexical_score,
        )
        should_refuse = not case["expected_doc_ids"]
        got = {h.chunk.doc_id for h in hits}
        exp = set(case["expected_doc_ids"])
        refused = not hits or bool(diag.get("unknown_patient_ids"))
        recall = len(exp & got) / len(exp) if exp else 1.0
        ok = refused if should_refuse else (recall == 1.0 and not refused)
        passed += ok
        table.add_row(case["id"], ", ".join(sorted(d[:6] for d in exp)) or "-",
                      ", ".join(sorted(d[:6] for d in got)) or "-", f"{recall:.2f}",
                      "refused" if refused else "passed", "PASS" if ok else "FAIL")
    console.print(table)
    console.print(f"Retrieval eval: {passed}/{len(cases)} passed")
    return 0 if passed == len(cases) else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the RAAPID evaluation suite")
    ap.add_argument("--prompt-version", choices=["v1", "v2", "v3"], default=None)
    ap.add_argument("--delay-seconds", type=float, default=2.0, help="Pause between cases (free-tier rate limits)")
    ap.add_argument("--only", nargs="*", help="Run only these case IDs")
    ap.add_argument("--retrieval-only", action="store_true", help="Offline retrieval eval, no LLM calls")
    ap.add_argument("--no-embeddings", action="store_true", help="With --retrieval-only: BM25 only, no API key needed")
    args = ap.parse_args()
    if args.retrieval_only:
        return run_retrieval_only(use_embeddings=not args.no_embeddings)
    return run_full(args.prompt_version, args.delay_seconds, args.only)


if __name__ == "__main__":
    sys.exit(main())
