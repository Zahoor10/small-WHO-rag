"""Request and response models for the /api/ask contract.

The contract is the point of this project, so it is written down as types rather
than described in a README:

* every answer carries the passages it came from, with document, section and the
  page the passage is printed on;
* a refusal is a normal, typed outcome, not an error and not an empty string;
* ``outcome`` says what the visitor actually got, which is not the same as
  ``refused``: a summary whose sentences lost their markers is still an answer
  (``approximate``), and a model that never replied still leaves the passages
  (``degraded``);
* the red-flag line is always present, because the UI must never have to decide
  whether to show it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Outcome = Literal["answered", "approximate", "degraded", "refused"]


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=["When should a sick young infant be referred urgently?"])
    #: Set when the visitor uploaded a document; its chunks are searched alongside
    #: the WHO corpus for this session only.
    session_id: str | None = None


class Citation(BaseModel):
    doc_id: str
    doc_title: str
    short_title: str
    chapter: str | None = None
    section: str | None = None
    page_start: int
    page_end: int
    #: Human-readable, e.g. 'Basic Emergency Care, Module 1: ..., "OBJECTIVES", pp. 19-20'
    citation: str
    #: The passage itself, trimmed for display.
    quote: str
    score: float
    licence: str
    licence_url: str
    source_url: str
    #: "corpus" for a WHO document, "upload" for the visitor's own file.
    origin: Literal["corpus", "upload"] = "corpus"


class UploadResponse(BaseModel):
    session_id: str
    filename: str
    pages: int
    chunks: int
    #: True when the chunk cap stopped indexing before the end of the document.
    truncated: bool = False
    #: True when the page cap stopped it, so the visitor is told which pages are in.
    pages_truncated: bool = False
    total_pages: int = 0
    expires_at: str
    max_asks: int


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    refused: bool
    refusal_reason: str | None = None
    #: What the visitor got: a grounded answer, an answer whose summary lost its
    #: passage markers, passages with no summary, or a refusal.
    outcome: Outcome = "answered"
    #: Short, human-readable caveats the UI shows beside the answer, e.g. that the
    #: summary carried no markers. Empty on a clean grounded answer.
    notes: list[str] = Field(default_factory=list)
    #: True when the retrieved passages describe an emergency presentation, so
    #: the UI can make the red-flag line unmissable rather than merely present.
    escalate: bool
    red_flags: str
    retrieved: int
    mode: Literal["stub", "live"]
    latency_ms: int


class SourceDocument(BaseModel):
    doc_id: str
    title: str
    short_title: str
    publisher: str
    year: str
    licence: str
    licence_url: str
    source_url: str
    chunks: int


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    mode: Literal["stub", "live"]
    chunks: int
    detail: str
