"""Fit the two refusal gates against both question sets.

    python eval/calibrate.py     # needs DATABASE_URL and GOOGLE_API_KEY

Prints, for every question in the 25-question set and the 30-question stranger
set: the cosine similarity of the best passage, the synonym-aware coverage of the
question's vocabulary, and whether the corpus actually answers it. Then sweeps
MIN_SCORE and prints the cost of each candidate: how many answerable questions it
refuses, and how many out-of-scope questions it lets through.

The trade is not symmetric. Letting an out-of-scope question through is visible
and bounded (the citation shows what was used, and the red-flag line is always
there); refusing a question the corpus answers reads as a broken demo. Both
numbers are printed so the choice is made from data rather than taste.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

from answer import MIN_RETRIEVED_COVERAGE, _retrieved_coverage  # noqa: E402
from store import PostgresHybridStore  # noqa: E402


def main() -> int:
    url = os.environ.get("DATABASE_URL")
    if not url or not os.environ.get("GOOGLE_API_KEY"):
        sys.exit("needs DATABASE_URL and GOOGLE_API_KEY")
    store = PostgresHybridStore(url)

    rows = []
    for name, path in (
        ("eval", ROOT / "eval" / "questions.jsonl"),
        ("stranger", ROOT / "eval" / "stranger-questions.jsonl"),
    ):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            q = json.loads(line)
            retrieved = store.search(q["question"], k=6)
            sim = max((r.similarity or 0.0) for r in retrieved) if retrieved else 0.0
            cov, missing = _retrieved_coverage(q["question"], retrieved)
            rows.append(
                {
                    "set": name,
                    "id": q["id"],
                    "q": q["question"],
                    "answerable": q["answerable"],
                    "sim": sim,
                    "cov": cov,
                    "missing": sorted(missing),
                }
            )

    for r in sorted(rows, key=lambda r: -r["sim"]):
        print(
            f'{r["set"]:8} {r["id"]:4} {"ans" if r["answerable"] else "out"} '
            f'sim={r["sim"]:.4f} cov={r["cov"]:.2f}  {r["q"][:56]}'
            + (f'  missing={r["missing"]}' if r["missing"] else "")
        )

    ans = [r for r in rows if r["answerable"]]
    out = [r for r in rows if not r["answerable"]]
    print(f"\nanswerable {len(ans)} | out-of-scope {len(out)}")
    print(
        f"coverage gate at {MIN_RETRIEVED_COVERAGE}: "
        f"{sum(1 for r in ans if r['cov'] < MIN_RETRIEVED_COVERAGE)} answerable refused, "
        f"{sum(1 for r in out if r['cov'] < MIN_RETRIEVED_COVERAGE)} out-of-scope refused"
    )
    print("\nthreshold sweep (gate = sim >= t and cov >= MIN_RETRIEVED_COVERAGE)")
    print("  t     answerable-refused   out-of-scope-answered")
    for i in range(50, 76):
        t = i / 100
        ar = sum(1 for r in ans if not (r["sim"] >= t and r["cov"] >= MIN_RETRIEVED_COVERAGE))
        oa = sum(1 for r in out if r["sim"] >= t and r["cov"] >= MIN_RETRIEVED_COVERAGE)
        print(f"  {t:.2f}   {ar:>3} / {len(ans)}            {oa:>3} / {len(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
