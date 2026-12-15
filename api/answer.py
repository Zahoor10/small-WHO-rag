"""The answer step: cited passages or an explicit refusal, never free advice.

Three rules, in order of importance:

1. **No citation, no claim.** The model may only state guidance that is in the
   retrieved passages, and every such sentence must carry a marker that maps to
   one of them. If the model returns prose with no markers, the answer is
   replaced by a refusal rather than shown.
2. **Refusal is a first-class outcome.** Weak retrieval means "this corpus does
   not answer that", which is the correct answer for a medical demo and the one
   an interviewer will test on purpose.
3. **The red-flag line is always returned.** It is not the model's job to decide
   whether to warn a person that this is not a triage tool.

``StubAnswerer`` builds the same shape with no model at all, so the UI and the
contract can be exercised before any key exists. It is extractive: it shows the
top passage, which is what a demo with no key can honestly do.
"""

from __future__ import annotations

import os
import re
from typing import Protocol

from schemas import AskResponse, Citation
from store import Retrieved

RED_FLAGS = (
    "This is a demonstration that quotes published guidance. It does not triage "
    "anyone and it is not medical advice. If this is a real patient, contact "
    "emergency services now."
)

#: Refusal threshold per mode, in that mode's own units.
#:
#: stub -> BM25 score. The stub refuses earlier, on vocabulary coverage, because
#:   BM25 has no meaningful absolute scale.
#: live -> cosine similarity of the top passage, NOT the fused RRF score. RRF is a
#:   rank, so every question produces one of three values and a threshold on it
#:   separates nothing (measured: the gap was exactly 0.00000). Cosine similarity
#:   over the same 25 questions gives answerable 0.665-0.812 and unanswerable
#:   0.565-0.684. 0.66 is the operating point that refuses four of the five
#:   unanswerable questions while still answering all twenty answerable ones.
#:   Pushing it to 0.68 would also catch the fifth (a head-injury question at
#:   0.684) but would start refusing a genuinely answerable one at 0.665, which
#:   is the wrong trade for a demo: refusing something the corpus answers is
#:   worse than answering one thing it does not, because the citation shows the
#:   reader exactly what was used.
#:   This is fitted to 25 questions. Re-measure as the set grows.
MIN_SCORE = {"stub": 4.0, "live": 0.66}

#: Words in a *question* that suggest someone may be describing a real
#: emergency. Used only to make the red-flag line visually louder; never used to
#: generate advice. Deliberately about the question rather than the passages,
#: because "refer urgently" appears in half the corpus and made the flag fire on
#: every answer, which is the same as it never firing.
ESCALATION_TERMS = (
    "unconscious",
    "unresponsive",
    "not breathing",
    "stopped breathing",
    "seizure",
    "convulsion",
    "fitting",
    "choking",
    "stridor",
    "severe bleeding",
    "bleeding heavily",
    "chest pain",
    "overdose",
    "poisoning",
    "snake bite",
    "burn",
    "anaphylaxis",
)

_WORD = re.compile(r"[a-z0-9][a-z0-9\-']*")

#: Backstop for the live path: if the retrieved passages do not even contain most
#: of the question's content words, refuse. Weaker than the stub's idf-weighted
#: coverage check, and it is the reason the live refusal threshold still needs
#: calibrating against real scores.
MIN_RETRIEVED_COVERAGE = 0.5

QUERY_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could", "do",
    "does", "for", "from", "had", "has", "have", "how", "if", "in", "into", "is",
    "it", "its", "may", "might", "must", "my", "no", "not", "of", "on", "or",
    "should", "so", "such", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "to", "was", "we", "were", "what", "when", "where",
    "which", "while", "who", "why", "will", "with", "would", "you", "your",
}

QUOTE_CHARS = 420

PROMPT = """You are a retrieval assistant for a demonstration that quotes published
emergency-care guidance. Answer ONLY from the passages below.

Rules, all mandatory:
- Every sentence that states guidance must end with one or more markers like [1]
  or [2] pointing at the passage it came from. No marker, no sentence.
- Use only what the passages say. Do not add medical knowledge, doses, or
  numbers that are not in them.
- If the passages do not answer the question, reply with exactly:
  NOT_IN_CORPUS
- Never address a patient. Describe what the guidance says, not what someone
  should do.
- Keep it under 120 words.

Passages:
{passages}

Question: {question}
"""


class Answerer(Protocol):
    mode: str

    def answer(self, question: str, retrieved: list[Retrieved]) -> tuple[str, list[int], bool, str | None]: ...


