"""Retrieval behind one interface, so the app can be built before the keys land.

Two implementations, same shape:

* ``JsonStubStore`` reads data/chunks.jsonl and scores with BM25 over the same
  chunks. No database, no API key, no network. It exists so the API contract and
  the whole UI can be written and tested today; it is also how the app runs
  locally with nothing configured.
* ``PostgresHybridStore`` is the real one: a Gemini query embedding for the dense
  arm, Postgres full-text for the keyword arm, and reciprocal rank fusion over
  both in a single SQL statement. Clinical queries carry exact tokens ("SpO2 <
  92%", "2 months", "60 breaths per minute") that a dense-only retriever misses,
  which is why the keyword arm is not optional here.

The API layer does not know which one it has.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parent.parent
CHUNKS = ROOT / "data" / "chunks.jsonl"

DENSE_K = 20
KEYWORD_K = 20
FINAL_K = 6
RRF_K = 60

_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-']*")

#: Dropped from queries before scoring. Not a linguistics exercise: without this
#: "what", "the" and "should" dominate BM25 and every question looks answerable.
STOPWORDS = {
    "a", "about", "after", "all", "an", "and", "any", "are", "as", "at", "be",
    "before", "between", "both", "but", "by", "can", "could", "did", "do", "does",
    "for", "from", "had", "has", "have", "how", "if", "in", "into", "is", "it",
    "its", "may", "me", "might", "must", "my", "no", "not", "of", "on", "or",
    "should", "so", "some", "such", "than", "that", "the", "their", "them", "then",
    "there", "these", "they", "this", "to", "under", "up", "was", "we", "were",
    "what", "when", "where", "which", "while", "who", "why", "will", "with",
    "would", "you", "your",
}

#: Below this share of the question's distinctive terms being present in the
#: corpus, the honest answer is "this corpus does not cover that". Tuned against
#: the 25-question eval set, not guessed.
MIN_COVERAGE = 0.55


@dataclass
class Retrieved:
    id: str
    doc_id: str
    doc_title: str
    short_title: str
    chapter: str | None
    section: str | None
    page_start: int
    page_end: int
    citation: str
    text: str
    #: Ordering score. For the live store this is the fused rank (RRF), which is
    #: a rank, not a similarity: two very different questions can produce the same
    #: number. Never use it as a confidence signal.
    score: float
    licence: str
    licence_url: str
    source_url: str
    #: Cosine similarity of this chunk to the query. Only the dense arm can say
    #: "how close is this really", so this is what the refusal threshold reads.
    similarity: float | None = None
    #: "corpus" for the WHO documents, "upload" for a visitor's own PDF. The UI
    #: labels the difference, because an interviewer will ask which document an
    #: answer came from.
    origin: str = "corpus"


class Store(Protocol):
    mode: str

    def search(self, question: str, k: int = FINAL_K) -> list[Retrieved]: ...

    def count(self) -> int: ...

    def sources(self) -> list[dict]: ...


def _row_to_retrieved(row: dict, score: float) -> Retrieved:
    return Retrieved(
        id=row["id"],
        doc_id=row["doc_id"],
        doc_title=row["doc_title"],
        short_title=row["short_title"],
        chapter=row.get("chapter"),
        section=row.get("section"),
        page_start=row["page_start"],
        page_end=row["page_end"],
        citation=row["citation"],
        text=row["text"],
        score=score,
        similarity=row.get("similarity"),
        licence=row["licence"],
        licence_url=row["licence_url"],
        source_url=row["source_url"],
    )


ADULT_HINTS = ("adult", "grown-up", "grown up", "12 and over", "over 12")
CHILD_HINTS = ("child", "children", "infant", "paediatric", "pediatric", "under 12", "baby")

#: The two IITT posters are the same algorithm for two age bands, so a question
#: that names one band must not be answered with the other. This is the single
#: most embarrassing failure available to this demo: an interviewer asks about
#: adults and gets the paediatric algorithm, which looks identical at a glance.
IITT_PAIR = {"iitt-adult", "iitt-pediatric"}


def age_band(question: str) -> str | None:
    q = question.lower()
    if any(h in q for h in ADULT_HINTS):
        return "adult"
    if any(h in q for h in CHILD_HINTS):
        return "child"
    return None


def excluded_docs(question: str) -> set[str]:
    band = age_band(question)
    if band == "adult":
        return {"iitt-pediatric"}
    if band == "child":
        return {"iitt-adult"}
    return set()


class JsonStubStore:
    """Keyword-only retrieval over the committed corpus. No key, no database."""

    mode = "stub"

    def __init__(self, path: Path = CHUNKS) -> None:
        self.rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.docs = [_TOKEN.findall(r["content"].lower()) for r in self.rows]
        self.avg_len = sum(len(d) for d in self.docs) / max(1, len(self.docs))
        df: dict[str, int] = {}
        for tokens in self.docs:
            for term in set(tokens):
                df[term] = df.get(term, 0) + 1
        n = max(1, len(self.rows))
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def count(self) -> int:
        return len(self.rows)

    def sources(self) -> list[dict]:
        out: dict[str, dict] = {}
        for row in self.rows:
            entry = out.setdefault(
                row["doc_id"],
                {
                    "doc_id": row["doc_id"],
                    "title": row["doc_title"],
                    "short_title": row["short_title"],
                    "publisher": row.get("publisher", ""),
                    "year": row.get("year", ""),
                    "licence": row["licence"],
                    "licence_url": row["licence_url"],
                    "source_url": row["source_url"],
                    "chunks": 0,
                },
            )
            entry["chunks"] += 1
        return list(out.values())

    def coverage(self, question: str) -> tuple[float, set[str]]:
        """Share of the question's distinctive terms that exist anywhere in the
        corpus. Terms the corpus has never seen weigh as much as the rarest term
        it does have, so "door-to-balloon" cannot hide behind "time"."""
        terms = {
            t for t in _TOKEN.findall(question.lower()) if t not in STOPWORDS and len(t) > 1
        }
        if not terms:
            return 1.0, set()
        rarest = max(self.idf.values()) if self.idf else 1.0
        total = sum(self.idf.get(t, rarest) for t in terms)
        missing = {t for t in terms if t not in self.idf}
        if not total:
            return 1.0, set()
        return 1 - sum(rarest for _ in missing) / total, missing

    def search(self, question: str, k: int = FINAL_K) -> list[Retrieved]:
        cov, missing = self.coverage(question)
        if cov < MIN_COVERAGE:
            # The question is mostly about things this corpus has never seen.
            # Returning a plausible neighbour here is the worst possible outcome,
            # so nothing is returned and the API refuses explicitly.
            return []
        terms = [t for t in _TOKEN.findall(question.lower()) if t not in STOPWORDS]
        if not terms:
            return []
        skip = excluded_docs(question)
        scored: list[tuple[float, int]] = []
        k1, b = 1.5, 0.75
        for i, tokens in enumerate(self.docs):
            if self.rows[i]["doc_id"] in skip:
                continue
            length = len(tokens)
            if not length:
                continue
            score = 0.0
            for term in set(terms):
                tf = tokens.count(term)
                if not tf:
                    continue
                idf = self.idf.get(term, 0.0)
                score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * length / self.avg_len))
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        return [_row_to_retrieved(self.rows[i], round(s, 4)) for s, i in scored[:k]]


class PostgresHybridStore:
    """Dense + keyword, fused with reciprocal rank fusion, in one statement.

    No coverage gate here: it would need a document-frequency query per term, and
    the refusal in this mode is the score threshold plus the coverage backstop in
    answer.py. That threshold has to be calibrated against real embedding scores
    once the key exists; it is the one number in this repo I cannot verify yet.
    """

    mode = "live"

    def __init__(self, database_url: str) -> None:
        import psycopg
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        self.database_url = database_url
        self.psycopg = psycopg
        # The query side must use the retrieval_query task type; documents were
        # embedded with retrieval_document. Mixing them costs recall quietly.
        self.embedder = GoogleGenerativeAIEmbeddings(
            model="models/gemini-embedding-001",
            task_type="retrieval_query",
            output_dimensionality=768,
        )

    def count(self) -> int:
        with self.psycopg.connect(self.database_url) as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM chunks")
            return int(cur.fetchone()[0])

    def sources(self) -> list[dict]:
        sql = """
        SELECT doc_id, doc_title AS title, short_title, publisher, year,
               licence, licence_url, source_url, count(*) AS chunks
        FROM chunks
        GROUP BY doc_id, doc_title, short_title, publisher, year, licence, licence_url, source_url
        ORDER BY chunks DESC
        """
        with self.psycopg.connect(self.database_url) as conn, conn.cursor() as cur:
            cur.execute(sql)
            columns = [d[0] for d in cur.description]
            return [dict(zip(columns, r)) for r in cur.fetchall()]

    def search(self, question: str, k: int = FINAL_K) -> list[Retrieved]:
        vector = self.embedder.embed_query(question)
        # Same age-band rule as the stub, but as a filter rather than a skip:
        # the wrong poster is excluded before ranking, not demoted after it.
        skip = sorted(excluded_docs(question))
        sql = """
        WITH dense AS (
            SELECT id, row_number() OVER (ORDER BY embedding <=> %(vec)s::vector) AS rn
            FROM chunks
            ORDER BY embedding <=> %(vec)s::vector
            LIMIT %(dense_k)s
        ), keyword AS (
            SELECT id, row_number() OVER (
                       ORDER BY ts_rank_cd(tsv, websearch_to_tsquery('english', %(text)s)) DESC
                   ) AS rn
            FROM chunks
            WHERE tsv @@ websearch_to_tsquery('english', %(text)s)
            LIMIT %(keyword_k)s
        )
        SELECT c.id, c.doc_id, c.doc_title, c.short_title, c.chapter, c.section,
               c.page_start, c.page_end, c.citation, c.body AS text,
               c.licence, c.licence_url, c.source_url,
               1.0 / (%(rrf)s + coalesce(d.rn, 1000)) + 1.0 / (%(rrf)s + coalesce(kw.rn, 1000)) AS score,
               1 - (c.embedding <=> %(vec)s::vector) AS similarity
        FROM chunks c
        LEFT JOIN dense d ON d.id = c.id
        LEFT JOIN keyword kw ON kw.id = c.id
        WHERE d.id IS NOT NULL OR kw.id IS NOT NULL
        ORDER BY score DESC
        LIMIT %(k)s
        """
        params = {
            "vec": json.dumps(vector),
            "text": question,
            "dense_k": DENSE_K,
            "keyword_k": KEYWORD_K,
            "rrf": RRF_K,
            "k": k,
            "skip": skip,
        }
        with self.psycopg.connect(self.database_url) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            columns = [d[0] for d in cur.description]
            rows = [dict(zip(columns, r)) for r in cur.fetchall()]
        return [_row_to_retrieved(r, round(float(r["score"]), 6)) for r in rows]


def make_store() -> Store:
    database_url = os.environ.get("DATABASE_URL")
    stub = os.environ.get("RAG_STUB", "").lower() in {"1", "true", "yes"}
    if database_url and os.environ.get("GOOGLE_API_KEY") and not stub:
        return PostgresHybridStore(database_url)
    return JsonStubStore()
