"""Build data/chunks.jsonl from the PDFs. Offline, deterministic, no network.

    python -m corpus.build

Nothing here runs in production. The deployed app reads the index that
``ingest/ingest.py`` wrote to Postgres, so PDF parsing and poppler never enter
the function bundle.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

from .chunk import CHUNK_CHARS, TINY, chunk_section, merge_tiny_chunks, resequence
from .clean import remove_furniture, repair_missing_spaces
from .documents import DOCUMENTS
from .extract import assert_pdf_present, extract_pages
from .structure import Section, build_sections

ROOT = Path(__file__).resolve().parent.parent
OUT_JSONL = ROOT / "data" / "chunks.jsonl"
OUT_PREVIEW = ROOT / "data" / "sections-preview.txt"
OUT_HASHES = ROOT / "data" / "content-hashes.txt"


def percentile(values: list[int], p: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int((p / 100) * len(ordered)))]


def main() -> None:
    all_chunks = []
    preview: list[str] = []
    rows: list[str] = []

    for spec in DOCUMENTS:
        pdf = ROOT / spec.pdf_path
        assert_pdf_present(pdf, spec.sha256)
        pages = extract_pages(spec, ROOT)
        cleaned = repair_missing_spaces(remove_furniture(pages, spec))

        if spec.single_chunk:
            body = reflow_join(cleaned[0].lines)
            doc_chunks = chunk_section(
                spec,
                Section(
                    heading=spec.title,
                    lines=[(1, text) for text in body.split("\n")],
                ),
                1,
            )
            preview.append(
                f"\n===== {spec.id} ({len(pages)} page, {spec.extractor}) — "
                f"{len(doc_chunks)} chunk(s)"
            )
            sections_count = 1
        else:
            sections = build_sections(cleaned, spec.heading_mode)
            sections_count = len(sections)
            doc_chunks = []
            seq = 1
            for section in sections:
                chunks = chunk_section(spec, section, seq)
                seq += len(chunks)
                doc_chunks.extend(chunks)
            preview.append(
                f"\n===== {spec.id}: {len(pages)} pages, {len(sections)} sections, "
                f"{len(doc_chunks)} chunks ({spec.extractor})"
            )
            for s in sections:
                first_page = next((p for p, t in s.lines if t.strip()), 0)
                preview.append(
                    f"  p{first_page:03d}  {s.chapter or '-'}  >  {s.heading or '(no heading)'}"
                )

        raw_count = len(doc_chunks)
        doc_chunks = resequence(merge_tiny_chunks(doc_chunks), spec.id)
        all_chunks.extend(doc_chunks)

        chars = [c.chars for c in doc_chunks]
        rows.append(
            "\t".join(
                str(v)
                for v in (
                    spec.id.ljust(22),
                    len(pages),
                    sections_count,
                    raw_count,
                    len(doc_chunks),
                    percentile(chars, 0),
                    percentile(chars, 50),
                    percentile(chars, 95),
                    percentile(chars, 100),
                    sum(1 for c in doc_chunks if c.chars < TINY),
                    sum(1 for c in doc_chunks if " | " in c.text),
                )
            )
        )

    OUT_JSONL.write_text(
        "\n".join(json.dumps(c.as_dict(), ensure_ascii=False) for c in all_chunks) + "\n",
        encoding="utf-8",
    )
    OUT_PREVIEW.write_text("\n".join(preview) + "\n", encoding="utf-8")
    # Per-chunk content hashes: the durable port proof. Adding a metadata field
    # changes chunks.jsonl but not these, which is exactly the point.
    OUT_HASHES.write_text(
        "\n".join(f"{c.id} {c.content_hash}" for c in all_chunks) + "\n", encoding="utf-8"
    )

    print("doc\tpages\tsections\traw\tchunks\tmin\tmedian\tp95\tmax\tunder220\ttables")
    for row in rows:
        print(row)
    est = [c.est_tokens for c in all_chunks]
    print(f"\ntotal chunks: {len(all_chunks)}  -> {OUT_JSONL}")
    print(f"budget {CHUNK_CHARS} chars (~{CHUNK_CHARS // 4} tokens), overlap 15%")
    print(
        f"est tokens per chunk: median {statistics.median(est):.0f}, "
        f"p95 {percentile(est, 95)}, max {max(est)}; corpus total ~{sum(est)}"
    )
    print(f"section map -> {OUT_PREVIEW}")


def reflow_join(lines: list[str]) -> str:
    """The single-chunk posters: keep the page's lines, but turn the layout's
    column gaps into explicit separators."""
    import re

    body = "\n".join(lines)
    body = re.sub(r" {3,}", " | ", body)
    return re.sub(r" {2,}", " ", body)


if __name__ == "__main__":
    main()