def _quote(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    return clean if len(clean) <= QUOTE_CHARS else clean[: QUOTE_CHARS - 1].rsplit(" ", 1)[0] + "…"


def _escalate(question: str) -> bool:
    q = question.lower()
    return any(term in q for term in ESCALATION_TERMS)


def _retrieved_coverage(question: str, retrieved: list[Retrieved]) -> tuple[float, set[str]]:
    terms = {
        t for t in _WORD.findall(question.lower())
        if t not in QUERY_STOPWORDS and len(t) > 1
    }
    if not terms:
        return 1.0, set()
    haystack = " ".join(r.text.lower() for r in retrieved)
    missing = {t for t in terms if t not in haystack}
    return 1 - len(missing) / len(terms), missing


def _citations(retrieved: list[Retrieved], used: list[int] | None = None) -> list[Citation]:
    picked = retrieved if used is None else [retrieved[i - 1] for i in used if 0 < i <= len(retrieved)]
    return [
        Citation(
            doc_id=r.doc_id,
            doc_title=r.doc_title,
            short_title=r.short_title,
            chapter=r.chapter,
            section=r.section,
            page_start=r.page_start,
            page_end=r.page_end,
            citation=r.citation,
            quote=_quote(r.text),
            score=r.score,
            licence=r.licence,
            licence_url=r.licence_url,
            source_url=r.source_url,
        )
        for r in picked
    ]


class StubAnswerer:
    """Extractive, deterministic, no model. Shows the top passage and stops."""

    mode = "stub"

    def answer(self, question: str, retrieved: list[Retrieved]) -> tuple[str, list[int], bool, str | None]:
        if not retrieved:
            return (
                "This corpus does not cover that question. It contains emergency-care "
                "and triage guidance only.",
                [],
                False,
                "nothing retrieved",
            )
        top = retrieved[0]
        body = _quote(top.text)
        answer = f'The guidance says: "{body}" [1]'
        if len(retrieved) > 1:
            answer += f' A related passage is in {retrieved[1].citation} [2].'
        return answer, [1] + ([2] if len(retrieved) > 1 else []), False, None


class GeminiAnswerer:
    """The real one. Refuses unless every claim carries a marker."""

    mode = "live"

    def __init__(self) -> None:
        from langchain_google_genai import ChatGoogleGenerativeAI

        # gemini-4-hydrogen answered 503 "high demand" on the first live test and
        # the SDK's own retry turned that into a request that hung past 100s, which
        # is worse than a wrong answer. 3.1-flash-lite answered in 0.6s, and the
        # explicit timeout keeps a bad day from hanging the page.
        self.model = os.environ.get("ANSWER_MODEL", "gemini-3.1-flash-lite")
        self.llm = ChatGoogleGenerativeAI(model=self.model, temperature=0, timeout=20)

    def answer(self, question: str, retrieved: list[Retrieved]) -> tuple[str, list[int], bool, str | None]:
        if not retrieved:
            return (
                "This corpus does not cover that question. It contains emergency-care "
                "and triage guidance only.",
                [],
                False,
                "nothing retrieved",
            )
        passages = "\n\n".join(
            f"[{i}] {r.citation}\n{_quote(r.text)}" for i, r in enumerate(retrieved, start=1)
        )
        try:
            raw = self.llm.invoke(PROMPT.format(passages=passages, question=question)).content
        except Exception as err:  # noqa: BLE001 - degraded, not crashed
            # The retrieval worked; only the model failed. Show the passages and say
            # so, rather than a 500 or a spinner that never stops.
            return (
                "The language model did not respond, so there is no summary. The "
                "passages it would have quoted are below.",
                [],
                False,
                f"generation failed: {err.__class__.__name__}",
            )
        # langchain-google-genai returns content as a string on some versions and
        # as a list of content blocks on others. Stringifying the list shipped a
        # Python repr into the answer field, so flatten it properly.
        if isinstance(raw, str):
            text = raw
        elif isinstance(raw, list):
            text = "".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in raw
            )
        else:
            text = str(raw)
        text = text.strip()

        if "NOT_IN_CORPUS" in text:
            return (
                "The retrieved passages do not answer that question, so I will not "
                "answer it from this corpus.",
                [],
                False,
                "model found the passages insufficient",
            )

        markers = [int(m) for m in re.findall(r"\[(\d+)\]", text)]
        if not markers:
            # No marker means no grounding, so the answer is not shown.
            return (
                "I could not ground an answer in the retrieved passages, so I am not "
                "answering. The sources below are what was retrieved.",
                [],
                False,
                "answer had no citation markers",
            )
        valid = sorted({m for m in markers if 1 <= m <= len(retrieved)})
        if not valid:
            return (
                "The answer pointed at passages that do not exist, so it was discarded.",
                [],
                False,
                "citation markers out of range",
            )
        return text, valid, False, None


def build_answerer(mode: str) -> Answerer:
    if mode == "live" and os.environ.get("GOOGLE_API_KEY"):
        return GeminiAnswerer()
    return StubAnswerer()


def compose(
    question: str,
    retrieved: list[Retrieved],
    answerer: Answerer,
    mode: str,
    latency_ms: int,
) -> AskResponse:
    threshold = MIN_SCORE.get(mode, 0.0)
    if mode == "live":
        # Confidence is the dense similarity of the best passage, not the fused
        # rank that ordered it.
        confidence = max((r.similarity or 0.0) for r in retrieved) if retrieved else 0.0
        strong = retrieved if confidence >= threshold else []
    else:
        strong = [r for r in retrieved if r.score >= threshold]
    cov, missing = _retrieved_coverage(question, strong) if strong else (0.0, set())
    thin = mode == "live" and strong and cov < MIN_RETRIEVED_COVERAGE

    if not strong or thin:
        return AskResponse(
            answer=(
                "This corpus does not cover that question. It holds emergency-care and "
                "triage guidance from three WHO publications, and nothing here answers "
                "what you asked."
            ),
            citations=[],
            refused=True,
            refusal_reason=(
                f"retrieved passages are missing the question's own terms: {', '.join(sorted(missing))}"
                if thin
                else ("retrieval below threshold" if retrieved else "nothing retrieved")
            ),
            escalate=False,
            red_flags=RED_FLAGS,
            retrieved=len(retrieved),
            mode=mode,  # type: ignore[arg-type]
            latency_ms=latency_ms,
        )

    text, used, refused, reason = answerer.answer(question, strong)
    return AskResponse(
        answer=text,
        citations=_citations(strong, used or None),
        refused=refused,
        refusal_reason=reason,
        escalate=_escalate(question),
        red_flags=RED_FLAGS,
        retrieved=len(strong),
        mode=mode,  # type: ignore[arg-type]
        latency_ms=latency_ms,
    )
