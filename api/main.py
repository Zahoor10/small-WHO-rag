"""FastAPI service behind /api/ask.

    cd api && uvicorn main:app --reload          # stub mode, no keys needed
    curl -s localhost:8000/api/ask -H 'content-type: application/json' \
         -d '{"question":"When should a sick young infant be referred urgently?"}'

Runs on Vercel as a Python ASGI service (vercel.json, services.api). With
DATABASE_URL and GOOGLE_API_KEY set it uses Postgres + Gemini; without them it
falls back to the stub store and the extractive answerer, so the UI and the
contract work with nothing configured.
"""

from __future__ import annotations

import time
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from answer import RED_FLAGS, build_answerer, compose
from schemas import AskRequest, AskResponse, HealthResponse, SourceDocument
from store import make_store

app = FastAPI(title="Triage RAG API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_store = None
_answerer = None


def store():
    global _store
    if _store is None:
        _store = make_store()
    return _store


def answerer():
    global _answerer
    if _answerer is None:
        _answerer = build_answerer(store().mode)
    return _answerer


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    s = store()
    try:
        chunks = s.count()
        status = "ok" if chunks else "degraded"
        detail = f"{chunks} chunks indexed, mode {s.mode}"
    except Exception as err:  # noqa: BLE001 - surfaced, not swallowed
        chunks, status, detail = 0, "degraded", f"{type(err).__name__}: {err}"
    return HealthResponse(status=status, mode=s.mode, chunks=chunks, detail=detail)


@app.get("/api/sources", response_model=list[SourceDocument])
def sources() -> list[SourceDocument]:
    """The licence surface. Every document, its terms and where it came from."""
    return [SourceDocument(**row) for row in store().sources()]


@app.post("/api/ask", response_model=AskResponse)
def ask(request: AskRequest) -> AskResponse:
    started = time.perf_counter()
    s = store()
    retrieved = s.search(request.question)
    latency_ms = int((time.perf_counter() - started) * 1000)
    return compose(request.question, retrieved, answerer(), s.mode, latency_ms)


@app.get("/api/red-flags")
def red_flags() -> dict[str, str]:
    """One place for the line the UI must always show."""
    return {"red_flags": RED_FLAGS}
