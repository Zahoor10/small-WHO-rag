"""Score retrieval and refusal against eval/questions.jsonl.

    python eval/run_eval.py            # stub store (BM25), no keys needed
    python eval/run_eval.py --live     # Postgres + Gemini, needs DATABASE_URL and GOOGLE_API_KEY

Two numbers, because they fail differently:

* **hit@k** - was a chunk containing the gold anchor retrieved at all? Scored on
  chunk identity, not on whether the answer reads well.
* **refusal accuracy** - for the unanswerable questions, did the system decline?
  A system that answers everything scores 0 here, and one that refuses everything
  scores 0 on hit@k, so neither can be gamed.

`--live` also prints the top-1 score for each group, so the refusal threshold is
chosen from the gap between them rather than guessed. If there is no gap, that is
a finding to report, not something to paper over with a number.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

from answer import build_answerer, compose  # noqa: E402
from store import JsonStubStore, PostgresHybridStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--live", action="store_true", help="use Postgres + Gemini instead of the stub")
    ap.add_argument("--pause", type=float, default=1.5,
                    help="seconds between questions; the free tier meters per minute")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="0 = to the end")
    ap.add_argument(
        "--cache", default=None,
        help="results cache; one file per store mode by default, so a stub "
             "run cannot replay live rows",
    )
    ap.add_argument("--fresh", action="store_true")
    args = ap.parse_args()

    if not args.cache:
        args.cache = f"/tmp/eval-run-{'live' if args.live else 'stub'}.json"

    if args.live:
        url = os.environ.get("DATABASE_URL")
        if not url or not os.environ.get("GOOGLE_API_KEY"):
            sys.exit("--live needs DATABASE_URL and GOOGLE_API_KEY")
        store = PostgresHybridStore(url)
        label = "live store, dense + keyword fused with RRF"
    else:
        store = JsonStubStore()
        label = "stub store, BM25 only"

    chunks = [
        json.loads(line)
        for line in (ROOT / "data" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    questions = [
        json.loads(line)
        for line in (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    # Refusal is scored through the same code path the API uses (compose), not by
    # reading the store directly. Otherwise the eval measures retrieval and calls
    # it refusal. In --live this now runs the real answerer, because the model's
    # own refusals are part of what a visitor experiences: the earlier version
    # scored every live run with the extractive stub and so never saw them.
    answerer = build_answerer("live" if args.live else "stub")
    hits = rank1 = answerable = 0
    refused_ok = unanswerable = 0
    ans_refused_honest = ans_passages_only = 0
    latencies: list[int] = []
    ans_scores: list[float] = []
    un_scores: list[float] = []
    rows: list[str] = []

    cache_path = Path(args.cache)
    cache: dict = {}
    if cache_path.exists() and not args.fresh:
        cache = json.loads(cache_path.read_text())
    end = len(questions) if not args.limit else min(len(questions), args.offset + args.limit)

    for q in questions[args.offset:end]:
        # A warm cache replays a stored row instead of asking again, so the
        # printed table is reproducible without spending free-tier quota. The
        # replay has to go through the same scoring code as a fresh row, or a
        # fully cached run prints 0/0 and the numbers look unmeasured.
        cached = None if args.fresh else cache.get(q["id"])
        if cached:
            ids = list(cached["ids"])
            top_score = float(cached["top"])
            outcome = cached["outcome"]
            refused = bool(cached["refused"])
            latencies.append(int(cached["latency_ms"]))
        else:
            if args.live and args.pause:
                time.sleep(args.pause)
            started = time.perf_counter()
            retrieved = store.search(q["question"], k=args.k)
            ids = [r.id for r in retrieved]
            # In live mode the ordering score is an RRF rank with three possible
            # values; the confidence the gate reads is cosine similarity.
            top_score = (
                (retrieved[0].similarity or 0.0)
                if (store.mode == "live" and retrieved)
                else (retrieved[0].score if retrieved else 0.0)
            )

            response = compose(
                q["question"], retrieved, answerer, store.mode,
                int((time.perf_counter() - started) * 1000),
            )
            latencies.append(response.latency_ms)
            outcome = response.outcome
            refused = response.refused
            cache[q["id"]] = {
                "outcome": response.outcome,
                "latency_ms": response.latency_ms,
                "refused": response.refused,
                "refusal_reason": response.refusal_reason,
                "top": round(top_score, 4),
                "ids": ids,
            }
            cache_path.write_text(json.dumps(cache, indent=1))

        if not q["answerable"]:
            unanswerable += 1
            un_scores.append(top_score)
            ok = refused
            refused_ok += ok
            rows.append(
                f"{q['id']}  {'REFUSED' if ok else 'ANSWERED':9} {'ok' if ok else 'MISS':4} "
                f"top={top_score:7.4f}  {q['question'][:56]}"
            )
            continue

        answerable += 1
        ans_scores.append(top_score)
        if outcome == "refused":
            ans_refused_honest += 1
        elif outcome == "degraded":
            ans_passages_only += 1
        gold_ids = [
            c["id"]
            for c in chunks
            if c["doc_id"] == q["gold"]["doc_id"] and q["gold"]["anchor"] in c["text"]
        ]
        hit = any(i in gold_ids for i in ids)
        first = bool(ids) and ids[0] in gold_ids
        hits += hit
        rank1 += first
        rows.append(
            f"{q['id']}  {'HIT' if hit else 'MISS':9} {'top1' if first else '    ':4} "
            f"top={top_score:7.4f}  {q['question'][:56]}"
        )

    print("\n".join(rows))
    print(
        f"\nhit@{args.k}: {hits}/{answerable}   top-1: {rank1}/{answerable}   "
        f"refusals: {refused_ok}/{unanswerable}   ({label})"
    )
    if latencies:
        lat = sorted(latencies)
        p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))]
        import statistics as stats
        print(
            f"latency median {stats.median(lat):.0f} ms | p95 {p95} ms | max {max(lat)} ms"
            " (search + answer)"
        )
    print(
        f"answerable questions with no answer at all: {ans_refused_honest}/{answerable}"
        f"   (passages only, no summary: {ans_passages_only})"
    )
    if ans_scores and un_scores:
        low, high = min(ans_scores), max(un_scores)
        print(
            f"lowest answerable top score {low:.5f} | highest unanswerable {high:.5f} | "
            f"gap {low - high:+.5f}"
        )
        print("put MIN_SCORE['live'] inside that gap, or report that there is no gap")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
