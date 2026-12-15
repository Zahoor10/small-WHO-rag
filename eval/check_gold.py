"""Check that every gold anchor in questions.jsonl actually resolves.

    python eval/check_gold.py

An eval set whose gold answers do not exist in the index measures nothing, and a
gold anchor that matches fifty chunks cannot tell a good retrieval from a bad
one. This prints, per question, how many chunks match the anchor and which pages
they sit on, and fails if an anchor resolves to nothing.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "chunks.jsonl"
QUESTIONS = ROOT / "eval" / "questions.jsonl"

LOOSE = 6  # an anchor matching more than this is too generic to score on


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main() -> int:
    chunks = load(CHUNKS)
    questions = load(QUESTIONS)
    failures = 0
    warnings = 0

    print(f"{len(chunks)} chunks, {len(questions)} questions\n")
    for q in questions:
        if not q["answerable"]:
            # An unanswerable question is only a real test if its terms are truly
            # absent from the index. If a term shows up, the question is
            # answerable and belongs in the scored set instead.
            # Word boundaries matter: a bare substring test reported "CT head" as
            # present because it matched "suspeCT HEAD" inside a sentence.
            leaked = sorted(
                {
                    term
                    for term in q.get("absent", [])
                    for c in chunks
                    if re.search(rf"\b{re.escape(term)}\b", c["text"], re.I)
                }
            )
            status = "ok" if not leaked else f"LEAKS{leaked}"
            if leaked:
                failures += 1
            print(f"{q['id']}  {status:11} {q['question'][:64]:64} absent={q.get('absent')}")
            continue
        gold = q["gold"]
        hits = [
            c
            for c in chunks
            if c["doc_id"] == gold["doc_id"] and gold["anchor"] in c["text"]
        ]
        pages = sorted({c["page_start"] for c in hits})
        status = "ok"
        if not hits:
            status = "MISSING"
            failures += 1
        elif len(hits) > LOOSE:
            status = f"LOOSE({len(hits)})"
            warnings += 1
        print(
            f"{q['id']}  {status:9} {q['question'][:64]:64} "
            f"anchor={gold['anchor'][:34]!r} pages={pages}"
        )

    print(f"\n{len(questions)} questions, {failures} missing anchors, {warnings} loose anchors")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
