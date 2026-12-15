"""Load data/chunks.jsonl into Postgres with Gemini embeddings.

    python ingest/ingest.py --dry-run        # no database, no API key needed
    python ingest/ingest.py                  # needs DATABASE_URL and GOOGLE_API_KEY
    python ingest/ingest.py --reset          # delete this corpus's rows, then load

Idempotent by content hash: a chunk whose text has not changed is skipped, so
re-running after a chunker tweak only pays for the chunks that actually changed.
That matters because the embedding call is the only paid step in the build.

This is a build step, not a request path. It runs on a laptop or in CI, once,
and writes a persistent index. Nothing here is imported by the deployed app,
which is why poppler, unpdf and this script's dependencies never enter the
function bundle.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "chunks.jsonl"
SCHEMA = ROOT / "db" / "schema.sql"

EMBED_MODEL = os.environ.get("EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = int(os.environ.get("EMBED_DIM", "768"))
BATCH = int(os.environ.get("EMBED_BATCH", "16"))
# The free tier meters embeddings per *content*, not per HTTP request: the metric
# is embed_content_free_tier_requests at 100 per minute. Batching therefore does
# not buy throughput, only fewer round trips, so the ingest paces itself by text
# count and backs off when the API says how long to wait.
EMBED_RPM = int(os.environ.get("EMBED_RPM", "90"))
MAX_RETRIES = 8


def load_chunks() -> list[dict]:
    with CHUNKS.open(encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    if not rows:
        sys.exit(f"no chunks in {CHUNKS}; run `npm run chunks` first")
    return rows


def validate(rows: list[dict]) -> None:
    """Cheap invariants. A bad chunk is worse than a missing one."""
    seen: set[str] = set()
    for r in rows:
        for key in ("id", "doc_id", "content", "text", "content_hash", "citation"):
            if not r.get(key):
                sys.exit(f"chunk {r.get('id', '?')} missing {key}")
        if r["id"] in seen:
            sys.exit(f"duplicate chunk id {r['id']}")
        seen.add(r["id"])
        if len(r["text"]) < 40:
            sys.exit(f"chunk {r['id']} is {len(r['text'])} chars: too small to be a passage")
        if len(r["content"]) > 4000:
            sys.exit(f"chunk {r['id']} is {len(r['content'])} chars: over the embedding budget")
        if not r["licence"]:
            sys.exit(f"chunk {r['id']} has no licence: every row must carry its terms")


def report(rows: list[dict]) -> None:
    by_doc: dict[str, list[dict]] = {}
    for r in rows:
        by_doc.setdefault(r["doc_id"], []).append(r)
    print(f"{len(rows)} chunks from {len(by_doc)} documents")
    for doc, items in by_doc.items():
        chars = sorted(len(i["text"]) for i in items)
        print(
            f"  {doc:24} {len(items):4} chunks  "
            f"median {chars[len(chars) // 2]:5} chars  "
            f"max {chars[-1]:5}  licence {items[0]['licence']}"
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="validate the corpus, touch nothing")
    ap.add_argument("--reset", action="store_true", help="delete this corpus's rows first")
    ap.add_argument("--limit", type=int, default=0, help="embed at most N chunks (smoke test)")
    args = ap.parse_args()

    rows = load_chunks()
    validate(rows)
    report(rows)

    if args.dry_run:
        print("\ndry run: corpus is valid, nothing was embedded and nothing was written")
        return 0

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        sys.exit("DATABASE_URL is not set")

    if not os.environ.get("GOOGLE_API_KEY"):
        sys.exit("GOOGLE_API_KEY is not set")

    import psycopg
    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    embedder = GoogleGenerativeAIEmbeddings(
        model=f"models/{EMBED_MODEL}",
        task_type="retrieval_document",
        output_dimensionality=EMBED_DIM,
    )

    if args.limit:
        rows = rows[: args.limit]

    embedded = skipped = 0
    with psycopg.connect(database_url, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(SCHEMA.read_text())
            conn.commit()

            if args.reset:
                doc_ids = sorted({r["doc_id"] for r in rows})
                cur.execute("DELETE FROM chunks WHERE doc_id = ANY(%s)", (doc_ids,))
                conn.commit()
                print(f"reset: removed rows for {len(doc_ids)} documents")

            cur.execute("SELECT id, content_hash FROM chunks")
            existing = dict(cur.fetchall())

            todo = [r for r in rows if existing.get(r["id"]) != r["content_hash"]]
            skipped = len(rows) - len(todo)
            print(f"{len(todo)} chunks to embed, {skipped} unchanged")

            min_interval = 60.0 / EMBED_RPM
            last_call = 0.0
            for start in range(0, len(todo), BATCH):
                batch = todo[start : start + BATCH]
                wait = min_interval * len(batch) - (time.monotonic() - last_call)
                if wait > 0:
                    time.sleep(wait)
                last_call = time.monotonic()
                vectors = embed_with_retry(embedder, [b["content"] for b in batch])
                cur.executemany(
                    """
                    INSERT INTO chunks (id, doc_id, doc_title, short_title, publisher, year,
                                        chapter, section,
                                        page_start, page_end, citation, breadcrumb,
                                        content, body, content_hash, licence,
                                        licence_url, source_url, embedding)
                    VALUES (%(id)s, %(doc_id)s, %(doc_title)s, %(short_title)s, %(publisher)s,
                            %(year)s, %(chapter)s, %(section)s,
                            %(page_start)s, %(page_end)s, %(citation)s, %(breadcrumb)s,
                            %(content)s, %(text)s, %(content_hash)s, %(licence)s,
                            %(licence_url)s, %(source_url)s, %(embedding)s)
                    ON CONFLICT (id) DO UPDATE SET
                        doc_id = EXCLUDED.doc_id,
                        doc_title = EXCLUDED.doc_title,
                        short_title = EXCLUDED.short_title,
                        publisher = EXCLUDED.publisher,
                        year = EXCLUDED.year,
                        chapter = EXCLUDED.chapter,
                        section = EXCLUDED.section,
                        page_start = EXCLUDED.page_start,
                        page_end = EXCLUDED.page_end,
                        citation = EXCLUDED.citation,
                        breadcrumb = EXCLUDED.breadcrumb,
                        content = EXCLUDED.content,
                        body = EXCLUDED.body,
                        content_hash = EXCLUDED.content_hash,
                        licence = EXCLUDED.licence,
                        licence_url = EXCLUDED.licence_url,
                        source_url = EXCLUDED.source_url,
                        embedding = EXCLUDED.embedding,
                        updated_at = now()
                    """,
                    [{**b, "embedding": vec} for b, vec in zip(batch, vectors)],
                )
                conn.commit()
                embedded += len(batch)
                print(f"  {embedded}/{len(todo)} embedded", end="\r", flush=True)

    print(f"\ndone: {embedded} embedded, {skipped} skipped as unchanged")
    return 0


def embed_with_retry(embedder, texts: list[str]) -> list[list[float]]:
    """Free-tier rate limits are the expected failure, so back off rather than die.

    The API tells us how long to wait ("retry in 49.6s", or a retryDelay field);
    honouring that beats exponential guesswork.
    """
    for attempt in range(MAX_RETRIES):
        try:
            return embedder.embed_documents(texts)
        except Exception as err:  # noqa: BLE001 - provider errors vary by version
            if attempt == MAX_RETRIES - 1:
                raise
            msg = str(err)
            m = re.search(r"retry in ([\d.]+)s", msg) or re.search(
                r"retryDelay['\"]?: ?['\"]?([\d.]+)s", msg
            )
            wait = float(m.group(1)) + 2 if m else min(60.0, 4 * 2**attempt)
            print(f"\n  embed failed ({err.__class__.__name__}), sleeping {wait:.0f}s", flush=True)
            time.sleep(wait)
    raise RuntimeError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())
