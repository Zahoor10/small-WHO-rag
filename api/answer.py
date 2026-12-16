"""The answer step: cited passages or an explicit refusal, never free advice.

Three rules, in order of importance:

1. **No citation, no claim.** The model may only state guidance that is in the
   retrieved passages, and every such sentence should carry a marker that maps to
   one of them. When the model returns prose with no markers the answer is kept
   but marked ``approximate`` and every retrieved passage is attached, so the
   reader can check it in one click. Deleting a correct answer over a missing
   bracket was costing more than it bought (measured on the stranger set: two of
   the five wrong refusals).
2. **Refusal is a first-class outcome.** Weak retrieval means "this corpus does
   not answer that", which is the correct answer for a medical demo and the one
   an interviewer will test on purpose. The gate is the retrieval score plus a
   synonym-aware vocabulary check, and the model's own NOT_IN_CORPUS only counts
   after one guarded retry.
3. **The red-flag line is always returned.** It is not the model's job to decide
   whether to warn a person that this is not a triage tool.

``StubAnswerer`` builds the same shape with no model at all, so the UI and the
contract can be exercised before any key exists. It is extractive: it shows the
top passage, which is what a demo with no key can honestly do.
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Protocol

from schemas import AskResponse, Citation, Outcome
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
#:   separates nothing (measured: the gap was exactly 0.00000). Re-fitted on the
#:   25-question set plus the 30-question stranger set; see eval/calibrate.py and
#:   the table in docs/limits-of-the-refusal.md.
MIN_SCORE = {"stub": 4.0, "live": 0.62}

#: Above this similarity the corpus plainly covers the question, so a model
#: refusal gets one guarded retry. Below it the answer is in the grey band where
#: answerable and out-of-scope questions overlap (measured: lowest answerable
#: 0.6408, highest out-of-scope 0.6885), and there the model's refusal stands:
#: retrying in that band is how an out-of-scope question turns into a plausible
#: answer. See eval/calibrate.py.
RETRY_MIN_SCORE = 0.69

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

#: Backstop for the live path: if the retrieved passages do not contain the
#: question's own vocabulary, refuse. Synonym-aware, because the corpus says
#: "young infant" where a visitor says "newborn", and "refer urgently" where they
#: say "referred". Before the synonyms this gate refused a question IMCI answers
#: outright.
MIN_RETRIEVED_COVERAGE = 0.5

#: The SDK refuses a deadline under 10s ("Manually set deadline 8s is too short.
#: Minimum allowed deadline is 10s"), so this is its floor, not our cap. The cap
#: that binds is GENERATION_BUDGET_S, enforced by a wall-clock join: a call that
#: overruns is abandoned and the passages are shown instead.
ANSWER_TIMEOUT_S = float(os.environ.get("ANSWER_TIMEOUT_S", "10"))

#: Total time allowed for generation, including the guarded retry. Measured on
#: the stranger set: normal answers land in 1-7s, and one question took 29.4s
#: (the SDK's own retry). A degraded answer in 8s beats a good one in 29 when
#: someone is watching.
GENERATION_BUDGET_S = float(os.environ.get("GENERATION_BUDGET_S", "8"))

QUERY_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could", "do",
    "does", "for", "from", "had", "has", "have", "how", "if", "in", "into", "is",
    "it", "its", "may", "might", "must", "my", "no", "not", "of", "on", "or",
    "should", "so", "such", "than", "that", "the", "their", "them", "then", "there",
    "these", "they", "this", "to", "was", "we", "were", "what", "when", "where",
    "which", "while", "who", "why", "will", "with", "would", "you", "your",
    # question scaffolding a visitor types that carries no clinical content
    "tell", "give", "know", "want", "need", "please", "someone", "patient",
    "there", "about", "much", "many", "does", "did", "think",
}

#: The corpus's vocabulary for what a visitor types. Only used to decide whether
#: retrieval is on-topic and whether a refusal deserves a second look. Never used
#: to rewrite the question the model sees.
SYNONYMS = {
    "newborn": "infant", "newborns": "infant", "neonate": "infant",
    "neonates": "infant", "baby": "infant", "babies": "infant",
    "infant": "infant", "infants": "infant",
    "referred": "refer", "referral": "refer", "referrals": "refer", "refer": "refer",
    "kid": "child", "kids": "child", "children": "child", "child": "child",
    "paediatric": "child", "pediatric": "child", "paediatrics": "child",
    "dosage": "dose", "doses": "dose", "dose": "dose", "dosing": "dose",
    "breathing": "breathe", "breathe": "breathe", "breath": "breathe",
    "breaths": "breathe",
    "seizure": "convulsion", "seizures": "convulsion", "convulsion": "convulsion",
    "convulsions": "convulsion", "fitting": "convulsion", "fits": "convulsion",
    "unconscious": "unresponsive", "unresponsive": "unresponsive",
    "unconsciousness": "unresponsive",
    "burns": "burn", "burned": "burn", "burnt": "burn", "burn": "burn",
    "fluids": "fluid", "fluid": "fluid",
    "pregnant": "pregnancy", "pregnancy": "pregnancy",
    "choking": "choke", "choked": "choke", "choke": "choke",
    "bleeding": "bleed", "bleeds": "bleed", "bleed": "bleed",
    "injured": "injury", "injuries": "injury", "injury": "injury",
    "fractures": "fracture", "fracture": "fracture", "broken": "fracture",
    "vitals": "vital", "vital": "vital",
    "shocked": "shock", "shock": "shock",
    "recovery": "recovery",
    "triaged": "triage", "triage": "triage",
    "airways": "airway", "airway": "airway",
    "wound": "wound", "wounds": "wound",
    "bites": "bite", "bitten": "bite", "bite": "bite",
}

#: What a citation shows on screen.
QUOTE_CHARS = 420

#: What the model sees of each passage. This used to be QUOTE_CHARS, which cut
#: long chunks at 420 characters: the paracetamol children's dose sits past that
#: point in the medication table on BEC p.236, so the model was asked a dosing
#: question with the dose cut off and answered NOT_IN_CORPUS twice. Display and
#: prompt budgets are now separate.
PASSAGE_CHARS = 1400

#: How much of the best passage to quote back on the guarded retry.
RETRY_QUOTE_CHARS = 700

PROMPT = """You are a retrieval assistant for a demonstration that quotes published
emergency-care guidance. Answer ONLY from the passages below.

