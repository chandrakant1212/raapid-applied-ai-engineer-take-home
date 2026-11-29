# RAAPID Compliance & Audit Policy: AI-Assisted Risk Adjustment Safeguards
Document ID: doc_08_policy_phi_audit_compliance
Document Type: compliance_policy
Policy ID: COMP-009
Owner: RAAPID Clinical Integrity & Privacy Office

## SECTION 1: HUMAN-IN-THE-LOOP (HITL) MANDATORY CHECKPOINTS
AI-generated coding recommendations, policy determinations, and RAF projections are strictly **decision-support artifacts** and MUST NOT auto-submit to CMS RAPS/EDPS or payer claims portals without explicit human sign-off.
Mandatory escalation to a Certified Professional Coder (CPC) or Clinical Documentation Integrity (CDI) specialist is required whenever:
1. Any ICD-10-CM or HCC code is suggested (`suggested_codes` non-empty) for chart capture.
2. Model confidence score is below **0.75** (`confidence < 0.75`).
3. `missing_information` is non-empty (e.g., pending lab workup, missing attestation date, unclear causal linkage).
4. Retrieval confidence is below threshold (`refused_insufficient_context`) or any tool execution fails/times out.

## SECTION 2: PHI/PII DATA HANDLING REQUIREMENTS (PRODUCTION)
Although development and validation environments use strictly synthetic de-identified records (`SYNTH-PT-*`), pointing this service at real clinical notes requires:
- HIPAA Business Associate Agreement (BAA) with the LLM inference provider (Zero-Data-Retention / no training on prompts).
- Pre-LLM automated PHI redaction or tokenization (Safe Harbor / NER de-identification of names, MRNs, SSNs, DOBs, phone numbers) before external API calls, or VPC-hosted private endpoints.
- Encryption in transit (TLS 1.3) and at rest (AES-256 / customer-managed KMS keys), RBAC least-privilege access, and immutable audit logs recording `query_id`, `chunk_ids`, `tool_outputs`, `model_version`, and `reviewer_id` without logging raw unredacted PHI in plain application logs.
