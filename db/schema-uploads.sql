-- Uploaded documents. Separate tables, keyed by session, deleted on expiry:
-- an upload can never touch the shared WHO corpus in `chunks`.
-- Applied automatically by api/uploads.py on first use; kept here as the record.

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