Rules, all mandatory:
- Every sentence that states guidance must end with one or more markers like [1]
  or [2] pointing at the passage it came from.
- Use only what the passages say. Do not add medical knowledge, doses, or
  numbers that are not in them.
- If a passage answers part of the question, answer with that part and cite it.
  Reply with exactly NOT_IN_CORPUS only when none of the passages addresses the
  question at all. A partial answer is better than a refusal.
- If a passage enumerates items (a bulleted list, or lettered items such as
  A=, V=, P=), name every item in that enumeration.
- Never address a patient. Describe what the guidance says, not what someone
  should do.
- Keep it under 160 words.

Vocabulary note, not guidance: the interagency triage posters in these passages do
not print the words red, yellow or green. The three levels people usually call
red, yellow and green are the poster's own three dispositions - RED CRITERIA lead
to "move to high acuity resuscitation immediately", YELLOW CRITERIA lead to "move
to clinical treatment area", and a patient meeting neither goes to "move to low
acuity area or waiting area". When a question uses the colour words, answer with
the poster's printed wording for those dispositions and cite the poster.

Passages:
{passages}

Question: {question}
"""

#: Used once, when the model refused while a passage plainly overlaps the
#: question. Quoting the passage back is what fixes the paracetamol case: the
#: dosing line was in passage [1] and the model still said NOT_IN_CORPUS.
RETRY_PROMPT = """You are a retrieval assistant for a demonstration that quotes
published emergency-care guidance. A previous attempt said the passages do not
answer the question. Look again at passage [1] before deciding.

Passage [1] is {citation}:
"{passage}"

Question: {question}

Rules, all mandatory:
- If passage [1], or any passage below, gives any part of the answer, answer with
  that part and end every sentence with a marker like [1] or [2].
- Only if nothing in the passages addresses the question, reply with exactly
  NOT_IN_CORPUS.
- Use only what the passages say. Do not add doses or numbers that are not in
  them.
- Never address a patient. Describe what the guidance says.
- Keep it under 160 words.

Vocabulary note, not guidance: the interagency triage posters in these passages do
not print the words red, yellow or green. The three levels people usually call
red, yellow and green are the poster's own three dispositions - RED CRITERIA lead
to "move to high acuity resuscitation immediately", YELLOW CRITERIA lead to "move
to clinical treatment area", and a patient meeting neither goes to "move to low
acuity area or waiting area". When a question uses the colour words, answer with
the poster's printed wording for those dispositions and cite the poster.

