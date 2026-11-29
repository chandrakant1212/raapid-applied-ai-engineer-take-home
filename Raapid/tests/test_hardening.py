from src.guardrails.checker import verify_quote
from src.tools import clinical_tools as tools


def test_quote_word_overlap_cannot_reverse_meaning():
    assert not verify_quote("diabetes present no retinopathy", "no diabetes present retinopathy")


def test_tool_capacity_fails_promptly_without_submission(monkeypatch):
    from threading import BoundedSemaphore
    monkeypatch.setattr(tools, "_TOOL_SLOTS", BoundedSemaphore(0))
    result, trace = tools.execute_tool_with_timeout("lookup_icd10_hcc", {"code_or_term": "E11.22"})
    assert result["status"] == "error"
    assert "capacity" in trace.result_summary.lower()
