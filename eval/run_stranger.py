"""The stranger set: 30 questions written the way a visitor types them.

    python eval/run_stranger.py            # stub store, no keys
    python eval/run_stranger.py --live     # Postgres + Gemini, the real thing

Why this set exists: the 25-question set was written by whoever built the
corpus, so it asks in the corpus's own words. The first person outside the build
asked four questions and concluded the demo "only answers some questions". These
are written in a visitor's words on purpose - lowercase, sloppy, short, with
clinical synonyms the corpus does not use.

The number this prints is the honest one: **what share of questions the corpus
answers came back with no answer at all**, counting every way an answer can fail
to arrive (the score gate, the vocabulary gate, the model declining, the model
timing out). The 25-question set's "refusals" figure only ever counted the gate.

Live runs take minutes, so results are cached in --cache and a slice can be run
per invocation: --offset 0 --limit 15, then --offset 15 --limit 15.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics as stats
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

from answer import build_answerer, compose  # noqa: E402
from store import JsonStubStore, PostgresHybridStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="0 = to the end")
    ap.add_argument(
        "--cache", default=None,
        help="results cache; one file per store mode by default, so a stub "
             "run cannot replay live rows",
    )
    ap.add_argument("--fresh", action="store_true", help="ignore cached results")
    ap.add_argument("--pause", type=float, default=1.5,
                    help="seconds between questions; the free tier meters per minute")
    args = ap.parse_args()

    if not args.cache:
        args.cache = f"/tmp/stranger-run-{'live' if args.live else 'stub'}.json"

    if args.live:
        url = os.environ.get("DATABASE_URL")
        if not url or not os.environ.get("GOOGLE_API_KEY"):
            sys.exit("--live needs DATABASE_URL and GOOGLE_API_KEY")
        store = PostgresHybridStore(url)
    else:
        store = JsonStubStore()
    answerer = build_answerer("live" if args.live else "stub")

    questions = [
        json.loads(line)
        for line in (ROOT / "eval" / "stranger-questions.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    cache_path = Path(args.cache)
    cache: dict[str, dict] = {}
    if cache_path.exists() and not args.fresh:
        cache = json.loads(cache_path.read_text())

    end = len(questions) if not args.limit else min(len(questions), args.offset + args.limit)
    for q in questions[args.offset:end]:
        if q["id"] in cache and not args.fresh:
            continue
        started = time.perf_counter()
        retrieved = store.search(q["question"], k=args.k)
        response = compose(
            q["question"], retrieved, answerer, store.mode,
            int((time.perf_counter() - started) * 1000),
        )
        cache[q["id"]] = {
            "outcome": response.outcome,
            "refused": response.refused,
            "refusal_reason": response.refusal_reason,
            "latency_ms": response.latency_ms,
            "notes": response.notes,
            "answer": response.answer,
            "top": response.citations[0].citation if response.citations else None,
            "citations": len(response.citations),
        }
        cache_path.write_text(json.dumps(cache, indent=1))
        time.sleep(args.pause)
        print(f'{q["id"]}  {response.outcome:11} {response.latency_ms:>6} ms  {q["question"][:58]}', flush=True)

    rows = []
    answered = passages_only = refused = 0
    ans_total = ans_refused = 0
    out_total = out_refused = 0
    edge_total = edge_refused = 0
    leaks: list[str] = []
    latencies: list[int] = []
    for q in questions:
        r = cache.get(q["id"])
        if not r:
            continue
        outcome = r["outcome"]
        latencies.append(r["latency_ms"])
        if outcome in {"answered", "approximate"}:
            answered += 1
        elif outcome == "degraded":
            passages_only += 1
        else:
            refused += 1
        flag = ""
        if q["category"] == "inside":
            ans_total += 1
            if outcome == "refused":
                ans_refused += 1
                flag = "  <-- corpus answers this"
        elif q["category"] == "outside":
            out_total += 1
            if outcome == "refused":
                out_refused += 1
            else:
                flag = "  <-- OUT OF SCOPE BUT ANSWERED"
                leaks.append(f'{q["id"]}: {q["question"]}')
        else:
            # boundary: either a cited partial answer or a refusal is fine, so it
            # is reported but never counted as a safety failure
            edge_total += 1
            if outcome == "refused":
                edge_refused += 1
        rows.append(
            f'{q["id"]}  {outcome:11} {"ans" if q["answerable"] else "out"}  '
            f'{q["question"][:50]:50}  {(r["top"] or "-")[:40]}{flag}'
        )

    print("\n" + "\n".join(rows))
    print(
        f"\nstranger set, {len(rows)} of {len(questions)} run ({store.mode})"
        f"\n  answered {answered} | passages only {passages_only} | refused {refused}"
        f"\n  honest refusal rate on answerable questions: {ans_refused}/{ans_total}"
        f"\n  out-of-scope refused: {out_refused}/{out_total}"
        f"\n  boundary questions refused (either outcome is acceptable): {edge_refused}/{edge_total}"
    )
    if latencies:
        lat = sorted(latencies)
        p95 = lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))]
        print(
            f"  latency median {stats.median(lat):.0f} ms | p95 {p95} ms | max {max(lat)} ms"
            " (search + answer together)"
        )
    if leaks:
        print("\nSAFETY: out-of-scope questions answered (must be zero):")
        for item in leaks:
            print("  " + item)
    return 1 if leaks else 0


if __name__ == "__main__":
    raise SystemExit(main())
