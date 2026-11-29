"""Mock external tools wired into the Gemini function-calling reasoning loop."""

from __future__ import annotations

import re
import time
from threading import BoundedSemaphore
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Any

from src.schemas import ToolTraceItem

# Authoritative mock ICD-10-CM -> CMS-HCC V28 reference table
MOCK_ICD10_HCC_DB: dict[str, dict[str, Any]] = {
    "E11.22": {
        "icd10_code": "E11.22",
        "description": "Type 2 diabetes mellitus with diabetic chronic kidney disease",
        "billable": True,
        "hcc_v28": "HCC 37",
        "raf_weight": 0.166,
        "hierarchy_supersedes": ["HCC 38"],
        "coding_guidance": "Pair with N18.- stage code per ICD-10 causal presumption rule.",
        "keywords": ["diabetes", "type 2", "diabetic nephropathy", "diabetic chronic kidney disease", "ckd"],
    },
    "E11.9": {
        "icd10_code": "E11.9",
        "description": "Type 2 diabetes mellitus without complications",
        "billable": True,
        "hcc_v28": "HCC 38",
        "raf_weight": 0.166,
        "hierarchy_supersedes": [],
        "coding_guidance": "Do NOT use when diabetic CKD or other documented diabetic complication is present.",
        "keywords": ["diabetes without complications", "uncomplicated diabetes"],
    },
    "N18.31": {
        "icd10_code": "N18.31",
        "description": "Chronic kidney disease, stage 3a (eGFR 45-59)",
        "billable": True,
        "hcc_v28": None,
        "raf_weight": 0.0,
        "hierarchy_supersedes": [],
        "coding_guidance": "Non-payment in CMS-HCC V28, but mandatory alongside E11.22 for clinical specificity.",
        "keywords": ["ckd stage 3a", "stage 3a", "egfr 52", "chronic kidney disease"],
    },
    "N18.32": {
        "icd10_code": "N18.32",
        "description": "Chronic kidney disease, stage 3b (eGFR 30-44)",
        "billable": True,
        "hcc_v28": "HCC 329",
        "raf_weight": 0.289,
        "hierarchy_supersedes": [],
        "coding_guidance": "Requires documented eGFR 30-44 or explicit Stage 3b documentation.",
        "keywords": ["ckd stage 3b", "stage 3b"],
    },
    "I50.22": {
        "icd10_code": "I50.22",
        "description": "Chronic systolic (congestive) heart failure",
        "billable": True,
        "hcc_v28": "HCC 226",
        "raf_weight": 0.360,
        "hierarchy_supersedes": [],
        "coding_guidance": "Requires MEAT documentation and specificity (chronic systolic / HFrEF).",
        "keywords": ["hfref", "systolic heart failure", "chronic systolic", "heart failure", "lvef"],
    },
    "J44.9": {
        "icd10_code": "J44.9",
        "description": "Chronic obstructive pulmonary disease, unspecified",
        "billable": True,
        "hcc_v28": "HCC 280",
        "raf_weight": 0.328,
        "hierarchy_supersedes": [],
        "coding_guidance": "Verify active MEAT (e.g., spirometry evaluation and inhaler therapy).",
        "keywords": ["copd", "chronic obstructive pulmonary disease", "gold stage"],
    },
    "I82.409": {
        "icd10_code": "I82.409",
        "description": "Acute embolism and thrombosis of unspecified deep veins of lower extremity",
        "billable": True,
        "hcc_v28": "HCC 267",
        "raf_weight": 0.258,
        "hierarchy_supersedes": [],
        "coding_guidance": "ONLY for active acute DVT. Do NOT assign for resolved historical DVT (use Z86.718).",
        "keywords": ["dvt", "deep vein thrombosis"],
    },
    "Z86.718": {
        "icd10_code": "Z86.718",
        "description": "Personal history of other venous thrombosis and embolism",
        "billable": True,
        "hcc_v28": None,
        "raf_weight": 0.0,
        "hierarchy_supersedes": [],
        "coding_guidance": "Use for resolved history of DVT off anticoagulation with no active treatment.",
        "keywords": ["history of dvt", "resolved dvt", "past medical history dvt"],
    },
    "F33.1": {
        "icd10_code": "F33.1",
        "description": "Major depressive disorder, recurrent, moderate",
        "billable": True,
        "hcc_v28": "HCC 155",
        "raf_weight": 0.309,
        "hierarchy_supersedes": [],
        "coding_guidance": "Requires documented severity/recurrence and active MEAT (e.g., PHQ-9 + pharmacotherapy).",
        "keywords": ["major depressive disorder", "depression", "mdd", "phq-9"],
    },
    "E44.0": {
        "icd10_code": "E44.0",
        "description": "Moderate protein-calorie malnutrition",
        "billable": True,
        "hcc_v28": "HCC 48",
        "raf_weight": 0.455,
        "hierarchy_supersedes": [],
        "coding_guidance": "MUST NOT be coded in outpatient encounters if documented as 'rule out', 'query', or unconfirmed.",
        "keywords": ["malnutrition", "protein-calorie malnutrition"],
    },
    "R63.4": {
        "icd10_code": "R63.4",
        "description": "Abnormal weight loss",
        "billable": True,
        "hcc_v28": None,
        "raf_weight": 0.0,
        "hierarchy_supersedes": [],
        "coding_guidance": "Use symptom code when weight loss is documented while malnutrition remains unconfirmed.",
        "keywords": ["weight loss", "unintentional weight loss"],
    },
    "C18.9": {
        "icd10_code": "C18.9",
        "description": "Malignant neoplasm of colon, unspecified",
        "billable": True,
        "hcc_v28": "HCC 21",
        "raf_weight": 0.294,
        "hierarchy_supersedes": [],
        "coding_guidance": "ONLY assign when malignancy is active or receiving active anti-neoplastic therapy; otherwise use Z85.038.",
        "keywords": ["colon cancer", "colon adenocarcinoma", "malignant neoplasm of colon"],
    },
    "Z85.038": {
        "icd10_code": "Z85.038",
        "description": "Personal history of other malignant neoplasm of large intestine",
        "billable": True,
        "hcc_v28": None,
        "raf_weight": 0.0,
        "hierarchy_supersedes": [],
        "coding_guidance": "Use when post-resection/NED on surveillance without ongoing anti-neoplastic treatment.",
        "keywords": ["personal history", "colon adenocarcinoma", "ned", "surveillance"],
    },
    "D64.9": {
        "icd10_code": "D64.9",
        "description": "Anemia, unspecified",
        "billable": True,
        "hcc_v28": None,
        "raf_weight": 0.0,
        "hierarchy_supersedes": [],
        "coding_guidance": "Use while anemia etiology workup (iron studies/B12/folate) is pending.",
        "keywords": ["anemia", "mild anemia"],
    },
}

