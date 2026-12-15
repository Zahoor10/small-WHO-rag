"""Request and response models for the /api/ask contract.

The contract is the point of this project, so it is written down as types rather
than described in a README:

* every answer carries the passages it came from, with document, section and the
  page the passage is printed on;
* a refusal is a normal, typed outcome, not an error and not an empty string;
* the red-flag line is always present, because the UI must never have to decide
  whether to show it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500, examples=["When should a sick young infant be referred urgently?"])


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


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    refused: bool
    refusal_reason: str | None = None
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
