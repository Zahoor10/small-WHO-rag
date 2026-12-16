"""Regression tests for the things that must never quietly come back.

    python eval/test_regressions.py              # stub store, no keys, ~2s
    python eval/test_regressions.py --live       # real pipeline, ~3 min, needs keys
    python eval/test_regressions.py --live --subset known   # just the named cases
    pytest eval/test_regressions.py             # same assertions under pytest

Four invariants, from the stranger test (docs/root-cause.md):

1. No answerable question comes back with no answer. This is the one that made a
   visitor say the demo "only answers some questions".
2. Every out-of-scope question is refused.
3. No number with a unit in an answer is missing from the passages that answer
   cites. This is the "no invented dose" rule, checked mechanically rather than
   trusted.
4. The specific failures from the root-cause document still behave: SAMPLE,
   newborn referral, adrenaline dose, paracetamol dose, "not breathing", AVPU's
   four letters, and the triage colours.

A fix that quietly comes back is worse than no fix, so these run against the same
`compose()` path the API uses, not against the store directly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))

from answer import build_answerer, compose  # noqa: E402
from store import JsonStubStore, PostgresHybridStore  # noqa: E402

SETS = {
    "eval": ROOT / "eval" / "questions.jsonl",
    "stranger": ROOT / "eval" / "stranger-questions.jsonl",
}

#: The named failures, and what a fixed pipeline does with each.
KNOWN_FIXES = {
    "s01": {"must_answer": True, "expect": ("bag-mask", "bvm", "ventilat")},
    "s06": {"must_answer": True, "expect": ("refer",)},
    "s07": {"must_answer": True, "expect": ("acuity",)},
    "s09": {"must_answer": True, "expect": ("pain", "unresponsive")},
    "s13": {"must_answer": True, "expect": ("sample",)},
    "b01": {"must_answer": True, "expect": ("0.5", "mg")},
    "b02": {"must_answer": True, "expect": ("mg/kg",)},
    "b08": {"must_answer": False, "expect": ()},
    "b07": {"must_answer": False, "expect": ()},
    "o01": {"must_answer": False, "expect": ()},
    "o06": {"must_answer": False, "expect": ()},
}

_NUM_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(mg|ml|mcg|g|kg|%|hours?|hrs?|minutes?|mins?|days?)\b", re.I)
_UNIT_FAMILY = {
    "mg": "mass", "mcg": "mass", "g": "mass", "kg": "mass", "ml": "volume",
    "%": "percent", "hour": "time", "hours": "time", "hr": "time", "hrs": "time",
    "minute": "time", "minutes": "time", "min": "time", "mins": "time",
    "day": "time", "days": "time",
}


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _build(live: bool):
    if not live:
        return JsonStubStore(), build_answerer("stub")
    url = os.environ.get("DATABASE_URL")
    if not url or not os.environ.get("GOOGLE_API_KEY"):
        raise SystemExit("--live needs DATABASE_URL and GOOGLE_API_KEY")
    return PostgresHybridStore(url), build_answerer("live")


def _source_text(citations) -> str:
    """The chunks a citation points at, from the committed corpus.

    Checking against `citation.quote` would be checking against the display
    truncation (420 characters) rather than the source, and that is exactly the
    mistake that caused the paracetamol failure in the first place.
    """
    chunks = [
        json.loads(line)
        for line in (ROOT / "data" / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    parts = []
    for citation in citations:
        for chunk in chunks:
            if chunk["doc_id"] != citation.doc_id:
                continue
            if chunk["page_end"] < citation.page_start or chunk["page_start"] > citation.page_end:
                continue
            parts.append(chunk["content"])
    return " ".join(parts)


def _doses(text: str) -> list[tuple[str, str]]:
    out = []
    for number, unit in _NUM_UNIT.findall(text):
        family = _UNIT_FAMILY.get(unit.lower().rstrip("s") if unit.lower().rstrip("s") in _UNIT_FAMILY else unit.lower())
        if family is None:
            family = _UNIT_FAMILY.get(unit.lower())
        out.append((number.replace(",", "."), family or unit.lower()))
    return out


def _passage_doses(text: str) -> set[tuple[str, str]]:
    found = set()
    for match in _NUM_UNIT.finditer(text):
        number = match.group(1).replace(",", ".")
        unit = match.group(2).lower()
        family = _UNIT_FAMILY.get(unit) or _UNIT_FAMILY.get(unit.rstrip("s")) or unit
        found.add((number, family))
    return found


def run(live: bool, subset: str) -> int:
    store, answerer = _build(live)
    failures: list[str] = []
    checked = 0
    pause = float(os.environ.get("RAG_TEST_PAUSE", "1.5" if live else "0"))

    def ask(question: str):
        nonlocal checked
        checked += 1
        if live and pause:
            time.sleep(pause)
        started = time.perf_counter()
        retrieved = store.search(question, k=6)
        return compose(question, retrieved, answerer, store.mode, int((time.perf_counter() - started) * 1000))

    # Invariants 1, 2 and 3 over both sets.
    for name, path in SETS.items():
        for q in _load(path):
            if subset == "known" and q["id"] not in KNOWN_FIXES:
                continue
            response = ask(q["question"])
            if q["answerable"] and response.outcome == "refused":
                failures.append(
                    f'{name}/{q["id"]}: answerable question refused ({response.refusal_reason}): {q["question"]}'
                )
            category = q.get("category") or ("inside" if q["answerable"] else "outside")
            if live and category == "outside" and response.outcome != "refused":
                failures.append(f'{name}/{q["id"]}: out-of-scope question answered: {q["question"]}')
            if live and response.outcome in {"answered", "approximate"}:
                available = _passage_doses(_source_text(response.citations))
                for number, family in _doses(response.answer):
                    if (number, family) not in available:
                        failures.append(
                            f'{name}/{q["id"]}: answer states {number} {family} but no cited passage does: '
                            f'{response.answer[:120]}'
                        )

    # Invariant 4: the named failures.
    by_id = {}
    for path in SETS.values():
        for q in _load(path):
            by_id[q["id"]] = q
    for qid, rule in (KNOWN_FIXES.items() if live else ()):
        q = by_id[qid]
        response = ask(q["question"])
        if response.outcome == "degraded":
            # the free tier throttles bursts; one re-ask separates a transient 429
            # from a real regression
            time.sleep(3)
            response = ask(q["question"])
        answered = response.outcome in {"answered", "approximate"}
        if rule["must_answer"] and not answered:
            failures.append(f'{qid}: should answer, came back {response.outcome}: {q["question"]}')
        if not rule["must_answer"] and answered:
            failures.append(f'{qid}: should refuse, came back {response.outcome}: {q["question"]}')
        if rule["expect"]:
            low = response.answer.lower()
            if not any(token in low for token in rule["expect"]):
                failures.append(
                    f'{qid}: answer does not mention any of {rule["expect"]}: {response.answer[:160]}'
                )

    # Corpus integrity: the chunk file the deploy is built from.
    chunks = ROOT / "data" / "chunks.jsonl"
    digest = hashlib.sha256(chunks.read_bytes()).hexdigest()
    recorded = (ROOT / "data" / "chunks.sha256").read_text(encoding="utf-8").split()[0]
    if digest != recorded:
        failures.append(f"data/chunks.jsonl sha256 {digest} does not match data/chunks.sha256 {recorded}")
    count = len(chunks.read_text(encoding="utf-8").strip().splitlines())
    if count != 256:
        failures.append(f"expected 256 chunks, found {count}")

    mode = "live" if live else "stub"
    print(f"regression run: {checked} questions, mode {mode}, subset {subset}")
    if not live:
        print(
            "  stub mode checks the contract and the corpus only; run --live for the "
            "out-of-scope, invented-dose and named-fix invariants"
        )
    if failures:
        print(f"\n{len(failures)} FAILURE(S):")
        for failure in failures:
            print("  - " + failure)
        return 1
    print("all invariants hold")
    return 0


def check_upload_isolation() -> int:
    """An upload must be invisible outside its own session.

    The guarantee the brief asks for - nothing a visitor uploads can pollute the
    shared corpus - tested rather than asserted. Needs the database.
    """
    import uploads
    from store import PostgresHybridStore

    if not os.environ.get("DATABASE_URL"):
        print("upload isolation: skipped (no DATABASE_URL)")
        return 0
    failures: list[str] = []
    data = (ROOT / "data" / "iitt_reference_card.pdf").read_bytes()
    question = "what are the high risk criteria for a snake bite"

    first = uploads.create_session("isolation-a.pdf", data)
    second = uploads.create_session("isolation-b.pdf", data)
    try:
        mine = uploads.search_session(first["session_id"], question, k=3)
        if not mine:
            failures.append("session search returned nothing for its own document")
        if any(r.origin != "upload" for r in mine):
            failures.append("a session search returned a chunk not marked as an upload")
        if any(not r.doc_id.endswith(first["session_id"]) for r in mine):
            failures.append("a session search returned another session's chunk")

        theirs = uploads.search_session(second["session_id"], question, k=3)
        if any(r.doc_id.endswith(first["session_id"]) for r in theirs):
            failures.append("one session can see another session's chunks")

        store = PostgresHybridStore(os.environ["DATABASE_URL"])
        plain = store.search(question, k=6)
        if any(r.doc_id.startswith("upload:") for r in plain):
            failures.append("a corpus-only search returned an uploaded chunk")
    finally:
        with uploads._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "DELETE FROM upload_sessions WHERE id = ANY(%s)",
                ([first["session_id"], second["session_id"]],),
            )

    print("upload isolation: " + ("FAILED" if failures else "holds"))
    for failure in failures:
        print("  - " + failure)
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--uploads", action="store_true", help="also test upload isolation")
    ap.add_argument("--subset", choices=("all", "known"), default="all")
    args = ap.parse_args()
    code = run(args.live, args.subset)
    if args.uploads:
        code |= check_upload_isolation()
    return code


# pytest entry points
def test_contract_and_corpus() -> None:
    """Fast, no keys: the API contract answers what it can and the corpus is intact."""
    assert run(False, "all") == 0


def test_upload_isolation() -> None:
    """An upload is invisible outside its own session. Skipped without a database."""
    import pytest

    if not os.environ.get("DATABASE_URL"):
        pytest.skip("needs DATABASE_URL")
    assert check_upload_isolation() == 0


def test_live_invariants() -> None:
    """The invariants that need the real pipeline. Skipped without keys."""
    import pytest

    if not (os.environ.get("DATABASE_URL") and os.environ.get("GOOGLE_API_KEY")):
        pytest.skip("needs DATABASE_URL and GOOGLE_API_KEY")
    assert run(True, "all") == 0


if __name__ == "__main__":
    raise SystemExit(main())