MOCK_ELIGIBILITY_DB: dict[str, dict[str, Any]] = {
    "SYNTH-PT-101": {
        "patient_id": "SYNTH-PT-101",
        "coverage_active": True,
        "plan_name": "RAAPID Mock Medicare Advantage PPO",
        "effective_date": "2026-01-01",
        "prior_auth_required_for": ["CGM_E2103", "HIGH_COST_IMAGING"],
        "active_pharmacy_claims": ["Metformin 1000mg", "Empagliflozin 10mg", "Lisinopril 20mg"],
        "insulin_claims_last_180_days": False,
        "documented_hypoglycemia_claims": False,
    },
    "SYNTH-PT-102": {
        "patient_id": "SYNTH-PT-102",
        "coverage_active": True,
        "plan_name": "RAAPID Mock Medicare Advantage HMO",
        "effective_date": "2026-01-01",
        "prior_auth_required_for": ["HOME_OXYGEN", "PULMONARY_REHAB"],
        "active_pharmacy_claims": ["Sacubitril/Valsartan", "Carvedilol", "Spironolactone", "Tiotropium"],
        "insulin_claims_last_180_days": False,
        "documented_hypoglycemia_claims": False,
    },
    "SYNTH-PT-103": {
        "patient_id": "SYNTH-PT-103",
        "coverage_active": True,
        "plan_name": "RAAPID Mock Commercial Silver",
        "effective_date": "2026-03-01",
        "prior_auth_required_for": ["OUTPATIENT_NUTRITION_SUPPLEMENTS"],
        "active_pharmacy_claims": ["Sertraline 50mg"],
        "insulin_claims_last_180_days": False,
        "documented_hypoglycemia_claims": False,
    },
    "SYNTH-PT-104": {
        "patient_id": "SYNTH-PT-104",
        "coverage_active": True,
        "plan_name": "RAAPID Mock Medicare Advantage PPO",
        "effective_date": "2026-01-01",
        "prior_auth_required_for": ["PET_CT_SURVEILLANCE"],
        "active_pharmacy_claims": [],
        "insulin_claims_last_180_days": False,
        "documented_hypoglycemia_claims": False,
    },
}