Passages:
{passages}
"""

#: Lettered enumerations, e.g. "• A= Alert." in the AVPU passage.
_ENUM_ITEM = re.compile(r"^[\u2022\u00b7\-\*]\s*([A-Z])\s*=\s*([A-Za-z][A-Za-z \-]{1,40})", re.M)
#: Markers as the model actually writes them: "[1]", "[1, 5]", "[2,4]".
_MARKER = re.compile(r"\[([\d,\s]+)\]")


def _markers(text: str) -> list[int]:
    out: list[int] = []
    for group in _MARKER.findall(text):
        for part in group.replace(" ", "").split(","):
            if part.isdigit():
                out.append(int(part))
    return out


def _canon(word: str) -> str:
    """Map a word to the corpus's word for it, then crudely singularise."""
    if word in SYNONYMS:
        return SYNONYMS[word]
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > 4 and word.endswith(suffix):
            stem = word[: -len(suffix)]
            return SYNONYMS.get(stem, stem)
    return word


def _content_terms(question: str) -> set[str]:
    return {
        _canon(t)
        for t in _WORD.findall(question.lower())
        if t not in QUERY_STOPWORDS and len(t) > 1
    }


def _quote(text: str) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    return clean if len(clean) <= QUOTE_CHARS else clean[: QUOTE_CHARS - 1].rsplit(" ", 1)[0] + "…"


def _clip(text: str, chars: int) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    return clean if len(clean) <= chars else clean[: chars - 1].rsplit(" ", 1)[0] + "…"


def _window(text: str, question: str, chars: int) -> str:
    """A slice of the passage around the first question term it contains.

    Quoting the first 700 characters back at the model is not "quoting the
    passage": in a medication table the line that answers the question can sit
    well past that point.
    """
    clean = re.sub(r"\s+", " ", text).strip()
    if len(clean) <= chars:
        return clean
    terms = {t for t in _content_terms(question) if len(t) >= 4}
    lowered = clean.lower()
    start = None
    for term in terms:
        idx = lowered.find(term)
        if idx != -1 and (start is None or idx < start):
            start = idx
    if start is None:
        return _clip(clean, chars)
    lo = max(0, start - chars // 3)
    hi = min(len(clean), lo + chars)
    return ("…" if lo else "") + clean[lo:hi] + ("…" if hi < len(clean) else "")


def _escalate(question: str) -> bool:
    q = question.lower()
    return any(term in q for term in ESCALATION_TERMS)


def _retrieved_coverage(question: str, retrieved: list[Retrieved]) -> tuple[float, set[str]]:
    terms = _content_terms(question)
    if not terms:
        return 1.0, set()
    haystack = {_canon(t) for t in _WORD.findall(" ".join(r.text.lower() for r in retrieved))}
    missing = {t for t in terms if t not in haystack}
    return 1 - len(missing) / len(terms), missing


def _overlaps_question(question: str, passage: str) -> bool:
    """True when a distinctive word of the question is in the passage.

    Deliberately loose: it decides whether a refusal deserves one retry, not
    whether an answer is correct. The retry itself is still bound to the
    passages, and its answer is only accepted when it carries markers.
    """
    terms = {t for t in _content_terms(question) if len(t) >= 4}
    if not terms:
        return False
    words = {_canon(t) for t in _WORD.findall(passage.lower())}
    return bool(terms & words)


def _enumeration_items(passage: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for match in _ENUM_ITEM.finditer(passage):
        items.append((match.group(1), match.group(2).strip().split("\n")[0].strip()))
    return items


def _missing_enumeration_items(answer: str, passage: str) -> list[tuple[str, str]]:
    """Items of a lettered enumeration the answer never mentions."""
    items = _enumeration_items(passage)
    if len(items) < 3:
        return []
    low = answer.lower()
    missing = []
    for letter, label in items:
        head = label.split()[0].strip(",.;:").lower()
        if not head:
            continue
        if head not in low and f"{letter.lower()}=" not in low:
            missing.append((letter, label))
    return missing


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
            origin=r.origin,
        )
        for r in picked
    ]


Answer = tuple[str, list[int], Outcome, str | None, list[str]]


class Answerer(Protocol):
    mode: str

    def answer(self, question: str, retrieved: list[Retrieved]) -> Answer: ...


