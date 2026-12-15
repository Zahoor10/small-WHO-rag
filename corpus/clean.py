"""Page furniture removal.

``pdftotext -layout`` gives us the tables intact but also drags in the printed
page furniture: the sidebar navigation tabs (INTRO / ABCDE / TRAUMA / ...), the
running chapter header, "PARTICIPANT WORKBOOK", printed page numbers, and the
repeated table header rows (ASSESSMENT / IMMEDIATE MANAGEMENT).

Those lines repeat on page after page, which is what identifies them. Anything
that appears on three or more pages, is short, and is not body prose is
furniture. Doing this by frequency instead of by a hand-written blacklist means
it keeps working if the corpus grows.

The running chapter header is furniture too, but it is useful furniture: it
tells every page which chapter it belongs to, so it is recorded as ``chapter``
before being dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .documents import DocumentSpec

FURNITURE_MIN_PAGES = 3
FURNITURE_MAX_LEN = 120


@dataclass
class CleanPage:
    page_no: int
    lines: list[str] = field(default_factory=list)
    chapter: str | None = None


def trim_line(line: str) -> str:
    """Keeps internal column gaps: ``pdftotext -layout`` aligns table columns
    with runs of spaces, and collapsing them fuses two columns into one garbled
    sentence. Only the outside is trimmed."""
    return line.replace("\u00a0", " ").replace("\t", "    ").strip()


def normalise(line: str) -> str:
    return re.sub(r"\s+", " ", line.replace("\u00a0", " ")).strip()


def furniture_key(line: str) -> str:
    """Digits vary per page (page numbers, section numbers); letters do not."""
    return re.sub(r"\d+", "#", normalise(line))


def remove_furniture(pages: list[str], spec: DocumentSpec) -> list[CleanPage]:
    skip = spec.skip_pages
    patterns = [re.compile(p) for p in spec.chapter_patterns]

    def in_range(page_no: int) -> bool:
        return skip is None or page_no < skip[0] or page_no > skip[1]

    key_pages: dict[str, set[int]] = {}
    for i, text in enumerate(pages):
        if not in_range(i + 1):
            continue
        for raw in text.split("\n"):
            line = trim_line(raw)
            if not line:
                continue
            key = furniture_key(line)
            if len(key) > FURNITURE_MAX_LEN:
                continue
            key_pages.setdefault(key, set()).add(i)

    def is_furniture(line: str) -> bool:
        key = furniture_key(line)
        seen = key_pages.get(key)
        if not seen or len(seen) < FURNITURE_MIN_PAGES:
            return False
        # A line made only of digits or punctuation is a page number or rule.
        if not re.search(r"[a-zA-Z]", key):
            return True
        return len(key) <= FURNITURE_MAX_LEN

    def match_chapter(line: str) -> str | None:
        for pattern in patterns:
            m = pattern.search(line)
            if m:
                return re.sub(r"\s+", " ", m.group(0)).strip()
        return None

    # Canonical chapter titles: the longest variant of each running header,
    # because a wrapped header ("Module 1: The ABCDE and" / "SAMPLE history
    # approach") produces two variants for the same chapter.
    canonical: dict[str, str] = {}
    for i, text in enumerate(pages):
        if not in_range(i + 1):
            continue
        for raw in text.split("\n"):
            line = trim_line(raw)
            if not line:
                continue
            label = match_chapter(line)
            if not label:
                continue
            normalised = normalise(line)
            current = canonical.get(label)
            if current is None or len(normalised) > len(current):
                canonical[label] = normalised

    out: list[CleanPage] = []
    for i, text in enumerate(pages):
        page_no = i + 1
        if not in_range(page_no):
            continue
        kept: list[str] = []
        chapter: str | None = None
        for raw in text.split("\n"):
            line = trim_line(raw)
            if not line:
                kept.append("")
                continue
            label = match_chapter(line)
            if label and label in canonical:
                chapter = canonical[label]
            if is_furniture(line):
                continue
            kept.append(line)
        # Collapse runs of blank lines left behind by removed furniture.
        compact: list[str] = []
        for line in kept:
            if line == "" and compact and compact[-1] == "":
                continue
            compact.append(line)
        out.append(CleanPage(page_no=page_no, lines=compact, chapter=chapter))
    return out
