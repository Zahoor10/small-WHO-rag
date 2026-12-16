# Emergency care, quoted

**Live: https://small-who-rag.vercel.app**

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
| Answer | `gemini-3.1-flash-lite`, LangChain prompt, citation-marker contract, refusal path | No marker, no claim. A summary whose sentences lose their markers is kept and marked `approximate` with every retrieved passage attached; only a refusal or a passage-less answer is withheld. Generation is capped at 8s wall clock and degrades to the passages. `gemini-4-hydrogen` was the first choice and answered 503 "high demand" on the live test, which the SDK retry turned into a request that hung past 100s; 3.1-flash-lite answered in 0.6s, so the default changed and a 20s timeout plus a degraded path (show the passages, say there is no summary) were added. |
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
| `ANSWER_MODEL` | API | Defaults to `gemini-3.1-flash-lite`. |

Without `DATABASE_URL` and `GOOGLE_API_KEY` the API runs on `JsonStubStore`:
BM25 over the committed `data/chunks.jsonl`, plus an extractive answerer. That is
how the page and the contract can be built and tested before any key exists, and
how it runs locally with nothing configured.

## The contract

`POST /api/ask` returns `answer`, `citations[]` (each with document, section,
pages, the quoted passage, licence and source URL), `refused` with a reason,
`escalate`, and the fixed `red_flags` line.

## Uploading your own document

The WHO corpus is the default. A visitor can add one PDF on top of it, and the
answer says which document it came from.

`POST /api/upload` (multipart) parses the PDF with `pypdf` inside the function,
chunks it with a paragraph-packing splitter (1,800 characters, 180 overlap, so a
list stays with its lead-in), embeds it with the same model the corpus uses, and
stores it in `upload_sessions` and `upload_chunks` keyed by a session id. The
browser keeps that id in local storage; there are no accounts.

Isolation is structural, not a promise: nothing in the upload path can write to
`chunks`, so an upload cannot pollute the shared corpus. Retrieval runs the
corpus search as usual, runs the session search on top, and merges the two by
cosine similarity, keeping six. An upload can win the top slot when it is the
better match, and every citation carries `origin: "upload" | "corpus"` so the UI
can label it. An upload citation reads "Uploaded document, `<filename>`, p. N"
and its licence line says "Uploaded by the visitor; not a WHO document".

Caps, all enforced in `api/uploads.py`: 4.3 MB, 15 pages, 40 chunks, 25 questions
per session, 2 hour expiry with expired sessions deleted on the next upload.

Two of those numbers are smaller than the platform would allow, on purpose. The
body cap is 4.3 MB because Vercel refuses a function request over 4.5 MB with a
bare `413 FUNCTION_PAYLOAD_TOO_LARGE` before the app runs - measured: a 4.0 MB
upload passed and 4.4 MB died at the platform, so the app's own 10 MB cap was
fiction and its refusal was unreadable. The page and chunk caps are 15 and 40
because every chunk costs one embedding call, and the free tier meters
`embed_content` per minute and caps it at 1,000 requests per day: a burst of 80
is refused outright. A 15-page upload is 15-20 calls and survives a demo; a
40-page one does not. The cap is set by the bottleneck, not by what the platform
would accept.
A non-PDF, a password-protected file, a damaged file and a PDF with no text layer
(a scan, which would need OCR) are each refused with a sentence a visitor can
read. `eval/test_regressions.py --uploads` tests the isolation directly: a
session sees its own chunks, cannot see another session's, and a corpus-only
search never returns an uploaded one. `GET /api/sources` returns the
licence surface. `GET /api/health` reports mode and chunk count.

## Measured, not claimed

Two question sets, because they measure different things. The 25-question set was
written in the corpus's own words by whoever built it; the 30-question stranger
set (`eval/stranger-questions.jsonl`) was written the way a visitor types, and it
exists because the first person outside the build concluded from four questions
that the demo "only answers some questions".

| set | store | hit@6 | top-1 | out-of-scope refused | answerable questions with no answer |
|---|---|---|---|---|---|
| 25 questions | stub (BM25 only) | 19/20 | 11/20 | 3/5 | 0/20 |
| **25 questions** | **live (dense + full-text, RRF)** | **18/20** | **13/20** | **4/5** | **0/20** |
| 30 stranger questions | live | - | - | 7/8 | **0/14** |

Every row in that table was re-measured on 16 December 2026 against commit
`48e1025`, the code that is deployed, with `python eval/run_eval.py --live` and
`python eval/run_stranger.py --live`; the stub row needs no keys. A request that
hits a transient rate limit is stored as `degraded` (passages, no summary) and
re-asked rather than counted, so the table reflects completed requests. The
gate's calibration (0.6408 / 0.6885 below) was re-run the same day. The
deployed cold-start timings further down were measured earlier, on the
deployment's first request, and were not re-run here.