class StubAnswerer:
    """Extractive, deterministic, no model. Shows the top passage and stops."""

    mode = "stub"

    def answer(self, question: str, retrieved: list[Retrieved]) -> Answer:
        if not retrieved:
            return (
                "This corpus does not cover that question. It contains emergency-care "
                "and triage guidance only.",
                [],
                "refused",
                "nothing retrieved",
                [],
            )
        top = retrieved[0]
        body = _quote(top.text)
        answer = f'The guidance says: "{body}" [1]'
        if len(retrieved) > 1:
            answer += f' A related passage is in {retrieved[1].citation} [2].'
        return answer, [1] + ([2] if len(retrieved) > 1 else []), "answered", None, []


#: Generation runs in a worker thread so the request can be cut at the wall-clock
#: budget no matter what the SDK does with its own retries.
_EXECUTOR = ThreadPoolExecutor(max_workers=4)


def _flatten(raw: Any) -> str:
    # langchain-google-genai returns content as a string on some versions and as
    # a list of content blocks on others. Stringifying the list shipped a Python
    # repr into the answer field, so flatten it properly.
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, list):
        return "".join(
            block.get("text", "") if isinstance(block, dict) else str(block)
            for block in raw
        ).strip()
    return str(raw).strip()


class GeminiAnswerer:
    """The real one. Refuses only when the corpus really is silent."""

    mode = "live"

    def __init__(self) -> None:
        from langchain_google_genai import ChatGoogleGenerativeAI

        # gemini-4-hydrogen answered 503 "high demand" on the first live test and
        # the SDK's own retry turned that into a request that hung past 100s, which
        # is worse than a wrong answer. 3.1-flash-lite answers in 0.6s normally.
        # max_retries=0 because the SDK's retry is what turned one slow call into
        # 29 seconds in front of a visitor.
        self.model = os.environ.get("ANSWER_MODEL", "gemini-3.1-flash-lite")
        self.llm = ChatGoogleGenerativeAI(
            model=self.model,
            temperature=0,
            timeout=ANSWER_TIMEOUT_S,
            max_retries=0,
        )

    def _invoke(self, prompt: str) -> Any:
        return self.llm.invoke(prompt).content

    def _call(self, prompt: str, deadline: float) -> str | None:
        """One model call, cut at the wall-clock deadline.

        Returns None on timeout, on any model error, or when the budget is spent.
        One quick retry is allowed for a rate-limit answer (HTTP 429), because the
        free tier meters per minute and a retry a couple of seconds later usually
        lands; anything else degrades immediately.
        """
        budget = deadline - time.monotonic()
        if budget <= 1.0:
            return None
        future = _EXECUTOR.submit(self._invoke, prompt)
        try:
            return _flatten(future.result(timeout=budget))
        except FutureTimeout:
            return None
        except Exception as err:  # noqa: BLE001 - degraded, not crashed
            # One retry for any model error while the budget allows. The free tier
            # meters per minute, so a burst of questions gets a 429 that clears a
            # second later; the same is true of the occasional 500. Two attempts
            # inside the budget is enough, and the third case degrades to passages.
            if deadline - time.monotonic() < 4.0:
                return None
            throttled = "RESOURCE_EXHAUSTED" in str(err) or "429" in str(err)
            time.sleep(min(2.0 if throttled else 1.0, max(0.0, deadline - time.monotonic() - 3.0)))
            retry = _EXECUTOR.submit(self._invoke, prompt)
            try:
                return _flatten(retry.result(timeout=max(1.0, deadline - time.monotonic())))
            except Exception:  # noqa: BLE001
                return None

    def answer(self, question: str, retrieved: list[Retrieved]) -> Answer:
        if not retrieved:
            return (
                "This corpus does not cover that question. It contains emergency-care "
                "and triage guidance only.",
                [],
                "refused",
                "nothing retrieved",
                [],
            )
        started = time.monotonic()
        deadline = started + GENERATION_BUDGET_S
        passages = "\n\n".join(
            f"[{i}] {r.citation}\n{_clip(r.text, PASSAGE_CHARS)}"
            for i, r in enumerate(retrieved, start=1)
        )
        notes: list[str] = []

        text = self._call(PROMPT.format(passages=passages, question=question), deadline)
        if text is None:
            return (
                "The language model did not respond in time, so there is no summary. "
                "The passages it would have quoted are below.",
                [],
                "degraded",
                f"generation failed or exceeded {ANSWER_TIMEOUT_S:.0f}s",
                ["no summary: the model did not answer in time, the passages are shown instead"],
            )

        if "NOT_IN_CORPUS" in text:
            # One guarded retry: refuse only if the passages really are silent. The
            # guard asks a narrow question - does a distinctive word of the
            # question appear in the best passage - and the retry answer is only
            # accepted if it carries markers, so a weak passage cannot turn into
            # an ungrounded answer.
            best = retrieved[0]
            confident = max((r.similarity or 0.0) for r in retrieved) >= RETRY_MIN_SCORE
            if confident and _overlaps_question(question, best.text) and time.monotonic() < deadline:
                retry = self._call(
                    RETRY_PROMPT.format(
                        citation=best.citation,
                        passage=_window(best.text, question, RETRY_QUOTE_CHARS),
                        passages=passages,
                        question=question,
                    ),
                    deadline,
                )
                if retry and "NOT_IN_CORPUS" not in retry and _MARKER.search(retry):
                    text = retry
                    notes.append("answered on a second look at the closest passage")
            if "NOT_IN_CORPUS" in text or not _MARKER.search(text):
                return (
                    "The retrieved passages do not answer that question, so I will not "
                    "answer it from this corpus.",
                    [],
                    "refused",
                    "model found the passages insufficient",
                    notes,
                )

        markers = _markers(text)
        if not markers:
            # Keep the answer and show every passage it could have come from. The
            # sentence is marked approximate in the UI rather than deleted.
            return (
                text,
                [],
                "approximate",
                "answer had no citation markers",
                ["the summary carried no passage markers; the sources below are what it read"],
            )
        valid = sorted({m for m in markers if 1 <= m <= len(retrieved)})
        if not valid:
            return (
                text,
                [],
                "approximate",
                "citation markers out of range",
                ["the summary pointed at passages that do not exist; the sources below are what was retrieved"],
            )

        # Enumerations: if the best passage lists lettered items and the answer
        # skips some, ask once, then append the list rather than lose it.
        missing = _missing_enumeration_items(text, retrieved[0].text)
        if missing and time.monotonic() < deadline:
            listed = "; ".join(f"{letter}={label}" for letter, label in _enumeration_items(retrieved[0].text))
            retry = self._call(
                PROMPT.format(passages=passages, question=question)
                + f"\n\nPassage [1] enumerates: {listed}. Your answer must name every one of them.",
                deadline,
            )
            if retry and _MARKER.search(retry) and not _missing_enumeration_items(retry, retrieved[0].text):
                text = retry
                markers = _markers(text)
                valid = sorted({m for m in markers if 1 <= m <= len(retrieved)})
            else:
                still = _missing_enumeration_items(text, retrieved[0].text)
                if still:
                    listed = "; ".join(f"{letter}={label}" for letter, label in still)
                    text = f"{text.rstrip()} The passage lists the remaining items as {listed} [1]."
                    notes.append("the summary skipped part of an enumeration; the passage's own list is appended")
                    if 1 not in valid:
                        valid = [1] + valid
        return text, valid, "answered", None, notes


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
    thin = bool(strong) and cov < MIN_RETRIEVED_COVERAGE

    if not strong or thin:
        return AskResponse(
            answer=(
                "This corpus does not cover that question. It holds emergency-care and "
                "triage guidance from three WHO publications, and nothing here answers "
                "what you asked."
            ),
            citations=[],
            refused=True,
            outcome="refused",
            refusal_reason=(
                f"the retrieved passages do not contain the question's own vocabulary: {', '.join(sorted(missing))}"
                if thin
                else ("retrieval below threshold" if retrieved else "nothing retrieved")
            ),
            escalate=False,
            red_flags=RED_FLAGS,
            retrieved=len(retrieved),
            mode=mode,  # type: ignore[arg-type]
            latency_ms=latency_ms,
        )

    text, used, outcome, reason, notes = answerer.answer(question, strong)
    return AskResponse(
        answer=text,
        citations=_citations(strong, used or None),
        refused=outcome == "refused",
        refusal_reason=reason,
        outcome=outcome,
        notes=notes,
        escalate=_escalate(question),
        red_flags=RED_FLAGS,
        retrieved=len(strong),
        mode=mode,  # type: ignore[arg-type]
        latency_ms=latency_ms,
    )
