"""Uploaded documents: parse, chunk, embed and store them against a session.

Design constraints, from the brief:

* the WHO corpus is the default and an upload is **additive**. Nothing here can
  write to `chunks`; uploads live in their own tables keyed by session, and a
  session's rows are deleted when it expires. A visitor cannot pollute the shared
  corpus even by accident.
* every cap is a number in this file, not a policy in a document: bytes, pages,
  chunks, questions per session, and the session's lifetime.
* the PDF is parsed inside the function with `pypdf` (pure Python, no system
  binaries), because the alternative - a queue and a worker - is more machinery
  than a demo needs. A scanned PDF with no text layer is refused rather than
  silently answered from nothing.
* citations from an upload are labelled as such: `Citation.origin` is "upload"
  and the citation string names the file and the page, so an answer can never be
  mistaken for WHO guidance.
"""

from __future__ import annotations

import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

#: Vercel rejects a function request body over 4.5 MB with a bare 413
#: (FUNCTION_PAYLOAD_TOO_LARGE) before this code runs, so a 10 MB cap was fiction:
#: measured, a 4.0 MB upload passes and 4.4 MB is refused by the platform. The cap
#: sits under the platform's so the refusal is ours and readable.
#: 4.3 MB decimal. Measured against the deployment: a 4,197,466-byte upload passes
#: and a 4,615,462-byte one is refused by the platform with FUNCTION_PAYLOAD_TOO_LARGE,
#: so the platform's ceiling is 4.5 MB decimal including multipart overhead.
MAX_BYTES = 4_300_000
#: 15 pages and 40 chunks, not 40 and 80. The binding constraint is the free
#: embedding tier, not the platform: every chunk costs one embedding call, and the
#: free tier meters embed_content per minute and caps it per day (1,000 requests,
#: measured: a burst of 80 is refused outright and the day's budget is spent by a
#: morning of testing). A 15-page upload is 15-20 embedding calls, which survives a
#: demo; a 40-page one does not. Say this out loud if asked why the caps are low:
#: the cap is set by the bottleneck, not by what the platform would allow.
MAX_PAGES = 15
MAX_CHUNKS = 40
MAX_ASKS = 25
SESSION_HOURS = 2
CHUNK_CHARS = 1800
CHUNK_OVERLAP = 180
EMBED_BATCH = 8
EMBED_PAUSE_S = 0.7  # the free embedding tier meters per content per minute

