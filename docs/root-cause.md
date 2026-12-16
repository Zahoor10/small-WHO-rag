# Root cause: what broke, whose fault it was, and what stops it now

Written after a stranger test: 30 questions typed the way someone who has never
seen the corpus would type them, run live against the deployed page. The first
person outside the build asked four questions, concluded the demo "only answers
some questions", and was right.

The point of this document is blame. Three different things failed, they need
three different fixes, and only one of them is the data. Each row names the
component that actually caused the failure, not the component where it was
noticed.

## Summary

| # | What the visitor saw | Whose fault | Fixed by |
|---|---|---|---|
| 1 | "not breathing" question refused | engineering: answer contract | keep unmarked answers, mark them approximate |
| 2 | "SAMPLE" question refused | engineering: answer contract | same fix |
| 3 | "newborn referred" question refused | engineering: vocabulary gate | synonym mapping |
| 4 | "adrenaline dose" refused | engineering: threshold calibration | re-fitted on 55 questions |
| 5 | "paracetamol for a 5 year old" refused | engineering, then the model | prompt passage budget; guarded retry |
| 6 | AVPU answer stopped after V | model | enumeration check |
| 7 | "red yellow green" refused | the corpus, and engineering | prompt glossary |
| 8 | 29.4 seconds on one question | engineering: timeout policy | 8s wall-clock cap |
| 9 | page looked like a menu of four questions | engineering: UI | empty input, labelled examples, scope line |
| 10 | the eval said 4/5 refusals while visitors saw far more | engineering: measurement | eval runs the real answerer |

## Engineering failures

### 1 and 2: the marker rule deleted correct answers

**What the visitor saw.** "what do i do first for a patient who is not breathing"
and "what does SAMPLE stand for in history taking" both came back as "I could not
ground an answer in the retrieved passages, so I am not answering", with six
retrieved passages shown underneath.

**Which component.** `api/answer.py`, the no-marker branch of `GeminiAnswerer`.
Retrieval was right in both cases: the top passage for the first says "provide
bag-mask-ventilation (BVM) for any patient who is not breathing", and BEC page 13
defines SAMPLE in full. The model answered both. Its sentences came back without
`[1]` markers, and the code replaced the whole answer with a refusal.

**Why it did that.** The rule was written to stop an ungrounded claim reaching a
reader, which is the right instinct for a medical demo. It assumed the marker is
always present when the model is grounded. That assumption is false: the model
drops markers on short, sloppy questions.

**What prevents it now.** A marker-less answer is kept, labelled `approximate`,
and returned with every retrieved passage attached, so the reader can check it in
one click. Refusal is reserved for weak retrieval and for the model's own refusal
after one guarded retry. Locked by `eval/test_regressions.py::test_answerable_questions_are_answered`
and the four named questions in `KNOWN_FIXES`.

### 3: the vocabulary gate demanded the corpus's exact words

**What the visitor saw.** "when should a newborn be referred to hospital" was
refused with "retrieved passages are missing the question's own terms: newborn,
referred".

**Which component.** `_retrieved_coverage` in `api/answer.py`. It compared the
question's words to the passages' words literally. IMCI answers that question
completely, using *young infant* and *refer urgently*. The gate refused a question
the corpus answers because the visitor used the ordinary English word.

**Why it did that.** The gate was built as a backstop against off-topic questions
and tuned on a question set written in the corpus's own vocabulary, so exact-word
matching never showed up as a problem in testing.

**What prevents it now.** `answer.SYNONYMS` maps the obvious clinical pairs
(newborn/young infant, referred/refer, seizure/convulsion, child/paediatric,
dose/dosage) before coverage is measured. Across all 55 questions the gate now
refuses zero answerable ones and still refuses "what is the partograph" (0.00
coverage), the NICE sepsis question (0.00) and the mass casualty question (0.20).

### 4: the threshold was fitted on 25 questions

**What the visitor saw.** "what dose of adrenaline for anaphylaxis" refused, while
BEC page 234 prints the dose table.

**Which component.** `MIN_SCORE["live"] = 0.66`, fitted on the original 25-question
set. That question scores 0.6408, below the cut.

**Why it did that.** The threshold was calibrated on questions written in the
corpus's words, which all score higher than a visitor's phrasing of the same
question.

**What prevents it now.** Re-fitted on 55 questions (`eval/calibrate.py`). There is
no clean gap: the weakest answerable question is 0.6408 and the strongest
out-of-scope one is 0.6885. So the gate is two-stage - refuse below 0.62, let the
model's refusal stand between 0.62 and 0.69, and allow one guarded retry above
0.69 - and the sweep is printed by the calibrator and recorded in
`docs/limits-of-the-refusal.md`.

### 5: the prompt cut every passage at 420 characters

**What the visitor saw.** "how much paracetamol for a 5 year old" refused, twice,
including on the retry with the passage quoted back.

**Which component.** `PROMPT` in `api/answer.py`: every passage was inserted with
`_quote()`, the 420-character function used for *displaying* citations. The
paracetamol children's dose ("Children: 10-15 mg/kg oral/rectal up to six times
per day") sits well past 420 characters into the medication table on page 236. The
model was asked a dosing question with the dose cut off the end of the passage.

**Why it did that.** One constant served two purposes, display and prompt, and
nobody had a reason to look at it until a visitor asked a question whose answer sat
late in a chunk. This is the failure that would have been invisible forever from
the eval numbers: retrieval was correct, the citation was correct, and the model
was answering a question it had not been given the text for.

