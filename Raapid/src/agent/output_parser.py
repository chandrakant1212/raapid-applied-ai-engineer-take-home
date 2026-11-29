"""JSON extraction, Pydantic validation, and the targeted repair loop.

Failure modes handled (each has a unit test in tests/test_core.py):
  * Markdown fences / prose around the object        -> extract_json_text
  * Trailing prose that itself contains braces       -> raw_decode of the FIRST complete object
  * Truncated object (finishReason=MAX_TOKENS)        -> repair prompt asks for a shorter answer
  * Wrong types / missing keys / bad enum values      -> Pydantic ValidationError fed back verbatim
  * Confidence as a percentage (92 or "92%")          -> coerced in the schema, no repair needed
  * Unknown extra keys                                -> ignored by the schema, reported here
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable

from pydantic import ValidationError

from src.schemas import LLMGroundedPayload

logger = logging.getLogger(__name__)

_LEADING_FENCE_RE = re.compile(r"^\s*```(?:json|JSON)?\s*\n?")
_TRAILING_FENCE_RE = re.compile(r"\n?\s*```\s*$")
_DECODER = json.JSONDecoder()

RepairFn = Callable[[str], tuple[str, dict[str, int]]]


class SchemaRepairError(ValueError):
    """Raised when output is still invalid after all repair attempts."""

    def __init__(self, message: str, attempts: int, usage: dict[str, int]) -> None:
        super().__init__(message)
        self.attempts = attempts
        self.usage = usage


def extract_json_text(raw_text: str) -> str:
    """Return the first complete top-level JSON object in ``raw_text``.

    Only *outer* fences are stripped (an inner ``` inside a string value is left alone), and the
    object boundary comes from the JSON decoder rather than ``rfind("}")``, which would swallow
    any trailing prose containing a brace.
    """
    text = _TRAILING_FENCE_RE.sub("", _LEADING_FENCE_RE.sub("", raw_text.strip()))
    start = text.find("{")
    while start != -1:
        try:
            _obj, end = _DECODER.raw_decode(text, start)
            return text[start:end]
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
    return text  # let json.loads raise a precise error for the repair prompt


def parse_and_validate_payload(raw_text: str) -> LLMGroundedPayload:
    """Parse raw model output and validate strictly against LLMGroundedPayload."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Model returned an empty response")
    data = json.loads(extract_json_text(raw_text))
    if not isinstance(data, dict):
        raise ValueError(f"Expected top-level JSON object, got {type(data).__name__}")
    extra = sorted(set(data) - set(LLMGroundedPayload.model_fields))
    if extra:
        logger.info("Ignoring unexpected top-level keys from model: %s", extra)
    return LLMGroundedPayload.model_validate(data)


def build_repair_prompt(raw_text: str, error: Exception, truncated: bool = False) -> str:
    """Minimal, high-signal repair instruction describing the exact failure."""
    if isinstance(error, ValidationError):
        detail = json.dumps(
            [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in error.errors()], indent=1
        )
    else:
        detail = f"{type(error).__name__}: {error}"
    hint = (
        "Your previous output was cut off at the output-token limit. Produce a SHORTER answer "
        "(fewer, tighter sentences; at most 4 citations) so the full JSON object fits.\n"
        if truncated
        else ""
    )
    return (
        "Your previous response failed JSON schema validation.\n"
        f"{hint}"
        f"Validation error:\n{detail}\n\n"
        f"Previous output (may be truncated):\n{raw_text[:3000]}\n\n"
        "Return ONLY the corrected JSON object. Keep the same facts and citations; do not add new "
        "facts that were not in the previous output."
    )


def parse_with_repair(
    initial_raw_text: str,
    repair_fn: RepairFn,
    max_repair_attempts: int = 2,
    truncated: bool = False,
) -> tuple[LLMGroundedPayload, int, dict[str, int]]:
    """Validate model output, calling ``repair_fn`` on parse/schema failure.

    Returns (payload, repair_attempts_used, extra_token_usage).
    Raises SchemaRepairError (carrying attempts + usage for telemetry) if repair fails.
    """
    usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
    current = initial_raw_text
    last_error: Exception | None = None

    for attempt in range(max_repair_attempts + 1):
        try:
            return parse_and_validate_payload(current), attempt, usage
        except (json.JSONDecodeError, ValidationError, ValueError) as exc:
            last_error = exc
            logger.warning("Schema validation failed (attempt %d): %s", attempt, str(exc)[:300])
            if attempt >= max_repair_attempts:
                break
            current, u = repair_fn(build_repair_prompt(current, exc, truncated=truncated and attempt == 0))
            usage["input_tokens"] += u.get("input_tokens", 0)
            usage["output_tokens"] += u.get("output_tokens", 0)
            usage["llm_calls"] += 1

    raise SchemaRepairError(
        f"Failed schema validation after {max_repair_attempts} repair attempts: {last_error}",
        attempts=max_repair_attempts,
        usage=usage,
    )


def llm_response_json_schema() -> dict[str, Any]:
    """JSON Schema for Gemini constrained decoding (``responseJsonSchema``).

    Derived from the Pydantic model so the prompt contract, the decoder constraint and the
    validator can never drift apart. Guardrail-owned fields are removed: the model must not set
    ``quote_verified`` or ``verified_by_tool``.
    """
    schema = LLMGroundedPayload.model_json_schema()

    def _strip(node: Any) -> Any:
        if isinstance(node, dict):
            node = {k: _strip(v) for k, v in node.items() if k != "title"}
            props = node.get("properties")
            if isinstance(props, dict):
                for owned in ("quote_verified", "verified_by_tool"):
                    props.pop(owned, None)
            return node
        if isinstance(node, list):
            return [_strip(v) for v in node]
        return node

    schema = _strip(schema)
    schema["properties"]["confidence"] = {"type": "number", "minimum": 0, "maximum": 1}
    return schema
