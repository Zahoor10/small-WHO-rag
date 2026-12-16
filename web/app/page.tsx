"use client";

import { useState } from "react";

type Citation = {
  doc_id: string;
  doc_title: string;
  short_title: string;
  chapter: string | null;
  section: string | null;
  page_start: number;
  page_end: number;
  citation: string;
  quote: string;
  score: number;
  licence: string;
  licence_url: string;
  source_url: string;
};

type Outcome = "answered" | "approximate" | "degraded" | "refused";

type AskResponse = {
  answer: string;
  citations: Citation[];
  refused: boolean;
  refusal_reason: string | null;
  outcome: Outcome;
  notes: string[];
  escalate: boolean;
  red_flags: string;
  retrieved: number;
  mode: "stub" | "live";
  latency_ms: number;
};

const EXAMPLES = [
  "When should a sick young infant be referred urgently?",
  "What are the red criteria in the adult interagency triage tool?",
  "How do you open the airway of an unconscious patient when you suspect trauma?",
  "What is the target door-to-balloon time for primary PCI?",
];

const SCOPE =
  "These three publications cover the ABCDE assessment, trauma, difficulty in breathing, " +
  "shock, altered mental status, paediatric danger signs and the interagency triage criteria. " +
  "They do not cover drug formularies, conditions outside emergency care, or any national " +
  "guideline, so a question outside that scope is refused on purpose rather than guessed at.";

export default function Page() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function ask(q: string) {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question: q }),
      });
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
      setResult(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <header>
        <div className="titleRow">
          <h1>Emergency care, quoted</h1>
          {result && <span className={`badge ${result.mode}`}>{result.mode}</span>}
        </div>
        <p className="lede">
          Retrieval over three World Health Organization publications on emergency
          assessment and triage. Every answer quotes the guidance and names the page.
        </p>
      </header>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy && question.trim().length >= 3) void ask(question);
        }}
      >
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={3}
          maxLength={500}
          placeholder="Ask about emergency assessment or triage, in your own words."
          aria-label="Your question"
        />
        <div className="row">
          <button type="submit" disabled={busy || question.trim().length < 3}>
            {busy ? "Searching…" : "Ask"}
          </button>
          <span className="hint">{question.length}/500</span>
        </div>
      </form>

      <p className="scope">{SCOPE}</p>

      <p className="hint examplesHead">Examples, or ask your own question:</p>
      <ul className="examples">
        {EXAMPLES.map((ex) => (
          <li key={ex}>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                setQuestion(ex);
                void ask(ex);
              }}
            >
              {ex}
            </button>
          </li>
        ))}
      </ul>

      {error && <p className="error">Request failed: {error}</p>}

      {result && (
        <section className="answer" aria-live="polite">
          <div className={`flags ${result.escalate ? "loud" : ""}`}>{result.red_flags}</div>

          {result.refused ? (
            <div className="refused">
              <h2>Not answered</h2>
              <p>{result.answer}</p>
              <p className="small">
                Refusal reason: {result.refusal_reason ?? "not stated"}. A refusal is a
                result here, not a failure: the corpus covers emergency-care and triage
                guidance, and nothing else.
              </p>
            </div>
          ) : (
            <>
              <h2>{result.outcome === "answered" ? "Answer" : "Answer, partly checked"}</h2>
              <p className="prose">{result.answer}</p>
              {result.notes.map((n) => (
                <p className="small note" key={n}>
                  {n}
                </p>
              ))}
            </>
          )}

          {result.citations.length > 0 && (
            <>
              <h2>Sources</h2>
              <ol className="citations">
                {result.citations.map((c, i) => (
                  <li key={c.citation + i}>
                    <div className="citeHead">
                      <span className="marker">[{i + 1}]</span>
                      <span className="citeText">{c.citation}</span>
                    </div>
                    <blockquote>{c.quote}</blockquote>
                    <div className="citeFoot">
                      <a href={c.source_url} target="_blank" rel="noreferrer">
                        Open the source document
                      </a>
                      <span className="small">
                        {c.licence} · score {c.score}
                      </span>
                    </div>
                  </li>
                ))}
              </ol>
            </>
          )}

          <p className="small meta">
            {result.retrieved} passages retrieved · {result.latency_ms} ms · mode{" "}
            {result.mode}
          </p>
        </section>
      )}

      <footer>
        <p className="small">
          Sources: <em>Basic Emergency Care</em> (WHO and ICRC, 2018);{" "}
          <em>Integrated Management of Childhood Illness: management of the sick young
          infant aged up to 2 months</em> (WHO, 2019); <em>Interagency Integrated Triage
          Tool</em> (WHO, MSF and ICRC). All under CC BY-NC-SA 3.0 IGO. This project is a
          non-commercial demonstration, is not affiliated with or endorsed by WHO, ICRC or
          MSF, and is not medical advice.
        </p>
      </footer>
    </main>
  );
}
