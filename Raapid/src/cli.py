"""Command-line interface for running grounded clinical queries and inspecting JSON output."""

from __future__ import annotations

import argparse
import json
import sys
from rich.console import Console
from rich.panel import Panel

from src.agent.pipeline import ClinicalGroundedService
from src.config import get_settings
from src.schemas import QueryRequest

console = Console()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RAAPID Grounded Clinical GenAI CLI")
    parser.add_argument("--query", "-q", type=str, help="Natural language clinical or policy query")
    parser.add_argument("--prompt-version", choices=["v1", "v2", "v3"], default=None)
    parser.add_argument("--top-k", type=int, default=None)
    parser.add_argument("--simulate-timeout", action="store_true", help="Simulate tool timeout failure mode")
    parser.add_argument("--json-only", action="store_true", help="Print raw validated JSON only")
    args = parser.parse_args(argv)

    settings = get_settings()
    service = ClinicalGroundedService(settings=settings, use_embeddings=True)

    if args.query:
        req = QueryRequest(
            query=args.query,
            prompt_version=args.prompt_version,
            top_k=args.top_k,
            simulate_tool_timeout=args.simulate_timeout,
        )
        resp = service.answer_query(req)
        if args.json_only:
            print(resp.model_dump_json(indent=2))
        else:
            console.print(Panel(resp.answer, title=f"Status: {resp.status} | Confidence: {resp.confidence} ({resp.confidence_level})"))
            if resp.confidence_breakdown:
                b = resp.confidence_breakdown
                console.print(
                    f"[dim]confidence = min(llm={b.llm_self_reported}, evidence_ceiling={b.evidence_ceiling}, "
                    f"guardrail_cap={b.guardrail_cap}) | retrieval={b.retrieval_signal} "
                    f"citations_verified={b.citation_verification_rate} tools_ok={b.tool_success_rate}[/dim]"
                )
            console.print(f"[bold]Human review:[/bold] {resp.human_review_required} - {resp.human_review_reason}")
            console.print_json(resp.model_dump_json(indent=2))
        return 0

    console.print("[bold cyan]RAAPID Grounded Clinical GenAI Service (Interactive Mode)[/bold cyan]")
    console.print(
        f"Loaded {len(service.chunks)} chunks | Retrieval: {service.vector_store.mode} | "
        f"Model: {settings.primary_model} | Prompt: {settings.prompt_version}"
    )
    console.print("Type a query or 'exit' to quit.\n")
    while True:
        try:
            q = input("Query> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not q or q.lower() in {"exit", "quit"}:
            break
        resp = service.answer_query(
            QueryRequest(
                query=q,
                prompt_version=args.prompt_version,
                top_k=args.top_k,
                simulate_tool_timeout=args.simulate_timeout,
            )
        )
        print(json.dumps(resp.model_dump(), indent=2))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