The last column is the honest one: it counts every way an answer can fail to
arrive (the score gate, the vocabulary gate, the model declining, the model
timing out), not just the gate. Before the fixes below it was 6/18 on the
stranger set; the earlier "refusals 4/5" figure counted the gate only and
overstated the demo.

Latency on the live path, search plus answer in one request: 25-question set
median 0.86s, p95 1.05s, max 2.21s; stranger set median 0.84s, p95 0.92s, max
0.94s. The 25-question maximum is the first request of the run on a cold
function, not a steady-state number. The stub answerer scores the stranger set in
about 2ms, answers 25 of 30 and lets 4 of the 8 out-of-scope questions through,
which is the gap the live path exists to close.

Live puts the right passage first more often (13 vs 11) and finds the gold passage
slightly less often within six (18 vs 19): the two it misses are Introduction
questions whose answer sits in a chunk that also carries unrelated prose. Hybrid
is not uniformly better, and pretending otherwise would be the first thing an
interviewer unpicks.

The one unanswerable that live mode still answers is a head-injury question at
cosine similarity 0.684 - the corpus discusses head injury, just never imaging.
There is no clean gap: across both sets the weakest answerable question scores
0.6408 and the strongest out-of-scope one 0.6885 (`eval/calibrate.py` prints the
table). So the gate is two-stage. Below 0.62 the question is refused on the score
alone. Between 0.62 and 0.69 the model's own refusal stands, because retrying in
that band is how an out-of-scope question turns into a plausible answer. Above
0.69 a refusal gets one guarded retry with the closest passage quoted back, which
is what fixes the paracetamol case: the dose line was in the retrieved passage
and the model said NOT_IN_CORPUS twice.

One question sits on the boundary by decision: "how do i calculate drug doses for
children by weight" is answered from IMCI's own dosing text ("use the infant's age
or weight to identify the correct medication and dose") with a citation. Nothing
is invented in it, and the corpus has no calculation method, so refusing it would
need the threshold at 0.67 and would cost two answerable questions, one of them
the adrenaline dose. It is counted as boundary, not as an out-of-scope answer.

Deployed cold start, measured on a deployment that had never been invoked:
`GET /api/health` 0.43s, first `POST /api/ask` 2.2s, warm ask 1.36s, of which
retrieval is 0.19-0.21s.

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

**Fixed after the stranger test** (the four changes that moved 6/18 to 1/14):
a summary that loses its `[n]` markers is kept and marked `approximate` instead
of deleted; the model gets one guarded retry before it is allowed to say
NOT_IN_CORPUS; the vocabulary gate maps clinical synonyms (newborn/young infant,
referred/refer urgently) instead of demanding the corpus's exact words; lettered
enumerations are checked so an AVPU answer covers A, V, P and U; and the prompt
carries one glossary line mapping the red/yellow/green vocabulary onto the
posters' own dispositions (high acuity resuscitation, clinical treatment area, low
acuity area or waiting area), because "green" appears zero times in all five PDFs
and it is the word everyone types. Two smaller
ones: passages sent to the model are no longer cut at 420 characters (that cut
the paracetamol children's dose off the end of a medication table), and a model
call is capped at 8 seconds wall clock instead of 29.

**Fixed after the first deploy**: one IMCI chunk (page 5) arrived from
`pdftotext -raw` with every space dropped - "Urgentpre-referraltreatmentisshowninbold"
- because that line is built from separately positioned text objects. Pages 6 and
7 carry the same line correctly spaced, so `corpus/clean.py` now repairs a
space-less line from its spaced twin in the same document. One line, one chunk,
one changed content hash, and the eval numbers did not move.

## Tests

```bash
python eval/check_gold.py                 # every gold anchor still resolves in the index
python eval/test_regressions.py           # the four invariants, stub store, no keys, ~2s
python eval/test_regressions.py --live    # the same against the real pipeline, ~3 min, needs keys
python eval/test_regressions.py --uploads # upload isolation
```

`check_gold.py` fails if a gold anchor stops matching a chunk. `test_regressions.py`
covers the four things that must never come back: an answerable question with no
answer, an out-of-scope question that gets answered, a number with a unit missing
from the passages it cites, and the named failures in `docs/root-cause.md`.

## Layout

```
corpus/     fetch -> PDF -> clean -> structure -> chunks (offline; poppler, no network)
data/       chunks.jsonl, content-hashes.txt, section map
db/         schema.sql (pgvector, HNSW, tsvector, answer cache)
ingest/     embed + upsert into Postgres, idempotent
api/        FastAPI: store, answer contract, schemas
web/        Next.js page
eval/       25 + 30 questions, runners, gate calibrator, regression tests
docs/       licence notice, limitations, port proof, why Python
```

## Licence

The source code in this repository is MIT licensed. See [LICENSE](LICENSE).

The five source documents are not covered by that licence: they are CC BY-NC-SA
3.0 IGO. Every chunk carries its licence and source URL, the API returns them
with every citation, and the page footer shows the notice. See
`docs/licence-notice.md`.