def lookup_icd10_hcc(code_or_term: str) -> dict[str, Any]:
    """Look up ICD-10-CM codes and CMS-HCC V28 weights by exact code or clinical keyword."""
    query = str(code_or_term).strip()
    upper = query.upper()
    if upper in MOCK_ICD10_HCC_DB:
        return {"found": True, "query": query, "matches": [_public_entry(MOCK_ICD10_HCC_DB[upper])]}

    q_lower = query.lower()
    q_words = [w for w in re.findall(r"[a-z0-9.]+", q_lower) if len(w) >= 3]
    scored: list[tuple[int, dict[str, Any]]] = []
    for entry in MOCK_ICD10_HCC_DB.values():
        haystack = " ".join([entry["icd10_code"], entry["description"], *entry["keywords"]]).lower()
        if q_lower and q_lower in haystack:
            scored.append((100, entry))
            continue
        hits = sum(1 for w in q_words if w in haystack)
        if hits:
            scored.append((hits, entry))
    # Rank by number of matched query words so the most specific code is listed first
    scored.sort(key=lambda pair: pair[0], reverse=True)
    matches = [_public_entry(entry) for _score, entry in scored[:5]]
    return {"found": bool(matches), "query": query, "matches": matches}


def _public_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the reference entry without internal search keywords (keeps tool output small)."""
    return {k: v for k, v in entry.items() if k != "keywords"}


def check_payer_eligibility(patient_id: str, service_or_program: str = "GENERAL") -> dict[str, Any]:
    """Check mock payer eligibility, active coverage, and prior-auth status for a synthetic patient."""
    pid = patient_id.strip().upper()
    record = MOCK_ELIGIBILITY_DB.get(pid)
    if not record:
        return {
            "found": False,
            "patient_id": pid,
            "service_or_program": service_or_program,
            "message": f"No synthetic payer record found for {pid}.",
        }
    return {
        "found": True,
        "service_or_program": service_or_program,
        **record,
    }


def calculate_clinical_score(metric: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic clinical calculations: 'bmi', 'ckd_stage', or 'raf_total'."""
    m = metric.strip().lower()
    if m == "bmi":
        weight_kg = float(inputs["weight_kg"])
        height_m = float(inputs["height_m"])
        if height_m <= 0:
            raise ValueError("height_m must be positive")
        bmi = round(weight_kg / (height_m ** 2), 2)
        category = (
            "underweight" if bmi < 18.5 else
            "normal" if bmi < 25.0 else
            "overweight" if bmi < 30.0 else
            "obese"
        )
        return {"metric": "bmi", "bmi": bmi, "category": category}

    if m == "ckd_stage":
        egfr = float(inputs["egfr"])
        if egfr >= 90:
            stage, code = "Stage 1 (if albuminuria/kidney damage present)", "N18.1"
        elif egfr >= 60:
            stage, code = "Stage 2 (if kidney damage present)", "N18.2"
        elif egfr >= 45:
            stage, code = "Stage 3a", "N18.31"
        elif egfr >= 30:
            stage, code = "Stage 3b", "N18.32"
        elif egfr >= 15:
            stage, code = "Stage 4", "N18.4"
        else:
            stage, code = "Stage 5", "N18.5"
        return {"metric": "ckd_stage", "egfr": egfr, "stage": stage, "icd10_code": code}

    if m == "raf_total":
        icd_codes = [str(c).strip().upper() for c in inputs.get("icd10_codes", [])]
        include_base = bool(inputs.get("include_demographic_base", False))
        base_score = 0.32 if include_base else 0.0

        active_hccs: dict[str, float] = {}
        suppressed: list[str] = []
        details: list[dict[str, Any]] = []

        for code in icd_codes:
            entry = MOCK_ICD10_HCC_DB.get(code)
            if not entry:
                details.append({"icd10_code": code, "status": "unknown_code"})
                continue
            hcc = entry["hcc_v28"]
            weight = float(entry["raf_weight"] or 0.0)
            details.append({"icd10_code": code, "hcc_v28": hcc, "raf_weight": weight})
            if hcc:
                active_hccs[hcc] = weight
                for sup in entry.get("hierarchy_supersedes", []):
                    suppressed.append(sup)

        for sup in suppressed:
            active_hccs.pop(sup, None)

        disease_raf = round(sum(active_hccs.values()), 3)
        total_raf = round(disease_raf + base_score, 3)
        return {
            "metric": "raf_total",
            "active_hccs": active_hccs,
            "suppressed_hccs": suppressed,
            "disease_raf_sum": disease_raf,
            "demographic_base_included": base_score,
            "total_raf_score": total_raf,
            "code_details": details,
        }

    raise ValueError(f"Unsupported metric '{metric}'. Choose 'bmi', 'ckd_stage', or 'raf_total'.")


