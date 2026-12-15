"""Corpus registry.

Every document here was downloaded by hand, checked byte-for-byte, and read
before being trusted. ``sha256`` is asserted at build time: if the upstream file
changes, the build fails instead of silently indexing different text.

Licensing: all five documents are CC BY-NC-SA 3.0 IGO, stated on the document
itself. That permits copying, redistribution and adaptation for non-commercial
use with attribution and share-alike. The demo is free and carries the notice in
docs/licence-notice.md and in the page footer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Extractor = Literal["poppler-layout", "poppler-raw"]
HeadingMode = Literal["allcaps+chart", "chart-only"]

CC_BY_NC_SA = "CC BY-NC-SA 3.0 IGO"
CC_URL = "https://creativecommons.org/licenses/by-nc-sa/3.0/igo/"

WHO_ICRC_MSF = (
    "World Health Organization, Medecins Sans Frontieres and "
    "International Committee of the Red Cross"
)


@dataclass(frozen=True)
class DocumentSpec:
    id: str
    title: str
    short_title: str
    publisher: str
    year: str
    source_url: str
    pdf_path: str
    sha256: str
    #: Which pdftotext mode preserves this document's table structure; see extract.py.
    extractor: Extractor
    #: Which heading rules apply; see structure.py.
    heading_mode: HeadingMode
    #: Running-header patterns that name the chapter, e.g. "Module 2: Approach to trauma".
    chapter_patterns: tuple[str, ...] = field(default_factory=tuple)
    #: Front matter (cover, copyright, contents) is not clinical guidance, and a
    #: table of contents is a retrieval trap: it matches every query and cites
    #: nothing useful. Pages are 1-based and inclusive.
    skip_pages: tuple[int, int] | None = None
    #: One-page artefacts: the whole page is one chunk, no heading walk.
    single_chunk: bool = False
    licence: str = CC_BY_NC_SA
    licence_url: str = CC_URL


DOCUMENTS: list[DocumentSpec] = [
    DocumentSpec(
        id="bec-2018",
        title="Basic Emergency Care: approach to the acutely ill and injured",
        short_title="Basic Emergency Care",
        publisher="World Health Organization and International Committee of the Red Cross",
        year="2018",
        source_url=(
            "https://iris.who.int/server/api/core/bitstreams/"
            "63432b9f-8808-44c5-9692-cea717c0cbda/content"
        ),
        pdf_path="data/bec-2018.pdf",
        sha256="51e5000a8f268d67f28a8206e7b8a35ba7877bec0b45e28084970b074e00043e",
        extractor="poppler-layout",
        heading_mode="allcaps+chart",
        chapter_patterns=(r"^Module \d+:", r"^INTRODUCTION$"),
        skip_pages=(1, 8),
    ),
    DocumentSpec(
        id="imci-sick-infant-2019",
        title=(
            "Integrated Management of Childhood Illness: management of the sick "
            "young infant aged up to 2 months (chart booklet)"
        ),
        short_title="IMCI sick young infant",
        publisher="World Health Organization",
        year="2019",
        source_url=(
            "https://iris.who.int/server/api/core/bitstreams/"
            "e5a2ace4-c5ae-462d-b28c-1ac1d1a351ca/content"
        ),
        pdf_path="data/imci-sick-infant-2019.pdf",
        sha256="9006d2df0a1833e487f1a8e53e2a0c16a41339e0e73a99397f66dcc81e0d57f5",
        extractor="poppler-raw",
        heading_mode="chart-only",
        skip_pages=(1, 4),
    ),
    DocumentSpec(
        id="iitt-adult",
        title="Interagency Integrated Triage Tool: age 12 and over",
        short_title="IITT adult triage",
        publisher=WHO_ICRC_MSF,
        year="n.d.",
        source_url=(
            "https://cdn.who.int/media/docs/default-source/integrated-health-services-"
            "(ihs)/csy/iitt/iitt_adult.pdf?sfvrsn=b2a91431_1"
        ),
        pdf_path="data/iitt_adult.pdf",
        sha256="9597ab1f4f28687d9d2e1e28bfac6a84191889c6800198571b6af6a160e5711d",
        extractor="poppler-layout",
        heading_mode="allcaps+chart",
        single_chunk=True,
    ),
    DocumentSpec(
        id="iitt-pediatric",
        title="Interagency Integrated Triage Tool: age under 12",
        short_title="IITT paediatric triage",
        publisher=WHO_ICRC_MSF,
        year="n.d.",
        source_url=(
            "https://cdn.who.int/media/docs/default-source/integrated-health-services-"
            "(ihs)/csy/iitt/iitt_pediatric.pdf?sfvrsn=15161bfb_1"
        ),
        pdf_path="data/iitt_pediatric.pdf",
        sha256="c1fd4004447c6511a999a96177d887ba3ddfbe7a00e4ff38ba5794dabff515c4",
        extractor="poppler-layout",
        heading_mode="allcaps+chart",
        single_chunk=True,
    ),
    DocumentSpec(
        id="iitt-reference-card",
        title="Interagency Integrated Triage: reference card (high-risk criteria)",
        short_title="IITT reference card",
        publisher=WHO_ICRC_MSF,
        year="n.d.",
        source_url=(
            "https://cdn.who.int/media/docs/default-source/integrated-health-services-"
            "(ihs)/csy/iitt/iitt_reference-card09165e1c-0df5-472d-ab53-45506191a7bd.pdf"
            "?sfvrsn=eba17410_1"
        ),
        pdf_path="data/iitt_reference_card.pdf",
        sha256="d69bbe391901cbbe14966df93af1f9024d5b9881705589f47dcb4df02a3ca7d1",
        extractor="poppler-layout",
        heading_mode="allcaps+chart",
        single_chunk=True,
    ),
]
