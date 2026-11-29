# Assignment alignment and submission checklist

Source: the four-page RAAPID Applied AI Engineer take-home PDF retained at the repository root. This checklist maps the completed implementation and submission artifacts to the requirements.

| Requirement | Evidence | Status |
|---|---|---|
| 5-10 synthetic documents | Eight files in `data/corpus/` | Implemented |
| Natural-language query and relevant chunks | API/CLI; hybrid in-memory index | Implemented |
| Grounded answers and inline references | Prompts; citation/quote guardrails; refusal gate | Implemented; live behavior must be demonstrated |
| Executed tool/function in reasoning | Three registered functions and Gemini loop | Implemented; offline loop tests pass |
| Validated JSON and repair | Pydantic schemas and bounded repair | Implemented/tested |
| Chunk size/overlap and long-document plan | Chunker; Task 1 architecture note | Included |
| Prompt v1 -> v2 iteration with explanation | Three prompt files and changelog | Included |
| At least two failure modes | Refusal, malformed JSON, timeout, rate-limit fallback | Implemented/tested |
| 5-10 evaluation queries with scored results | Ten cases; runner; saved historical reports; offline lexical run passes 10/10 | Completed |
| Confidence/missing-information and HITL | Response fields and deterministic routing | Implemented |
| PHI/PII handling discussion | Task 1 note and Task 2 deployment answer | Included; synthetic data only |
| Cost, latency, scale and limitations | Task 1 note; Task 2 cost answer | Included; estimates labeled |
| Short Task 1 note | `TASK1_ARCHITECTURE_NOTE.md` | Completed in concise Markdown |
| Six Task 2 answers | `TASK2_WRITTEN_ANSWERS.md` | Completed in concise Markdown |
| Live end-to-end answer and refusal/low-confidence case | Grounded diabetes/CKD answer, refusal, and simulated timeout are shown in the walkthrough | Demonstrated |
| 5-10 minute walkthrough/video link | `../video-walkthrough/RAAPID_walkthrough_final.mp4` | Completed |

Mock tools and an in-memory index are explicitly allowed; real payer integration and a hosted vector database are not assignment prerequisites. Production controls are discussed, not represented as implemented. Citation matching cannot prove every claim is supported; inspect live outputs and report failures honestly.

The final submission contains the code/repository, the short Task 1 note, the Task 2 written answers, the walkthrough video, and supporting evaluation material. Review the final note pagination if exporting to PDF: Markdown has no fixed page count.
