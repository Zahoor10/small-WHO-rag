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
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

import uploads
from answer import RED_FLAGS, build_answerer, compose
from schemas import AskRequest, AskResponse, HealthResponse, SourceDocument, UploadResponse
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


@app.post("/api/upload", response_model=UploadResponse)
async def upload(file: UploadFile = File(...)) -> UploadResponse:
    """Parse, chunk and embed a visitor's PDF against a fresh session.

    The upload is additive: it lands in its own tables, keyed by the session, and
    never touches the WHO corpus. See api/uploads.py for the caps.
    """
    data = await file.read()
    try:
        return UploadResponse(**uploads.create_session(file.filename or "document.pdf", data))
    except uploads.UploadError as err:
        raise HTTPException(status_code=400, detail=str(err)) from None
    except Exception as err:  # noqa: BLE001 - a visitor gets a sentence, not a stack trace
        raise HTTPException(
            status_code=503,
            detail=f"the upload failed on the server ({type(err).__name__}). Try again, "
            "and if it keeps failing, a shorter document will usually get through.",
        ) from None


@app.post("/api/ask", response_model=AskResponse)
def ask(request: AskRequest) -> AskResponse:
    started = time.perf_counter()
    s = store()
    # The session is checked before any embedding call: a spent session or an
    # expired one should say so immediately, not after paying for a query.
    extra = []
    if request.session_id:
        try:
            extra = uploads.search_session(request.session_id, request.question, k=4)
        except uploads.QuotaError as err:
            raise HTTPException(status_code=429, detail=str(err)) from None
        except uploads.UploadError as err:
            raise HTTPException(status_code=400, detail=str(err)) from None
    try:
        retrieved = s.search(request.question)
    except Exception as err:  # noqa: BLE001 - the embedding quota is a real limit
        if "RESOURCE_EXHAUSTED" in str(err) or "429" in str(err):
            raise HTTPException(
                status_code=503,
                detail="the embedding service is rate limited right now, so nothing could be "
                "searched. Try again in a minute.",
            ) from None
        raise
    if extra:
        # One ranked list over both sources, so an upload can win the top slot when
        # it is the better match. Origin travels with every citation.
        retrieved = sorted(
            retrieved + extra, key=lambda r: (r.similarity or 0.0), reverse=True
        )[:6]
    latency_ms = int((time.perf_counter() - started) * 1000)
    return compose(request.question, retrieved, answerer(), s.mode, latency_ms)


@app.get("/api/red-flags")
def red_flags() -> dict[str, str]:
    """One place for the line the UI must always show."""
    return {"red_flags": RED_FLAGS}
