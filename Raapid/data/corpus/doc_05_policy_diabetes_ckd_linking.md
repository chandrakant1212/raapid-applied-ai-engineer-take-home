# RAAPID Coding Guideline: Diabetes Mellitus with CKD Linkage & Staging
Document ID: doc_05_policy_diabetes_ckd_linking
Document Type: coding_guideline
Policy ID: POL-COD-002
Effective Year: CY 2026 (CMS-HCC V28)

## SECTION 1: CAUSAL PRESUMPTION ("WITH" RULE)
Under ICD-10-CM Official Guidelines (Section I.A.15):
- The classification presumes a causal relationship between Diabetes Mellitus and Chronic Kidney Disease (CKD) when both appear in the medical record ("with"), UNLESS the provider explicitly documents that the CKD is unrelated to diabetes (e.g., polycystic kidney disease or drug-induced nephropathy without diabetic component).
- When diabetic CKD is present for Type 2 Diabetes:
  - Assign **E11.22** (Type 2 diabetes mellitus with diabetic chronic kidney disease).
  - Use an additional code from category **N18.-** to identify the stage of chronic kidney disease.
  - Do NOT substitute E11.9 (without complications) when diabetic CKD is confirmed.

## SECTION 2: CKD STAGE MAPPING BY eGFR
- Stage 1 (eGFR >= 90 with kidney damage/albuminuria): **N18.1**
- Stage 2 (eGFR 60-89 with kidney damage): **N18.2**
- Stage 3a (eGFR 45-59): **N18.31**
- Stage 3b (eGFR 30-44): **N18.32**
- Stage 4 (eGFR 15-29): **N18.4**
- Stage 5 (eGFR < 15, non-ESRD): **N18.5**
- End-stage renal disease (dialysis): **N18.6**

## SECTION 3: CMS-HCC V28 HIERARCHY & COMBINATION NOTES
- **E11.22** maps to **HCC 37** (Diabetes with Chronic Complications), which supersedes HCC 38 (Diabetes with Glycemic Unspecified / Without Complications) within the diabetes hierarchy.
- **N18.31** (CKD Stage 3a) alone does NOT map to a payment HCC in CMS-HCC V28 (Stage 3b **N18.32** maps to HCC 329; Stage 4 **N18.4** maps to HCC 328), though N18.31 MUST still be coded alongside E11.22 for complete clinical specificity and audit compliance.
- Always verify exact HCC V28 mappings and RAF weights via the authoritative `lookup_icd10_hcc` reference tool rather than relying on memory.
