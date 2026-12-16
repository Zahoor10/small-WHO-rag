"use client";

import { useEffect, useState } from "react";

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
  origin: "corpus" | "upload";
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

type UploadInfo = {
  session_id: string;
  filename: string;
  pages: number;
  chunks: number;
  truncated: boolean;
  pages_truncated?: boolean;
  total_pages?: number;
  expires_at: string;
  max_asks: number;
};

//: The server's cap, mirrored here so an oversized file gets a sentence instantly
//: instead of a 413 the browser shows as a bare error.
const MAX_UPLOAD_BYTES = 4_300_000;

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

const STORE_KEY = "triage-rag-session";

export default function Page() {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [doc, setDoc] = useState<UploadInfo | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  // The session lives in this browser only; there are no accounts. It expires on
  // the server two hours after upload, and the server deletes the rows then.
  useEffect(() => {
    const saved = window.localStorage.getItem(STORE_KEY);
    if (!saved) return;
    try {
      const parsed = JSON.parse(saved) as UploadInfo;
      if (new Date(parsed.expires_at).getTime() > Date.now()) setDoc(parsed);
      else window.localStorage.removeItem(STORE_KEY);
    } catch {
      window.localStorage.removeItem(STORE_KEY);
    }
  }, []);

  function remember(info: UploadInfo | null) {
    setDoc(info);
    if (info) window.localStorage.setItem(STORE_KEY, JSON.stringify(info));
    else window.localStorage.removeItem(STORE_KEY);
  }

  async function upload(file: File) {
    setUploadError(null);
    if (file.size > MAX_UPLOAD_BYTES) {
      setUploadError(
        `That file is ${(file.size / 1_000_000).toFixed(1)} MB; this demo takes up to ` +
          `${(MAX_UPLOAD_BYTES / 1_000_000).toFixed(1)} MB, because the platform refuses ` +
          "bigger uploads before the app sees them.",
      );
      return;
    }
    setUploading(true);
    try {
      const body = new FormData();
      body.append("file", file);
      const res = await fetch("/api/upload", { method: "POST", body });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(
          payload.detail ||
            (res.status === 413
              ? "That file was too large for the platform to accept."
              : `${res.status} ${res.statusText}`),
        );
      }
      remember(payload as UploadInfo);
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : "upload failed");
    } finally {
      setUploading(false);
    }
  }

  async function ask(q: string) {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ question: q, session_id: doc?.session_id ?? null }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload.detail || `${res.status} ${res.statusText}`);
      setResult(payload as AskResponse);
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

      <section className="upload">
        {doc ? (
          <div className="docBar">
            <span>
              Also answering from <strong>{doc.filename}</strong> ({doc.pages}{" "}
              {doc.pages === 1 ? "page" : "pages"}, {doc.chunks}{" "}
              {doc.chunks === 1 ? "passage" : "passages"}), your own upload, labelled
              in the sources. The WHO corpus stays the default.
            </span>
            {doc.pages_truncated && (
              <span className="small">
                Only the first {doc.pages} of {doc.total_pages} pages were indexed: that is
                the page cap for this demo.
              </span>
            )}
            {doc.truncated && (
              <span className="small">
                Only the first {doc.chunks} passages were indexed: that is the passage cap,
                so the end of this document is not searchable.
              </span>
            )}
            <span className="small">
              Stored for this browser only, deleted at{" "}
              {new Date(doc.expires_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              })}
              , and capped at {doc.max_asks} questions.
            </span>
            <button type="button" className="ghost" onClick={() => remember(null)}>
              Remove my document
            </button>
          </div>
        ) : (
          <label
            className={`drop ${dragging ? "dragging" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              const file = e.dataTransfer.files?.[0];
              if (file) void upload(file);
            }}
          >
            <input
              type="file"
              accept="application/pdf"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void upload(file);
              }}
            />
            {uploading ? (
              <span>Reading and indexing your PDF…</span>
            ) : (
              <span>
                Drop a PDF here, or click to choose one, to answer from your document as
                well as the WHO corpus. Up to 4.3 MB, the first 15 pages and the first 40
                passages, kept for two hours. The page cap is set by the embedding quota,
                not by the PDF.
              </span>
            )}
          </label>
        )}
        {uploadError && <p className="error">{uploadError}</p>}
      </section>

      {error && <p className="error">{error}</p>}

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
                  <li key={c.citation + i} className={c.origin === "upload" ? "uploaded" : ""}>
                    <div className="citeHead">
                      <span className="marker">[{i + 1}]</span>
                      <span className="citeText">{c.citation}</span>
                      {c.origin === "upload" && <span className="badge upload">your document</span>}
                    </div>
                    <blockquote>{c.quote}</blockquote>
                    <div className="citeFoot">
                      {c.source_url ? (
                        <a href={c.source_url} target="_blank" rel="noreferrer">
                          Open the source document
                        </a>
                      ) : (
                        <span className="small">Uploaded by you, not a WHO document</span>
                      )}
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