**What prevents it now.** `PASSAGE_CHARS = 1400` for the prompt, `QUOTE_CHARS =
420` for display, and the retry quotes a window centred on the matching term
rather than the start of the passage. Locked by the paracetamol case in
`KNOWN_FIXES`.

### 8: a 29.4 second answer

**What the visitor saw.** One question took 29.4 seconds in front of an
interviewer.

**Which component.** The Gemini client was constructed with `timeout=20` and the
SDK's own retries, so a slow upstream turned into a request that hung.

**What prevents it now.** Generation runs in a worker thread and is joined with an
8-second wall clock (`GENERATION_BUDGET_S`); a call that overruns is abandoned and
the passages are shown with a note. One retry is allowed inside that budget. The
SDK rejects any deadline under 10 seconds ("Minimum allowed deadline is 10s"), so
the SDK timeout is 10 and the 8-second cap is enforced by the join, not by the
SDK.

### 9: the page looked like a menu

**What the visitor saw.** The input arrived pre-filled with one of the four example
questions, with four buttons under it and nothing saying you could type anything
else.

**Which component.** `web/app/page.tsx`: `useState(EXAMPLES[0])`.

**What prevents it now.** Empty input with a placeholder, the buttons sit under
"Examples, or ask your own question:", and a paragraph states what the three
publications cover and that anything outside it is refused on purpose.

### 10: the eval could not see any of this

**What the visitor saw.** Nothing. This one is about us.

**Which component.** `eval/run_eval.py` scored every live run with the extractive
stub answerer, so it never made a model call, never saw a model refusal, and
reported "refusals 4/5" - a number that measured the threshold gate only.

**What prevents it now.** The live run uses the real answerer, the report separates
`answered`, `approximate`, `degraded` and `refused`, and `eval/run_stranger.py`
prints the honest figure: the share of answerable questions that came back with no
answer at all. That figure was 6/18 and is now 0/14.

## Model failures

### 6: the AVPU answer stopped at V

**What the visitor saw.** "what does AVPU mean" answered with A and V, then
stopped. The passage lists all four.

**Which component.** The model. It was shown a passage containing A=Alert, V=Voice,
P=Pain, U=Unresponsive and stopped after two items.

**Why it did that.** Nothing in the prompt asked it to finish an enumeration, and
nothing checked afterwards.

**What prevents it now.** The prompt requires every item of a lettered enumeration
to be named. If the answer still misses items, one retry is made with the list
spelled out, and if that also misses, the passage's own list is appended with its
citation. The model is not trusted to be complete; the check is deterministic.

### 5, second cause: NOT_IN_CORPUS on a passage that answered

**What the visitor saw.** The paracetamol refusal.

**Which component, this time.** The model. Even with the dose line in front of it
(after the truncation was fixed) the first attempt said NOT_IN_CORPUS.

**What prevents it now.** Above 0.69 similarity a refusal gets one retry with the
closest passage quoted back, and the retry is only accepted if it carries markers.
In the paracetamol case the retry answers with "10-15 mg/kg oral or rectal, up to
six times per day". In the band below 0.69 the model's refusal stands, because
retrying there is how an out-of-scope question turns into a plausible answer.

### 7, part cause: refusing a question the posters answer

**What the visitor saw.** "what do the red yellow and green triage colours mean"
refused.

**Which component.** The model refused, correctly by its own lights: the passages
never use the word green.

**What prevents it now.** A prompt glossary maps the three common colour names onto
the poster's printed dispositions, so the model can answer in the poster's own
words with the poster cited. See the corpus section.

## Corpus failures

These are not bugs to fix in code. They are gaps in the source material, and the
honest response is to say so rather than to paper over them.

| Gap | Question that exposed it | What the corpus actually has | Behaviour now |
|---|---|---|---|
| No colour words | "what do the red yellow and green triage colours mean" | IITT posters name dispositions: high acuity resuscitation, clinical treatment area, low acuity area or waiting area. The word "green" appears zero times in all five PDFs. | answered through the prompt glossary, citing the posters |
| No SpO2 target | "what is the target oxygen saturation" | oxygen saturation is checked and recorded, never given a target range | refused |
| No CPR technique | "how do i do CPR on an adult" | CPR is referenced as a skill and as "relevant CPR protocols", never taught | refused |
| No chest drain insertion | "how do i put in a chest drain" | "transfer to a provider capable of placing a chest tube" | answered with that sentence and its citation, no procedure invented |
| No drug formulary | "how do i calculate drug doses for children by weight" | IMCI gives fixed infant doses and says to use age or weight to pick one; no calculation method | answered from IMCI's own words, counted as boundary |
| Triage scoring is not taught | any "which category" question | BEC defines triage in one page and points at the IITT posters; the algorithm is three one-page artefacts with no prose | answered, but needs two documents at once, so single-shot retrieval sometimes returns only one |

## Earlier, before the stranger test

One extraction defect was found and fixed before this test: IMCI page 5 arrived
from `pdftotext -raw` with every space dropped, because that line is built from
separately positioned text objects, and it was visible in a citation on the live
page. Engineering, not the data: the PDF is fine on pages 6 and 7, so
`corpus/clean.py` repairs a space-less line from its spaced twin in the same
document, and only when the twin exists.

## The regression suite

`eval/test_regressions.py` runs both sets and fails on:

- any answerable question with no answer (`outcome == "refused"`);
- any out-of-scope question that is answered;
- any number with a unit in an answer that does not appear in the passages it
  cites (the "no invented dose" rule);
- the seven named questions from this document, each asserted to still answer or
  still refuse as the case may be.

Run it with no keys (stub mode, fast) or with `--live` for the real pipeline.
