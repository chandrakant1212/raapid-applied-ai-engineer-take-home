"""Gemini REST client: retries with backoff, model fallback, native function calling, and
schema-constrained JSON for the final/repair turns.

Kept dependency-free (plain httpx) so every request/response the service relies on is visible
and mockable in tests.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.schemas import ToolTraceItem
from src.tools.clinical_tools import GEMINI_TOOL_DECLARATIONS, execute_tool_with_timeout

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
RETRY_DELAY_RE = re.compile(r"retry(?:\s+in|Delay\"?:\s*\")\s*([0-9]+(?:\.[0-9]+)?)s", re.IGNORECASE)


class GeminiClientError(RuntimeError):
    """Raised when the primary and every fallback model fail."""


@dataclass
class AgentRunState:
    """Mutable record of one agent run. Filled incrementally so that, if a later call fails,
    the pipeline can still report which tools ran and what tokens were spent."""

    tool_trace: list[ToolTraceItem] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    llm_calls: int = 0
    model_used: str = ""
    fallback_triggered: bool = False
    finish_reason: str = ""
    raw_text: str = ""


class GeminiAgentClient:
    """Thin REST client for Gemini generateContent + function calling."""

    def __init__(
        self,
        api_key: str,
        primary_model: str,
        fallback_models: list[str] | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 25.0,
        tool_timeout_seconds: float = 5.0,
        max_retries: int = 3,
        max_output_tokens: int = 4096,
    ) -> None:
        self.api_key = api_key
        self.primary_model = primary_model
        self.fallback_models = [m for m in (fallback_models or []) if m and m != primary_model]
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.tool_timeout_seconds = tool_timeout_seconds
        self.max_retries = max_retries
        self.max_output_tokens = max_output_tokens

    # ---------------------------------------------------------------------------------------
    # HTTP with retry + fallback
    # ---------------------------------------------------------------------------------------
    @staticmethod
    def _compute_backoff(resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return min(45.0, float(retry_after))
            except ValueError:
                pass
        match = RETRY_DELAY_RE.search(resp.text)
        if match and resp.status_code == 429:
            return min(45.0, float(match.group(1)) + 0.5)
        base = 2.0 if resp.status_code == 429 else 0.7
        return min(30.0, base * (2**attempt) + random.uniform(0.1, 0.4))

    def _post_generate(self, model: str, payload: dict[str, Any]) -> tuple[dict[str, Any], str, bool]:
        """POST generateContent. Retries 429/5xx/network errors with backoff, then falls back
        through ``fallback_models``. Non-retryable 4xx errors raise immediately."""
        if not self.api_key:
            raise GeminiClientError("GEMINI_API_KEY is missing.")

        headers = {"Content-Type": "application/json", "X-goog-api-key": self.api_key}
        models_to_try = [model] + [m for m in self.fallback_models if m != model]
        last_exc: Exception | None = None

        for idx, active_model in enumerate(models_to_try):
            url = f"{self.base_url}/models/{active_model}:generateContent"
            has_next_model = idx < len(models_to_try) - 1
            for attempt in range(self.max_retries):
                try:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        resp = client.post(url, headers=headers, json=payload)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    logger.warning("Network/timeout on %s (attempt %d/%d): %s",
                                   active_model, attempt + 1, self.max_retries, exc)
                    if attempt < self.max_retries - 1:
                        time.sleep(0.7 * (2**attempt) + random.uniform(0.1, 0.3))
                    continue

                if resp.status_code in RETRYABLE_STATUS_CODES:
                    last_exc = GeminiClientError(f"HTTP {resp.status_code} on {active_model}: {resp.text[:200]}")
                    delay = self._compute_backoff(resp, attempt)
                    logger.warning("Gemini %s HTTP %s (attempt %d/%d); backoff %.2fs",
                                   active_model, resp.status_code, attempt + 1, self.max_retries, delay)
                    # Quota exhaustion rarely clears in seconds: after one retry, prefer a fallback model.
                    if resp.status_code == 429 and has_next_model and attempt >= 1:
                        break
                    if attempt < self.max_retries - 1:
                        time.sleep(delay)
                    continue

                if resp.status_code >= 400:
                    raise GeminiClientError(f"HTTP {resp.status_code} on {active_model}: {resp.text[:300]}")
                return resp.json(), active_model, idx > 0

            if has_next_model:
                logger.warning("Falling back from %s to %s", active_model, models_to_try[idx + 1])

        raise GeminiClientError(f"All Gemini generation attempts failed: {last_exc}")

    @staticmethod
    def _extract_usage(resp: dict[str, Any]) -> tuple[int, int]:
        """Input and *billed* output tokens (thinking tokens are billed as output)."""
        meta = resp.get("usageMetadata", {})
        out = int(meta.get("candidatesTokenCount", 0)) + int(meta.get("thoughtsTokenCount", 0))
        return int(meta.get("promptTokenCount", 0)), out

    @staticmethod
    def _candidate(resp: dict[str, Any]) -> tuple[dict[str, Any], str]:
        candidates = resp.get("candidates") or []
        if not candidates:
            block = resp.get("promptFeedback", {}).get("blockReason", "unknown")
            raise GeminiClientError(f"Gemini returned no candidates (blockReason={block})")
        cand = candidates[0]
        return cand.get("content", {}) or {}, str(cand.get("finishReason", ""))

    @staticmethod
    def _text_of(content: dict[str, Any]) -> str:
        return "\n".join(
            p["text"] for p in content.get("parts", []) if p.get("text") and not p.get("thought")
        ).strip()

    def _record(self, state: AgentRunState, resp: dict[str, Any], model: str, used_fb: bool) -> None:
        in_tok, out_tok = self._extract_usage(resp)
        state.input_tokens += in_tok
        state.output_tokens += out_tok
        state.llm_calls += 1
        state.model_used = model
        state.fallback_triggered = state.fallback_triggered or used_fb

    # ---------------------------------------------------------------------------------------
    # Agent loop
    # ---------------------------------------------------------------------------------------
    def run_with_tools(
        self,
        system_prompt: str,
        user_prompt: str,
        response_schema: dict[str, Any] | None = None,
        max_tool_rounds: int = 8,
        simulate_tool_timeout: bool = False,
        state: AgentRunState | None = None,
    ) -> AgentRunState:
        """Multi-turn function calling until the model returns a final text turn.

        Each round the model may emit ``functionCall`` parts; we execute them locally (with a
        hard timeout) and return ``functionResponse`` parts. The final round withholds tools and
        forces schema-constrained JSON so the loop always terminates with a parseable answer.
        """
        state = state or AgentRunState()
        state.model_used = state.model_used or self.primary_model
        contents: list[dict[str, Any]] = [{"role": "user", "parts": [{"text": user_prompt}]}]
        cache: dict[str, dict[str, Any]] = {}

        for round_idx in range(max_tool_rounds):
            final_round = round_idx == max_tool_rounds - 1
            gen_cfg: dict[str, Any] = {"temperature": 0.1, "maxOutputTokens": self.max_output_tokens}
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": contents,
                "generationConfig": gen_cfg,
            }
            if final_round:
                gen_cfg["responseMimeType"] = "application/json"
                if response_schema:
                    gen_cfg["responseJsonSchema"] = response_schema
                if round_idx > 0:
                    # Say *why* tools disappeared, so the model reports unverified items as gaps
                    # instead of claiming the tool "was not available".
                    contents.append({"role": "user", "parts": [{"text": (
                        "Tool-call budget exhausted. Return the final JSON now using only the context "
                        "and tool results above; list anything you could not verify in missing_information."
                    )}]})
            else:
                payload["tools"] = GEMINI_TOOL_DECLARATIONS

            resp, model, used_fb = self._post_generate(state.model_used, payload)
            self._record(state, resp, model, used_fb)
            content, finish = self._candidate(resp)
            state.finish_reason = finish
            calls = [p["functionCall"] for p in content.get("parts", []) if "functionCall" in p]

            if not calls:
                state.raw_text = self._text_of(content)
                return state

            # Echo the model turn unchanged (it carries thoughtSignature parts Gemini requires).
            contents.append(content)
            response_parts: list[dict[str, Any]] = []
            for fc in calls:
                name = fc.get("name", "")
                args = fc.get("args", {}) or {}
                key = f"{name}:{json.dumps(args, sort_keys=True)}"
                if key in cache:
                    result = {**cache[key], "note": "Duplicate call; result already provided above."}
                else:
                    result, trace = execute_tool_with_timeout(
                        name, args, timeout_seconds=self.tool_timeout_seconds,
                        simulate_timeout=simulate_tool_timeout,
                    )
                    cache[key] = result
                    state.tool_trace.append(trace)
                response_parts.append({"functionResponse": {"name": name, "response": {"result": result}}})
            contents.append({"role": "user", "parts": response_parts})

        raise GeminiClientError(f"Exceeded max_tool_rounds ({max_tool_rounds}) without a final response.")

    def repair_json(
        self,
        system_prompt: str,
        repair_prompt: str,
        response_schema: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> tuple[str, dict[str, int]]:
        """Schema-constrained repair pass (temperature 0, ``responseJsonSchema``)."""
        gen_cfg: dict[str, Any] = {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "maxOutputTokens": self.max_output_tokens,
        }
        if response_schema:
            gen_cfg["responseJsonSchema"] = response_schema
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": repair_prompt}]}],
            "generationConfig": gen_cfg,
        }
        resp, _model, _fb = self._post_generate(model or self.primary_model, payload)
        in_tok, out_tok = self._extract_usage(resp)
        content, _finish = self._candidate(resp)
        return self._text_of(content), {"input_tokens": in_tok, "output_tokens": out_tok}