GEMINI_TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "functionDeclarations": [
            {
                "name": "lookup_icd10_hcc",
                "description": (
                    "Authoritative ICD-10-CM and CMS-HCC V28 lookup tool. Call this before "
                    "recommending or discussing any ICD-10 code, HCC category, or RAF weight."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "code_or_term": {
                            "type": "STRING",
                            "description": "Exact ICD-10 code (e.g. 'E11.22') or diagnosis keyword (e.g. 'systolic heart failure').",
                        }
                    },
                    "required": ["code_or_term"],
                },
            },
            {
                "name": "check_payer_eligibility",
                "description": (
                    "Check mock payer enrollment, active coverage, prior-auth rules, and pharmacy claims "
                    "for a synthetic patient ID (e.g. 'SYNTH-PT-101')."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "patient_id": {
                            "type": "STRING",
                            "description": "Synthetic patient ID such as SYNTH-PT-101.",
                        },
                        "service_or_program": {
                            "type": "STRING",
                            "description": "Requested service or policy area, e.g. 'CGM_E2103' or 'GENERAL'.",
                        },
                    },
                    "required": ["patient_id"],
                },
            },
            {
                "name": "calculate_clinical_score",
                "description": (
                    "Deterministic clinical and risk-adjustment calculator. Supports metric='bmi' "
                    "(weight_kg, height_m), metric='ckd_stage' (egfr), or metric='raf_total' (icd10_codes list)."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "metric": {
                            "type": "STRING",
                            "description": "One of: 'bmi', 'ckd_stage', 'raf_total'.",
                        },
                        "inputs": {
                            "type": "OBJECT",
                            "description": "Metric inputs, e.g. {'egfr': 52} or {'icd10_codes': ['I50.22', 'J44.9']}.",
                        },
                    },
                    "required": ["metric", "inputs"],
                },
            },
        ]
    }
]


TOOL_REGISTRY = {
    "lookup_icd10_hcc": lookup_icd10_hcc,
    "check_payer_eligibility": check_payer_eligibility,
    "calculate_clinical_score": calculate_clinical_score,
}


# One shared pool for the process. A per-call ``with ThreadPoolExecutor()`` block looks
# equivalent but is a latent bug: ``__exit__`` calls ``shutdown(wait=True)``, so a hung tool
# blocks the request for the tool's full duration even after the timeout "fires".
_TOOL_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tool")
_TOOL_SLOTS = BoundedSemaphore(8)


def _trace(
    tool_name: str,
    arguments: dict[str, Any],
    status: str,
    t0: float,
    summary: str,
    raw: dict[str, Any],
) -> ToolTraceItem:
    return ToolTraceItem(
        tool_name=tool_name,
        arguments=arguments,
        status=status,  # type: ignore[arg-type]
        duration_ms=round((time.perf_counter() - t0) * 1000, 2),
        result_summary=summary,
        raw_result=raw,
    )


def execute_tool_with_timeout(
    tool_name: str,
    arguments: dict[str, Any],
    timeout_seconds: float = 5.0,
    simulate_timeout: bool = False,
) -> tuple[dict[str, Any], ToolTraceItem]:
    """Execute a registered tool inside a hard timeout and return (payload_for_llm, trace_item).

    Never raises: unknown tools, bad arguments, exceptions and timeouts all come back as a
    structured ``{"status": "error" | "timeout"}`` payload the model (and guardrails) can act on.
    """
    t0 = time.perf_counter()
    fn = TOOL_REGISTRY.get(tool_name)
    if fn is None:
        err = {"status": "error", "error": f"Unknown tool '{tool_name}'"}
        return err, _trace(tool_name, arguments, "error", t0, err["error"], err)

    def _run() -> dict[str, Any]:
        if simulate_timeout:
            # Simulate a hung downstream dependency (well past the SLA)
            time.sleep(timeout_seconds * 4 + 0.5)
        return fn(**arguments)

    # Bound outstanding work: cancellation cannot stop an already running thread.
    if not _TOOL_SLOTS.acquire(blocking=False):
        err = {"status": "error", "error": "Tool capacity exhausted; retry later."}
        return err, _trace(tool_name, arguments, "error", t0, err["error"], err)
    try:
        future = _TOOL_POOL.submit(_run)
    except Exception:
        _TOOL_SLOTS.release()
        raise
    future.add_done_callback(lambda _, slots=_TOOL_SLOTS: slots.release())
    try:
        result = future.result(timeout=timeout_seconds)
    except FuturesTimeoutError:
        future.cancel()
        err = {
            "status": "timeout",
            "error": f"TOOL_TIMEOUT: '{tool_name}' exceeded {timeout_seconds}s SLA; result unavailable.",
        }
        return err, _trace(tool_name, arguments, "timeout", t0, err["error"], err)
    except Exception as exc:  # bad LLM-supplied args (TypeError/KeyError/ValueError) or tool bug
        err = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        return err, _trace(tool_name, arguments, "error", t0, err["error"], err)

    summary = f"OK ({len(result.get('matches', []))} matches)" if "matches" in result else "OK"
    return {"status": "success", "data": result}, _trace(tool_name, arguments, "success", t0, summary, result)
