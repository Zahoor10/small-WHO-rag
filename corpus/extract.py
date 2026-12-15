"""PDF text extraction.

One tool, two modes, chosen per document by reading the output rather than by
preference. Both were compared on the same pages.

  Basic Emergency Care (two-column ASSESSMENT | IMMEDIATE MANAGEMENT tables)
    ``-layout`` keeps each row on one line, so an assessment step stays next to
    the management step it belongs to. ``-raw`` reads the content stream, which
    for this book is authored column by column: page 26 came out as the entire
    ASSESSMENT column followed later by the entire IMMEDIATE MANAGEMENT column,
    separating every step from its action. Cost: ``-layout`` also drags the
    sidebar tabs (INTRO / ABCDE / TRAUMA / ...) into the middle of sentences,
    which clean.py removes by page frequency.

  IMCI sick young infant (SIGNS | CLASSIFY | TREATMENT chart)
    The opposite. ``-raw`` reads row-wise, so "Any jaundice in an infant aged
    less than 24 hours" is immediately followed by "SEVERE JAUNDICE" and its
    treatment. ``-layout`` merges the three columns of each visual line, so
    page 6 came out as "• Any jaundice in an infant aged less | SEVERE JAUNDICE |
    ➜ Treat to prevent low blood sugar", with signs and treatments interleaved.

  IITT posters (one-page algorithm flowcharts)
    ``-layout``, which keeps each criteria column as its own readable block.

Ingestion runs offline, once. The deployed app never touches a PDF, so poppler
never enters the function bundle.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

from .documents import DocumentSpec


def assert_pdf_present(path: Path, expected_sha256: str) -> None:
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected_sha256 and actual != expected_sha256:
        raise SystemExit(
            f"sha256 mismatch for {path}: expected {expected_sha256}, got {actual}. "
            "The upstream file changed; re-read it before indexing."
        )


def extract_pages(spec: DocumentSpec, root: Path) -> list[str]:
    """Returns one string per PDF page."""
    mode = "-raw" if spec.extractor == "poppler-raw" else "-layout"
    try:
        out = subprocess.run(
            ["pdftotext", mode, "-enc", "UTF-8", str(root / spec.pdf_path), "-"],
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8", errors="replace")
    except FileNotFoundError:
        sys.exit(
            "pdftotext is not installed. macOS: brew install poppler. "
            "Debian/Ubuntu: apt install poppler-utils."
        )
    except subprocess.CalledProcessError as err:
        sys.exit(f"pdftotext failed for {spec.pdf_path}: {err.stderr.decode()[:400]}")

    pages = out.split("\f")
    # pdftotext appends a form feed after the last page.
    if len(pages) > 1 and pages[-1].strip() == "":
        pages.pop()
    return pages
