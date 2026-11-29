"""Environment-backed runtime configuration.

Every setting is read from the environment at construction time (``Settings()``), so tests
and the eval harness can override values with ``monkeypatch.setenv`` without import-order bugs.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _env_str(name: str, default: str) -> str:
    return field(default_factory=lambda: os.getenv(name, default))


def _env_float(name: str, default: float) -> float:
    return field(default_factory=lambda: float(os.getenv(name, str(default))))


def _env_int(name: str, default: int) -> int:
    return field(default_factory=lambda: int(os.getenv(name, str(default))))


@dataclass(frozen=True)
class Settings:
    """Application runtime configuration."""

    # --- Model provider -------------------------------------------------------------------
    gemini_api_key: str = _env_str("GEMINI_API_KEY", "")
    gemini_base_url: str = _env_str(
        "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
    )
    primary_model: str = _env_str("GEMINI_PRIMARY_MODEL", "gemini-flash-lite-latest")
    # Comma-separated, tried in order after the primary model is exhausted.
    fallback_models: str = _env_str("GEMINI_FALLBACK_MODEL", "gemini-3-flash-preview")
    embedding_model: str = _env_str("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
    timeout_seconds: float = _env_float("GEMINI_TIMEOUT_SECONDS", 25.0)
    max_api_retries: int = _env_int("MAX_API_RETRIES", 3)
    max_tool_rounds: int = _env_int("MAX_TOOL_ROUNDS", 8)
    max_output_tokens: int = _env_int("MAX_OUTPUT_TOKENS", 4096)

    # --- Tools / parsing ------------------------------------------------------------------
    tool_timeout_seconds: float = _env_float("TOOL_TIMEOUT_SECONDS", 5.0)
    max_repair_attempts: int = _env_int("MAX_REPAIR_ATTEMPTS", 2)

    # --- Prompting ------------------------------------------------------------------------
    prompt_version: str = _env_str("PROMPT_VERSION", "v3")

    # --- Retrieval ------------------------------------------------------------------------
    chunk_target_chars: int = _env_int("CHUNK_TARGET_CHARS", 950)
    chunk_overlap_chars: int = _env_int("CHUNK_OVERLAP_CHARS", 160)
    retrieval_top_k: int = _env_int("RETRIEVAL_TOP_K", 6)
    retrieval_min_dense_score: float = _env_float("RETRIEVAL_MIN_SCORE", 0.65)
    retrieval_min_lexical_score: float = _env_float("RETRIEVAL_MIN_LEXICAL_SCORE", 1.0)
    max_context_tokens: int = _env_int("MAX_CONTEXT_TOKENS", 3500)

    # --- Guardrails -----------------------------------------------------------------------
    confidence_review_threshold: float = _env_float("CONFIDENCE_REVIEW_THRESHOLD", 0.75)

    # --- Telemetry (USD per 1M tokens; set to your contracted model tier) -----------------
    input_cost_per_1m_usd: float = _env_float("INPUT_COST_PER_1M_USD", 0.15)
    output_cost_per_1m_usd: float = _env_float("OUTPUT_COST_PER_1M_USD", 0.60)
    log_level: str = _env_str("LOG_LEVEL", "INFO")

    # --- Paths ----------------------------------------------------------------------------
    corpus_dir: Path = PROJECT_ROOT / "data" / "corpus"
    prompts_dir: Path = PROJECT_ROOT / "prompts"
    cache_dir: Path = PROJECT_ROOT / ".cache"

    @property
    def fallback_model_list(self) -> list[str]:
        return [m.strip() for m in self.fallback_models.split(",") if m.strip()]


def get_settings() -> Settings:
    """Return a fresh Settings instance reading the current environment."""
    return Settings()
