"""Section-aware clinical and policy document chunker with context-window budgeting."""

from __future__ import annotations

import re
from pathlib import Path
from src.schemas import DocumentChunk, RetrievedChunk


HEADER_PATTERN = re.compile(r"^##\s+(.+)$", re.MULTILINE)


def estimate_tokens(text: str) -> int:
    """Estimate token count conservatively (~4 characters per English/clinical token)."""
    return max(1, (len(text) + 3) // 4)


def parse_document_metadata(raw_text: str, filename_stem: str) -> dict[str, str | None]:
    """Extract structured header metadata from a synthetic clinical or policy markdown file."""
    meta: dict[str, str | None] = {
        "doc_id": filename_stem,
        "doc_type": "unknown",
        "patient_id": None,
        "policy_id": None,
    }
    for line in raw_text.splitlines()[:15]:
        lower = line.lower()
        if lower.startswith("document id:"):
            meta["doc_id"] = line.split(":", 1)[1].strip()
        elif lower.startswith("document type:"):
            meta["doc_type"] = line.split(":", 1)[1].strip()
        elif lower.startswith("patient id:"):
            meta["patient_id"] = line.split(":", 1)[1].strip()
        elif lower.startswith("policy id:"):
            meta["policy_id"] = line.split(":", 1)[1].strip()
    return meta


def _split_oversized_section(
    body: str,
    target_chars: int,
    overlap_chars: int,
) -> list[tuple[str, int, int]]:
    """Split a long section along paragraph/line boundaries while preserving overlap."""
    if len(body) <= target_chars:
        return [(body.strip(), 0, len(body))]

    paragraphs = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    # Fallback to single-line splits if a single paragraph is larger than target_chars
    units: list[str] = []
    for para in paragraphs:
        if len(para) <= target_chars:
            units.append(para)
        else:
            lines = [ln for ln in para.splitlines() if ln.strip()]
            units.extend(lines if len(lines) > 1 else [para[i : i + target_chars] for i in range(0, len(para), max(1, target_chars - overlap_chars))])

    slices: list[tuple[str, int, int]] = []
    current_parts: list[str] = []
    current_len = 0
    cursor = 0

    for unit in units:
        sep_len = 2 if current_parts else 0
        if current_parts and current_len + sep_len + len(unit) > target_chars:
            joined = "\n\n".join(current_parts).strip()
            start = max(0, body.find(joined, max(0, cursor - overlap_chars)))
            end = start + len(joined)
            slices.append((joined, start, end))
            cursor = end

            # Keep trailing overlap text from the previous chunk
            overlap_tail = joined[-overlap_chars:].strip() if overlap_chars > 0 else ""
            current_parts = [overlap_tail] if overlap_tail else []
            current_len = len(overlap_tail)

        current_parts.append(unit)
        current_len += (2 if len(current_parts) > 1 else 0) + len(unit)

    if current_parts:
        joined = "\n\n".join(current_parts).strip()
        start = max(0, body.find(joined[: min(40, len(joined))], max(0, cursor - overlap_chars)))
        end = min(len(body), start + len(joined))
        slices.append((joined, start, end))

    return slices


def chunk_document(
    file_path: Path,
    target_chars: int = 950,
    overlap_chars: int = 160,
) -> list[DocumentChunk]:
    """Chunk a markdown clinical note or policy document along section boundaries."""
    raw_content = file_path.read_text(encoding="utf-8")
    meta = parse_document_metadata(raw_content, file_path.stem)
    doc_id = meta["doc_id"] or file_path.stem
    doc_type = meta["doc_type"] or "unknown"
    patient_id = meta["patient_id"]
    policy_id = meta["policy_id"]

    matches = list(HEADER_PATTERN.finditer(raw_content))
    sections: list[tuple[str, str, int]] = []

    if not matches:
        sections.append(("FULL_DOCUMENT", raw_content.strip(), 0))
    else:
        preamble = raw_content[: matches[0].start()].strip()
        if preamble:
            sections.append(("HEADER_METADATA", preamble, 0))
        for idx, match in enumerate(matches):
            sec_title = match.group(1).strip()
            sec_start = match.end()
            sec_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_content)
            sec_body = raw_content[sec_start:sec_end].strip()
            if sec_body:
                sections.append((sec_title, sec_body, match.start()))

    chunks: list[DocumentChunk] = []
    chunk_counter = 1
    scope_tag = f"Patient: {patient_id}" if patient_id else (f"Policy: {policy_id}" if policy_id else f"Type: {doc_type}")

    for sec_title, sec_body, base_offset in sections:
        sub_slices = _split_oversized_section(sec_body, target_chars=target_chars, overlap_chars=overlap_chars)
        for sub_text, rel_start, rel_end in sub_slices:
            if not sub_text:
                continue
            chunk_id = f"{doc_id}#c{chunk_counter:02d}"
            chunk_counter += 1
            prefixed_text = (
                f"[{chunk_id} | {doc_id} | {scope_tag} | Section: {sec_title}]\n{sub_text}"
            )
            chunks.append(
                DocumentChunk(
                    chunk_id=chunk_id,
                    doc_id=doc_id,
                    doc_type=doc_type,
                    patient_id=patient_id,
                    policy_id=policy_id,
                    section=sec_title,
                    text=prefixed_text,
                    raw_text=sub_text,
                    char_start=base_offset + rel_start,
                    char_end=base_offset + rel_end,
                    token_estimate=estimate_tokens(prefixed_text),
                )
            )
    return chunks


def load_corpus_chunks(
    corpus_dir: Path,
    target_chars: int = 950,
    overlap_chars: int = 160,
) -> list[DocumentChunk]:
    """Ingest all markdown documents in corpus_dir into deterministic section-aware chunks."""
    all_chunks: list[DocumentChunk] = []
    for path in sorted(corpus_dir.glob("*.md")):
        all_chunks.extend(chunk_document(path, target_chars=target_chars, overlap_chars=overlap_chars))
    return all_chunks


def pack_chunks_within_budget(
    retrieved: list[RetrievedChunk],
    max_context_tokens: int,
) -> tuple[list[RetrievedChunk], bool]:
    """Select ranked chunks without exceeding the context-window token budget.

    Returns (selected_chunks, budget_truncated).
    """
    selected: list[RetrievedChunk] = []
    used_tokens = 0
    truncated = False

    for item in retrieved:
        cost = item.chunk.token_estimate
        if selected and used_tokens + cost > max_context_tokens:
            truncated = True
            continue
        if cost > max_context_tokens and not selected:
            # Trim extreme single oversized chunk defensively rather than overflowing prompt
            truncated = True
            trimmed_text = item.chunk.text[: max_context_tokens * 4]
            trimmed_chunk = item.chunk.model_copy(
                update={
                    "text": trimmed_text + "\n[TRUNCATED_TO_CONTEXT_BUDGET]",
                    "token_estimate": max_context_tokens,
                }
            )
            selected.append(item.model_copy(update={"chunk": trimmed_chunk}))
            break
        selected.append(item)
        used_tokens += cost

    return selected, truncated
