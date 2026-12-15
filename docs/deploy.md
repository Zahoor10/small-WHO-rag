# Deploy runbook

The sequence, in order, with what each step proves. Written to be run once the
credentials exist, without decisions in the middle.

## 0. Preconditions

| Thing | Where it comes from | Needed by |
|---|---|---|
| `DATABASE_URL` | Neon, **pooled** host (`-pooler`, PgBouncer) | ingest, API |
| `GOOGLE_API_KEY` | Google AI Studio | ingest, API |
| Vercel project | repo root, so `vercel.json` is read | deploy |

Secrets live in the vault and are read inside the command that needs them; they
are never printed, echoed or written into the repo. `.gitignore` already covers
`.env` and `.env.local`.

## 1. Schema

```bash
psql "$DATABASE_URL" -f db/schema.sql
```

Idempotent: `CREATE EXTENSION IF NOT EXISTS`, `CREATE TABLE IF NOT EXISTS`,
`CREATE INDEX IF NOT EXISTS`. Safe against a fresh database and safe to re-run.
Through the pooler is fine at this size: no session state, no advisory locks.

## 2. Ingest

```bash
python ingest/ingest.py --dry-run     # validates the corpus, touches nothing
python ingest/ingest.py               # 256 chunks, 16 per batch
```

Idempotent by content hash, so a re-run only pays for changed chunks. Expect the
first run to take a minute or two on the free tier; the script backs off on rate
limits rather than dying.

Verify:

```sql
SELECT doc_id, count(*) FROM chunks GROUP BY 1 ORDER BY 2 DESC;
SELECT count(*) FROM chunks WHERE embedding IS NULL;   -- must be 0
```

## 3. Calibrate the live refusal threshold

`MIN_SCORE["live"]` in `api/answer.py` is a placeholder until real embedding
scores exist. Procedure:

```bash
python eval/run_eval.py --live     # per-question top scores + the threshold gap
```

Read the top-1 score of the five unanswerable questions against the twenty
answerable ones, and put the threshold in the gap. If there is no gap, that is a
finding: the corpus-coverage backstop in `answer.py` becomes the only guard and
the report should say so rather than pick a number that pretends otherwise.

## 4. Live eval

```bash
python eval/run_eval.py --live
```

Record `hit@6`, `top-1` and `refusals` next to the stub numbers in the README.

## 5. Deploy

```bash
vercel link                       # or: create the project from the GitHub repo
vercel env add DATABASE_URL production
vercel env add GOOGLE_API_KEY production
vercel deploy --prod
```

`vercel.json` declares two services, `web` (Next.js) and `api` (FastAPI,
`main:app`), with `/api/(.*)` routed to the API and everything else to the page.
The repo root must be the project root or the services block is ignored.

## 6. Verify the deploy, in this order

1. `GET /api/health` -> `{"status":"ok","mode":"live","chunks":256}`. If it says
   `stub`, the environment variables did not reach the function.
2. `POST /api/ask` with an answerable question -> citations with page numbers.
3. `POST /api/ask` with an unanswerable one -> `refused: true`.
4. Screenshot the page with a real answer and its citations.

## 7. Measure the cold start

Cold start is the one number that has to be measured rather than estimated.

```bash
# after the function has been idle for at least 5 minutes
curl -s -o /dev/null -w '%{time_starttransfer}\n' https://<deployment>/api/health
curl -s -o /dev/null -w '%{time_total}\n' \
  -X POST https://<deployment>/api/ask \
  -H 'content-type: application/json' \
  -d '{"question":"When should a sick young infant be referred urgently?"}'
```

Run each three times: the first request after idle includes the function start
and, if the database has scaled to zero, the Neon wake. Report the first-request
number and the warm number separately, because they differ by an order of
magnitude and only one of them is what an interviewer will feel.
