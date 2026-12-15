# Emergency care, quoted

A deployed retrieval system over published emergency-care and triage guidance.
Ask a question, get the guidance quoted back with the document, section and page
it came from, or an explicit refusal when the corpus does not cover it.

This is a portfolio project built for an AI Engineer interview. It is a
non-commercial demonstration, it is not affiliated with or endorsed by WHO, ICRC
or MSF, and it is **not medical advice**.

## What is in it

| Layer | Choice | Why |
|---|---|---|
| Corpus | 5 PDFs, 3 WHO publications, 256 chunks | Emergency-care assessment, infant classification, and the interagency triage algorithm itself. All CC BY-NC-SA 3.0 IGO. |
| Chunking | Structure-aware: sections, then paragraph packing, ~650 tokens, 15% overlap, breadcrumb prefix | Triage rules live inside tables and numbered steps; fixed-size windows split a condition from its action. |
| Embeddings | `gemini-embedding-001`, 768 dims, `task_type` per side | Free tier, one key for embed and generate. |
| Vector store | Neon Postgres + pgvector (HNSW) plus a generated `tsvector` | One database for vectors, text, metadata and the answer cache; hybrid search is a SQL join. |
| Retrieval | Dense top-20 + full-text top-20, fused with reciprocal rank fusion, top-6 | Clinical questions carry exact tokens ("SpO2 < 92%", "60 breaths per minute") that dense-only retrieval misses. |
| Answer | `gemini-3.1-flash-lite`, LangChain prompt, citation-marker contract, refusal path | No marker, no claim. An ungrounded answer is discarded, not shown. `gemini-4-hydrogen` was the first choice and answered 503 "high demand" on the live test, which the SDK retry turned into a request that hung past 100s; 3.1-flash-lite answered in 0.6s, so the default changed and a 20s timeout plus a degraded path (show the passages, say there is no summary) were added. |
| Deploy | Next.js page + FastAPI service, one Vercel project via `services` | The RAG work in Python, the page in Next.js, one domain. |

## Run it

```bash
# 1. Corpus (offline, needs poppler: brew install poppler / apt install poppler-utils)
python -m corpus.fetch            # downloads the 5 PDFs, verifies sha256
python -m corpus.build            # -> data/chunks.jsonl, data/content-hashes.txt

# 2. Database (needs DATABASE_URL; see below)
psql "$DATABASE_URL" -f db/schema.sql
python ingest/ingest.py --dry-run # validates the corpus, no key, no database
python ingest/ingest.py           # embeds and upserts; idempotent by content hash

# 3. API (stub mode works with no keys at all)
cd api && uvicorn main:app --reload
curl -s localhost:8000/api/ask -H 'content-type: application/json' \
  -d '{"question":"When should a sick young infant be referred urgently?"}'

# 4. Page
cd web && npm install && npm run dev
```

### Environment

| Variable | Where | What |
|---|---|---|
| `DATABASE_URL` | API, ingest | Neon **pooled** connection string (`-pooler` host, PgBouncer). Serverless functions should use this one. |
| `DATABASE_URL_DIRECT` | ingest, schema | Optional. The non-pooled host. Not needed at this size: the schema and the ingest are single-transaction DDL and upserts, both fine through the pooler. Set it only if a future migration needs session state. |
| `GOOGLE_API_KEY` | API, ingest | Gemini embeddings and generation. |
| `RAG_STUB` | API | `1` forces the stub store even when the keys are present. |
| `ANSWER_MODEL` | API | Defaults to `gemini-4-hydrogen`. |

Without `DATABASE_URL` and `GOOGLE_API_KEY` the API runs on `JsonStubStore`:
BM25 over the committed `data/chunks.jsonl`, plus an extractive answerer. That is
how the page and the contract can be built and tested before any key exists, and
how it runs locally with nothing configured.

## The contract

`POST /api/ask` returns `answer`, `citations[]` (each with document, section,
pages, the quoted passage, licence and source URL), `refused` with a reason,
`escalate`, and the fixed `red_flags` line. `GET /api/sources` returns the
licence surface. `GET /api/health` reports mode and chunk count.

## Measured, not claimed

25-question eval set, both stores, same runner:

| store | hit@6 | top-1 | refusals |
|---|---|---|---|
| stub (BM25 only) | 19/20 | 11/20 | 3/5 |
| **live (dense + full-text, RRF)** | **18/20** | **13/20** | **4/5** |

Live puts the right passage first more often (13 vs 11) and finds the gold passage
slightly less often within six (18 vs 19): the two it misses are Introduction
questions whose answer sits in a chunk that also carries unrelated prose. Hybrid
is not uniformly better, and pretending otherwise would be the first thing an
interviewer unpicks.

The one unanswerable that live mode still answers is a head-injury question at
cosine similarity 0.684 - the corpus discusses head injury, just never imaging.
Catching it needs a threshold of 0.69, which would start refusing a genuinely
answerable question at 0.665. The threshold sits at 0.66: refusing something the
corpus answers is the worse error, because the citation shows the reader exactly
what was used.

Deployed cold start, measured on a deployment that had never been invoked:
`GET /api/health` 0.43s, first `POST /api/ask` 2.2s, warm ask 1.36s, of which
retrieval is 0.19-0.21s.

Live URL: https://1hat-triage-rag.vercel.app

Run `python eval/run_eval.py`. The eval set has 20 answerable questions with a
gold anchor each and 5 that the corpus cannot answer. `python eval/check_gold.py`
fails if a gold anchor stops resolving.

The same run also prints the gap between the lowest answerable top score and the
highest unanswerable one, and in stub mode **that gap is negative** (-2.86): the
two unanswerable questions that BM25 does answer score higher than the weakest
answerable one. So no score cut-off can separate them, which is why the stub
refuses on vocabulary coverage before scoring rather than on a threshold. If the
live run shows a positive gap, that is the improvement worth reporting; if it does
not, the coverage backstop is doing the work and the README should say so.

**Fixed after the first deploy**: one IMCI chunk (page 5) arrived from
`pdftotext -raw` with every space dropped - "Urgentpre-referraltreatmentisshowninbold"
- because that line is built from separately positioned text objects. Pages 6 and
7 carry the same line correctly spaced, so `corpus/clean.py` now repairs a
space-less line from its spaced twin in the same document. One line, one chunk,
one changed content hash, and the eval numbers did not move.

## Layout

```
corpus/     fetch -> PDF -> clean -> structure -> chunks (offline; poppler, no network)
data/       chunks.jsonl, content-hashes.txt, section map
db/         schema.sql (pgvector, HNSW, tsvector, answer cache)
ingest/     embed + upsert into Postgres, idempotent
api/        FastAPI: store, answer contract, schemas
web/        Next.js page
eval/       25 questions, gold-anchor checker, runner
docs/       licence notice, limitations, port proof, why Python
```

## Licence

The source documents are CC BY-NC-SA 3.0 IGO. Every chunk carries its licence
and source URL, the API returns them with every citation, and the page footer
shows the notice. See `docs/licence-notice.md`.
