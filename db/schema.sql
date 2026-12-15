-- Schema for the triage RAG demo.
--
-- One Postgres holds the chunks, their embeddings, the full-text index and the
-- answer cache. That is the argument for pgvector here: hybrid retrieval is a
-- SQL join against the same rows, not a second service with its own key, quota
-- and consistency problem.
--
-- Run with:  psql "$DATABASE_URL" -f db/schema.sql
-- Safe to re-run: every statement is idempotent.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS chunks (
  id            TEXT PRIMARY KEY,
  doc_id        TEXT NOT NULL,
  doc_title     TEXT NOT NULL,
  short_title   TEXT NOT NULL,
  publisher     TEXT NOT NULL DEFAULT '',
  year          TEXT NOT NULL DEFAULT '',
  chapter       TEXT,
  section       TEXT,
  page_start    INTEGER NOT NULL,
  page_end      INTEGER NOT NULL,
  citation      TEXT NOT NULL,
  breadcrumb    TEXT NOT NULL,
  -- content = breadcrumb + body. This is what gets embedded.
  content       TEXT NOT NULL,
  -- body = the passage only. This is what a citation shows a reader.
  body          TEXT NOT NULL,
  content_hash  TEXT NOT NULL,
  licence       TEXT NOT NULL,
  licence_url   TEXT NOT NULL,
  source_url    TEXT NOT NULL,
  embedding     vector(768) NOT NULL,
  -- Keyword arm of the hybrid retrieval. Generated, so it cannot drift from content.
  tsv           tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig, content)) STORED,
  updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Added after the first ingest: a citation should name the publisher and the
-- year, and the /api/sources endpoint needs them per document. Idempotent so the
-- same file works on a fresh database and on one that already has rows.
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS short_title TEXT NOT NULL DEFAULT '';
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS publisher TEXT NOT NULL DEFAULT '';
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS year TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS chunks_embedding_idx
  ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx
  ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_doc_idx
  ON chunks (doc_id);

-- Demo-scale answer cache. Free-tier model limits are the most likely way a live
-- demo breaks; a repeated question should not cost a request.
CREATE TABLE IF NOT EXISTS answer_cache (
  question_hash TEXT PRIMARY KEY,
  question      TEXT NOT NULL,
  answer        JSONB NOT NULL,
  model         TEXT NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
