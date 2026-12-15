"""Chunk assembly.

Design, in the order it matters:

 1. Sections first. A chunk never crosses a section boundary, so a chunk about
    "SEVERE JAUNDICE" cannot absorb half of the next classification.
 2. Paragraph packing, not blind windowing. Paragraphs are packed up to the
    character budget, so a bulleted list stays with the lead-in that gives it
    meaning ("Any one or more of the following signs:").
 3. 15% overlap at paragraph granularity. A character-level overlap would cut
    mid-sentence and duplicate half-words into the index.
 4. A breadcrumb on the embedded text, not on the stored text. "IMCI sick young
    infant > THEN, CHECK FOR JAUNDICE." is often what makes the chunk
    retrievable, but it must not appear inside the passage a citation shows.
 5. Pages are carried on the paragraph, not guessed from the text. A chunk's
    citation has to point at the pages the passage is printed on, and matching
    reflowed text back to a source line gets it wrong the moment a paragraph
    spans a page break.

Budget is 2,600 characters, about 650 tokens at the usual four characters per
English token. It is a character budget because no Gemini tokenizer is available
offline; the estimate is reported per chunk so the assumption is visible rather
than hidden.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from langchain_text_splitters import RecursiveCharacterTextSplitter

from .documents import DocumentSpec
from .structure import Section

CHUNK_CHARS = 2600
OVERLAP_CHARS = round(CHUNK_CHARS * 0.15)
MERGE_CAP = 3400
TINY = 220

BULLET = re.compile(r"^(•|–|—|-\s|\*\s|\d+[.)]\s|[a-z]\)\s)")

_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_CHARS,
    chunk_overlap=OVERLAP_CHARS,
    separators=["\n\n", "\n", ". ", " "],
)


@dataclass
class Chunk:
    id: str
    doc_id: str
    doc_title: str
    short_title: str
    publisher: str
    year: str
    chapter: str | None
    section: str | None
    page_start: int
    page_end: int
    citation: str
    breadcrumb: str
    #: Breadcrumb + body. This is what gets embedded.
    content: str
    #: Body only. This is what a citation shows the reader.
    text: str
    chars: int
    est_tokens: int
    licence: str
    licence_url: str
    source_url: str
    content_hash: str

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "doc_id": self.doc_id,
            "doc_title": self.doc_title,
            "short_title": self.short_title,
            "publisher": self.publisher,
            "year": self.year,
            "chapter": self.chapter,
            "section": self.section,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "citation": self.citation,
            "breadcrumb": self.breadcrumb,
            "content": self.content,
            "text": self.text,
            "chars": self.chars,
            "est_tokens": self.est_tokens,
            "licence": self.licence,
            "licence_url": self.licence_url,
            "source_url": self.source_url,
            "content_hash": self.content_hash,
        }


@dataclass
class Block:
    text: str
    page_start: int
    page_end: int


@dataclass
class Piece:
    text: str
    page_start: int
    page_end: int


def citation_for(
    short_title: str,
    chapter: str | None,
    section: str | None,
    page_start: int,
    page_end: int,
) -> str:
    """A citation has to name the pages the passage is printed on, not just the
    first one: a chunk that starts on page 73 and ends on 75 citing "p. 73"
    sends the reader to the wrong page."""
    pages = f"p. {page_start}" if page_start == page_end else f"pp. {page_start}-{page_end}"
    parts = [short_title]
    if chapter:
        parts.append(chapter)
    if section:
        parts.append(f'"{section}"')
    return f"{', '.join(parts)}, {pages}"


def reflow(lines: list[str]) -> str:
    """Rebuild readable prose from layout-preserved lines without losing list structure."""
    out: list[str] = []
    prev = ""
    for raw in lines:
        if raw.strip() == "":
            continue
        # Column gap in a table row becomes an explicit separator.
        line = re.sub(r" {3,}", " | ", raw)
        line = re.sub(r" {2,}", " ", line).strip()
        if not line:
            continue
        if not prev:
            out.append(line)
        elif BULLET.match(line) or prev.endswith("|"):
            out.append("\n" + line)
        elif prev.endswith("-") and re.match(r"[a-z]", line):
            # Hyphenated line break: rejoin the word.
            out[-1] = prev[:-1] + line
        else:
            out[-1] = prev + " " + line
        prev = out[-1]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def blocks_of(section: Section) -> list[Block]:
    blocks: list[Block] = []
    buf: list[tuple[int, str]] = []

    def flush() -> None:
        if not buf:
            return
        text = reflow([text for _, text in buf])
        if text:
            blocks.append(
                Block(text=text, page_start=buf[0][0], page_end=buf[-1][0])
            )
        buf.clear()

    for page, text in section.lines:
        if text.strip() == "":
            flush()
        else:
            buf.append((page, text))
    flush()
    return blocks


def chunk_section(spec: DocumentSpec, section: Section, seq_start: int) -> list[Chunk]:
    blocks = blocks_of(section)
    if not blocks:
        return []

    pieces: list[Piece] = []
    current: list[Block] = []

    def push() -> None:
        if not current:
            return
        pieces.append(
            Piece(
                text="\n\n".join(b.text for b in current),
                page_start=current[0].page_start,
                page_end=current[-1].page_end,
            )
        )
        # Paragraph-granularity overlap: carry the trailing block(s) into the
        # next piece, up to the overlap budget.
        carry: list[Block] = []
        carry_len = 0
        for block in reversed(current):
            if carry_len + len(block.text) > OVERLAP_CHARS:
                break
            carry.insert(0, block)
            carry_len += len(block.text)
        current[:] = carry

    for block in blocks:
        if len(block.text) > CHUNK_CHARS:
            push()
            for sub in _SPLITTER.split_text(block.text):
                pieces.append(
                    Piece(text=sub, page_start=block.page_start, page_end=block.page_end)
                )
            current.clear()
            continue
        current_len = sum(len(b.text) + 2 for b in current)
        if current_len + len(block.text) + 2 > CHUNK_CHARS:
            push()
        current.append(block)
    if current:
        pieces.append(
            Piece(
                text="\n\n".join(b.text for b in current),
                page_start=current[0].page_start,
                page_end=current[-1].page_end,
            )
        )

    chapter = section.chapter
    heading = section.heading
    crumb_parts = [p for p in (spec.short_title, chapter, heading) if p]
    breadcrumb = " > ".join(crumb_parts)

    out: list[Chunk] = []
    kept = [p for p in pieces if p.text.strip() != ""]
    for i, piece in enumerate(kept):
        content = f"{breadcrumb}\n\n{piece.text}"
        page_start = min(piece.page_start, piece.page_end)
        page_end = max(piece.page_start, piece.page_end)
        out.append(
            Chunk(
                id=f"{spec.id}#{seq_start + i:04d}",
                doc_id=spec.id,
                doc_title=spec.title,
                short_title=spec.short_title,
                publisher=spec.publisher,
                year=spec.year,
                chapter=chapter,
                section=heading,
                page_start=page_start,
                page_end=page_end,
                citation=citation_for(spec.short_title, chapter, heading, page_start, page_end),
                breadcrumb=breadcrumb,
                content=content,
                text=piece.text,
                chars=len(piece.text),
                est_tokens=-(-len(piece.text) // 4),
                licence=spec.licence,
                licence_url=spec.licence_url,
                source_url=spec.source_url,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            )
        )
    return out


def _combine(a: Chunk, b: Chunk) -> Chunk:
    text = f"{a.text}\n\n{b.text}"
    content = f"{a.breadcrumb}\n\n{text}"
    page_start = min(a.page_start, b.page_start)
    page_end = max(a.page_end, b.page_end)
    return Chunk(
        **{
            **a.as_dict(),
            "text": text,
            "content": content,
            "chars": len(text),
            "est_tokens": -(-len(text) // 4),
            "page_start": page_start,
            "page_end": page_end,
            "citation": citation_for(a.short_title, a.chapter, a.section, page_start, page_end),
            "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }
    )


def merge_tiny_chunks(chunks: list[Chunk], min_chars: int = TINY) -> list[Chunk]:
    """Fold orphan chunks into their neighbour.

    Real documents produce scraps: a page that is nothing but a tab label
    ("[SKILLS]"), a stray sentence that became a heading, a chart cell that split
    off. A 40-character chunk embeds to noise and can win a retrieval slot on a
    short query, so anything under ``min_chars`` is merged into the previous
    chunk in the same chapter (or the next one, if it is first on the page).
    """
    out: list[Chunk] = []
    for c in chunks:
        prev = out[-1] if out else None
        mergeable = (
            prev is not None
            and prev.doc_id == c.doc_id
            and prev.chapter == c.chapter
            and len(prev.text) + len(c.text) <= MERGE_CAP
        )
        if c.chars < min_chars and mergeable:
            out[-1] = _combine(prev, c)
            continue
        out.append(c)
    # A tiny first chunk has no previous neighbour: fold it forward instead.
    if len(out) > 1 and out[0].chars < min_chars and out[0].chapter == out[1].chapter:
        merged = _combine(out[0], out[1])
        if merged.chars <= MERGE_CAP:
            out[0:2] = [merged]
    return out


def resequence(chunks: list[Chunk], doc_id: str) -> list[Chunk]:
    return [
        Chunk(**{**c.as_dict(), "id": f"{doc_id}#{i:04d}"})
        for i, c in enumerate(chunks, start=1)
    ]