SCHEMA_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS upload_sessions (
    id uuid PRIMARY KEY,
    filename text NOT NULL,
    pages int NOT NULL,
    chunk_count int NOT NULL,
    asks int NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS upload_chunks (
    id bigserial PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES upload_sessions(id) ON DELETE CASCADE,
    ord int NOT NULL,
    page_start int NOT NULL,
    page_end int NOT NULL,
    body text NOT NULL,
    embedding vector(768) NOT NULL
);

CREATE INDEX IF NOT EXISTS upload_chunks_session ON upload_chunks (session_id);
CREATE INDEX IF NOT EXISTS upload_chunks_vec ON upload_chunks
    USING hnsw (embedding vector_cosine_ops);
"""


class UploadError(Exception):
    """A refusal the visitor can read, not a stack trace."""


class QuotaError(UploadError):
    """The session has used its question allowance. Its own class so the endpoint
    can answer 429 for a rate cap and 400 for a bad request."""


def _connect():
    import psycopg

    url = os.environ.get("DATABASE_URL")
    if not url:
        raise UploadError("uploads need the database, which is not configured in this deployment")
    return psycopg.connect(url)


_ensured = False


def ensure_schema() -> None:
    """Create the upload tables once per process. Idempotent, so it is safe to
    call on every cold start and cheap enough to leave in the upload path."""
    global _ensured
    if _ensured:
        return
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
    _ensured = True


def extract_pages(data: bytes) -> list[str]:
    """Page texts, or an UploadError that says what is wrong with the file."""
    if not data:
        raise UploadError("the file was empty")
    if len(data) > MAX_BYTES:
        raise UploadError(
            f"the file is larger than {MAX_BYTES / 1_000_000:.1f} MB, which is the limit for "
            "this demo; the platform refuses bigger request bodies before the app sees them"
        )
    if not data[:5].startswith(b"%PDF"):
        raise UploadError("that is not a PDF; this demo reads PDFs only")

    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - any parse failure is the same answer to the visitor
        raise UploadError("that PDF could not be read; it may be damaged") from None
    if reader.is_encrypted:
        raise UploadError("that PDF is password protected; upload an unprotected copy")

    total_pages = len(reader.pages)
    pages: list[str] = []
    for page in reader.pages[:MAX_PAGES]:
        try:
            pages.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - one bad page should not lose the document
            pages.append("")
    extract_pages.last_total = total_pages  # type: ignore[attr-defined]
    if sum(len(p.strip()) for p in pages) < 200:
        raise UploadError(
            "no text could be extracted from that PDF. If it is a scan, it would need OCR, "
            "which this demo does not do."
        )
    return pages


def _split_long(paragraph: str, limit: int = CHUNK_CHARS) -> list[str]:
    """Break a paragraph that is over budget on sentence ends, then on spaces."""
    if len(paragraph) <= limit:
        return [paragraph]
    out: list[str] = []
    rest = paragraph
    while len(rest) > limit:
        window = rest[:limit]
        cut = max(window.rfind(". "), window.rfind("; "), window.rfind("\n"))
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        out.append(rest[: cut + 1].strip())
        rest = rest[cut + 1 :].lstrip()
    if rest:
        out.append(rest)
    return [p for p in out if p]


def _paragraphs(text: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n\s*\n", text)]
    out: list[str] = []
    for part in parts:
        if part:
            out.extend(_split_long(part))
    return out


def chunk_pages(pages: list[str]) -> list[dict]:
    """Paragraph packing with overlap, so a list stays with its lead-in."""
    out: list[dict] = []
    buf: list[str] = []
    size = 0
    start_page = 1
    for number, text in enumerate(pages, start=1):
        for paragraph in _paragraphs(text):
            if not buf:
                start_page = number
            if size + len(paragraph) > CHUNK_CHARS and buf:
                out.append({"text": "\n\n".join(buf), "page_start": start_page, "page_end": number})
                tail: list[str] = []
                tail_size = 0
                for previous in reversed(buf):
                    if tail_size + len(previous) > CHUNK_OVERLAP:
                        break
                    tail.insert(0, previous)
                    tail_size += len(previous)
                buf = tail
                size = tail_size
                start_page = number
            buf.append(paragraph)
            size += len(paragraph) + 2
    if buf:
        out.append({"text": "\n\n".join(buf), "page_start": start_page, "page_end": len(pages)})

    truncated = len(out) > MAX_CHUNKS
    out = out[:MAX_CHUNKS]
    for index, chunk in enumerate(out):
        chunk["ord"] = index
        chunk["truncated"] = truncated
    return out


def _embed_documents(texts: list[str]) -> list[list[float]]:
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    embedder = GoogleGenerativeAIEmbeddings(
        model="models/gemini-embedding-001",
        task_type="retrieval_document",
        output_dimensionality=768,
    )
    vectors: list[list[float]] = []
    for start in range(0, len(texts), EMBED_BATCH):
        batch = texts[start : start + EMBED_BATCH]
        for attempt in range(4):
            try:
                vectors.extend(embedder.embed_documents(batch))
                break
            except Exception as err:  # noqa: BLE001 - throttled or transient
                throttled = "RESOURCE_EXHAUSTED" in str(err) or "429" in str(err)
                if attempt == 3:
                    raise UploadError(
                        "the embedding service is rate limited right now, so this document "
                        "was not indexed. Try again in a minute, or upload a shorter document."
                    ) from None
                time.sleep(4.0 if throttled else 2.0)
        if start + EMBED_BATCH < len(texts):
            time.sleep(EMBED_PAUSE_S)
    return vectors


def _embed_query(question: str) -> list[float]:
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    embedder = GoogleGenerativeAIEmbeddings(
        model="models/gemini-embedding-001",
        task_type="retrieval_query",
        output_dimensionality=768,
    )
    return embedder.embed_query(question)


def create_session(filename: str, data: bytes) -> dict:
    ensure_schema()
    pages = extract_pages(data)
    chunks = chunk_pages(pages)
    if not chunks:
        raise UploadError("that PDF had no text to index")

    vectors = _embed_documents([c["text"] for c in chunks])
    session_id = str(uuid.uuid4())
    expires = datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)

    with _connect() as conn, conn.cursor() as cur:
        # housekeeping: an expired session is deleted, never kept around
        cur.execute("DELETE FROM upload_sessions WHERE expires_at < now()")
        cur.execute(
            "INSERT INTO upload_sessions (id, filename, pages, chunk_count, expires_at)"
            " VALUES (%s, %s, %s, %s, %s)",
            (session_id, filename[:120], len(pages), len(chunks), expires),
        )
        for chunk, vector in zip(chunks, vectors):
            cur.execute(
                "INSERT INTO upload_chunks (session_id, ord, page_start, page_end, body, embedding)"
                " VALUES (%s, %s, %s, %s, %s, %s::vector)",
                (
                    session_id,
                    chunk["ord"],
                    chunk["page_start"],
                    chunk["page_end"],
                    chunk["text"],
                    json.dumps(vector),
                ),
            )
    total_pages = getattr(extract_pages, "last_total", len(pages))
    return {
        "session_id": session_id,
        "filename": filename[:120],
        "pages": len(pages),
        "chunks": len(chunks),
        "truncated": bool(chunks and chunks[0].get("truncated")),
        "pages_truncated": total_pages > len(pages),
        "total_pages": total_pages,
        "expires_at": expires.isoformat(),
        "max_asks": MAX_ASKS,
    }


def session_state(session_id: str) -> dict | None:
    ensure_schema()
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, filename, pages, chunk_count, asks, expires_at FROM upload_sessions"
            " WHERE id = %s AND expires_at > now()",
            (session_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "session_id": str(row[0]),
        "filename": row[1],
        "pages": row[2],
        "chunks": row[3],
        "asks": row[4],
        "expires_at": row[5].isoformat(),
    }


def search_session(session_id: str, question: str, k: int = 4):
    """Retrieved chunks from the session's document, with similarity."""
    from store import Retrieved

    state = session_state(session_id)
    if not state:
        raise UploadError(
            "this document session has expired, so answers now come from the WHO corpus "
            "only. Upload the PDF again to include it."
        )
    if state["asks"] >= MAX_ASKS:
        raise QuotaError(
            f"this session has used its {MAX_ASKS} questions; upload the document again to continue"
        )
    vector = _embed_query(question)
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.id, u.page_start, u.page_end, u.body,
                   1 - (u.embedding <=> %s::vector) AS similarity
            FROM upload_chunks u
            JOIN upload_sessions s ON s.id = u.session_id
            WHERE u.session_id = %s AND s.expires_at > now()
            ORDER BY u.embedding <=> %s::vector
            LIMIT %s
            """,
            (json.dumps(vector), session_id, json.dumps(vector), k),
        )
        rows = cur.fetchall()
        cur.execute("UPDATE upload_sessions SET asks = asks + 1 WHERE id = %s", (session_id,))
    out = []
    for row in rows:
        out.append(
            Retrieved(
                id=f"upload:{session_id}:{row[0]}",
                doc_id=f"upload:{session_id}",
                doc_title=state["filename"],
                short_title=state["filename"][:40],
                chapter=None,
                section=None,
                page_start=row[1],
                page_end=row[2],
                citation=f"Uploaded document, {state['filename']}, "
                + (f"p. {row[1]}" if row[1] == row[2] else f"pp. {row[1]}-{row[2]}"),
                text=row[3],
                score=round(float(row[4]), 6),
                licence="Uploaded by the visitor; not a WHO document",
                licence_url="",
                source_url="",
                similarity=float(row[4]),
                origin="upload",
            )
        )
    return out
