"""Section detection.

Neither document uses numbered headings, which is what I expected before
reading them. Basic Emergency Care uses ALL-CAPS section headings (OBJECTIVES,
OVERVIEW, THE ABCDE ASSESSMENT AND MANAGEMENT) under a running chapter header,
plus a few sentence-case sub-headings ("Triage"). The IMCI chart booklet uses
chart steps ("THEN, CHECK FOR JAUNDICE.") over a SIGNS / CLASSIFY / TREATMENT
table.

The IMCI case is why ``mode`` exists. Its CLASSIFY column is printed in capitals
("VERY SEVERE", "POSSIBLE SERIOUS BACTERIAL INFECTION"), and an all-caps heading
rule shreds that chart into ninety fragments, each a classification cell torn
away from the signs that produce it. So for that document only the chart step
lines count as headings.

Getting this wrong is what makes a clinical RAG system answer with half a
decision rule, so the rules are conservative: a missed heading costs a coarser
breadcrumb, a false heading splits a rule in two.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .clean import CleanPage
from .documents import HeadingMode

SINGLE_WORD_HEADINGS = {
    "OBJECTIVES",
    "OVERVIEW",
    "GLOSSARY",
    "SUMMARY",
    "REFERENCES",
    "INTRODUCTION",
    "TRIAGE",
    "ABBREVIATIONS",
    "SKILLS",
    "DEFINITIONS",
}

STOPWORDS = {
    "a", "an", "and", "as", "at", "by", "for", "from", "in", "of", "on", "or",
    "the", "to", "with",
}

CHART_LEAD_IN = re.compile(
    r"^(THEN|NOW|IF|ASK|LOOK|FEEL|CHECK|TREAT|ASSESS|GIVE|REFER|ADVISE|CLASSIFY)\b"
)


@dataclass
class Section:
    chapter: str | None = None
    heading: str | None = None
    #: Body lines with the page they came from.
    lines: list[tuple[int, str]] = field(default_factory=list)


def is_heading(line: str, prev_blank: bool, mode: HeadingMode) -> bool:
    t = line.strip()
    if len(t) < 4 or len(t) > 90:
        return False
    if any(ch in t for ch in "|•–—"):
        return False
    if t.endswith(",") or t.endswith(";"):
        return False
    # A run of spaces means a table row, not a heading (pdftotext -layout aligns
    # columns that way). Table rows like "SEVERE PNEUMONIA OR   VERY SEVERE
    # DISEASE" are all caps and would otherwise split the section in two.
    if re.search(r" {3,}", line):
        return False

    alpha = re.sub(r"[^A-Za-z]", "", t)
    if len(alpha) < 4:
        return False
    upper_ratio = len(re.findall(r"[A-Z]", alpha)) / len(alpha)

    # Chart-booklet step: "THEN, CHECK FOR JAUNDICE.", "THEN, ASK: Does the young
    # infant have diarrhoea?" These carry the step order, so they matter most.
    if CHART_LEAD_IN.search(t) and t[-1] in ".:?" and upper_ratio >= 0.45:
        return True
    if mode == "chart-only":
        return False

    # "A: AIRWAY", "B: BREATHING" are list items in the ABCDE list, not sections.
    if re.match(r"^[A-Za-z]:\s", t):
        return False

    # All-caps section heading. Single words need to be a known structural
    # heading, because clinical text is full of capitals that are not headings
    # (ABCDE, SAMPLE, AVPU, CPR).
    if upper_ratio >= 0.9:
        words = t.split()
        if len(words) == 1 and t.rstrip(".:") not in SINGLE_WORD_HEADINGS:
            return False
        if t.isdigit():
            return False
        return True

    # Sentence-case sub-heading: a short standalone line that opens a paragraph.
    # The "starts after a blank line, no terminal punctuation, every word either
    # capitalised or a stopword" test is what keeps wrapped prose out: a wrapped
    # line such as "Planning for handover/transfer requires communicating" has
    # lowercase non-stopwords in it.
    if prev_blank and len(t) <= 70 and t[-1] not in ".:;?!":
        words = t.split()
        if not 1 <= len(words) <= 8:
            return False
        capitalised = sum(1 for w in words if w[:1].isupper())
        allowed = sum(
            1 for w in words if w[:1].isupper() or w.lower() in STOPWORDS
        )
        if capitalised == 0 or allowed != len(words):
            return False
        if len(words) == 1 and t.upper() not in SINGLE_WORD_HEADINGS:
            return False
        return True

    return False


def build_sections(pages: list[CleanPage], mode: HeadingMode) -> list[Section]:
    sections: list[Section] = []
    current = Section()
    carry_chapter: str | None = None

    def flush() -> None:
        if any(text.strip() for _, text in current.lines) or current.heading:
            sections.append(current)

    for page in pages:
        if page.chapter:
            carry_chapter = page.chapter
        lines = page.lines
        for i, line in enumerate(lines):
            if line == "":
                if current.lines and current.lines[-1][1] != "":
                    current.lines.append((page.page_no, ""))
                continue
            prev_blank = True if i == 0 else lines[i - 1].strip() == ""
            if is_heading(line, prev_blank, mode):
                flush()
                current = Section(
                    chapter=carry_chapter,
                    heading=re.sub(r"\s+", " ", line).strip(),
                )
                continue
            current.lines.append((page.page_no, line))
        # A chapter change always ends the section, even without a heading.
        if page.chapter and current.chapter and page.chapter != current.chapter:
            flush()
            current = Section(chapter=page.chapter)
        elif not current.chapter:
            current.chapter = carry_chapter
    flush()
    return [
        s
        for s in sections
        if any(text.strip() for _, text in s.lines) or s.heading
    ]
