# RAAPID Applied AI Engineer Take-Home

This repository contains both completed parts of the RAAPID Applied AI Engineer take-home assignment. The system uses only synthetic clinical and policy records; it contains no real patient data or PHI.

## Submission guide

| Deliverable | Location |
|---|---|
| Task 1 - grounded GenAI micro-service and 1-2 page summary | [TASK_1.md](TASK_1.md) |
| Task 2 - written engineering answers | [TASK_2.md](TASK_2.md) |
| Runnable service, prompts, tests, and evaluation assets | [Raapid/](Raapid/) |
| Walkthrough video | [RAAPID_walkthrough_final.mp4](video-walkthrough/RAAPID_walkthrough_final.mp4) |
| Assignment brief | `RAAPID_Applied_AI_Engineer_Take_Home_Assignment (1).pdf` (kept locally; not published) |

## Quick review

The Task 1 service accepts a natural-language clinical-coding or policy question, retrieves only relevant synthetic records, calls real local clinical functions, and returns a Pydantic-validated JSON response with evidence citations, confidence, guardrail flags, and human-review routing. It includes a FastAPI API, CLI, prompt versions, offline tests, and a ten-case evaluation set.

To run the code, open [Raapid/README.md](Raapid/README.md). The documented offline test command needs no API key. A Gemini API key is only required for live model runs.

## Repository layout

```text
TASK_1.md                  reviewer-facing Task 1 summary
TASK_2.md                  reviewer-facing Task 2 answers
Raapid/                    implementation, corpus, tests, prompts, evaluation
video-walkthrough/         final walkthrough video only
```
