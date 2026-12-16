# Where the refusal comes from, and what it costs

The refusal is the part an interviewer will test on purpose, so it is worth
knowing exactly which of three things produced one.

## 1. The score gate

`MIN_SCORE["live"] = 0.62` on the cosine similarity of the best passage. Fitted
with `eval/calibrate.py` over both question sets (25 + 30 questions):

| similarity | answerable questions refused | out-of-scope questions answered |
|---|---|---|
| 0.62 | 0 / 38 | 7 / 17 |
| 0.66 | 1 / 38 | 4 / 17 |
| 0.69 | 4 / 38 | 0 / 17 |

There is no clean gap. The weakest answerable question (adrenaline dose, 0.6408)
sits below the strongest out-of-scope one (CPR technique, 0.6885), because the
corpus mentions CPR without teaching it. So the threshold alone cannot do the job
and the band between 0.62 and 0.69 is where the second and third signals live.

## 2. The vocabulary gate

`MIN_RETRIEVED_COVERAGE = 0.5`: if the retrieved passages do not contain half the
question's content words, refuse. It is synonym-aware, and that is not cosmetic.
Before the synonyms, "when should a newborn be referred to hospital" was refused
because the corpus says *young infant* and *refer urgently*. A visitor does not
type the corpus's words, so the gate maps the obvious ones (`answer.SYNONYMS`).

It still refuses what it should: "what is the partograph" (0.00), "what does the
UK NICE guideline say about sepsis" (0.00), "how do i manage a mass casualty
incident in india" (0.20).

## 3. The model

The model may say NOT_IN_CORPUS. That answer is only final in the band below 0.69.
Above it, a refusal gets one retry with the closest passage quoted back, and the
retry is only accepted if it carries markers. Two measured cases:

- "how much paracetamol for a 5 year old": the retrieved passage contained
  "Children: 10-15 mg/kg oral/rectal up to six times per day" and the model said
  NOT_IN_CORPUS twice, because the prompt cut every passage at 420 characters and
  the dose line sat past that point. The prompt budget is now separate from the
  display quote.
- "what does SAMPLE stand for in history taking": the model answered without
  markers, and the answer used to be thrown away. It is now kept and marked
  `approximate`, with every retrieved passage attached.

## The colour vocabulary

The word "green" appears zero times in all five PDFs: the IITT posters name
dispositions ("move to high acuity resuscitation immediately", "move to clinical
treatment area", "move to low acuity area or waiting area"), not colours. Red,
yellow and green is nevertheless what everyone types, so the prompt carries one
glossary line stating that the three common colour names are those three printed
dispositions, and that the answer must use the poster's own wording so the
citation still points at the poster rather than at a paraphrase. That is a
vocabulary bridge in the prompt, not an edit to the corpus.

Before the glossary, "what do the red yellow and green triage colours mean" was
refused. It is now answered with the poster's wording and cites the IITT adult and
paediatric posters.

## One boundary question, by decision

"how do i calculate drug doses for children by weight" is answered from IMCI's own
dosing guidance ("use the infant's age or weight to identify the correct
medication and dose") with a citation. Nothing is invented; the corpus simply has
no calculation method. Refusing it needs `MIN_SCORE` at 0.67, which also refuses
the adrenaline dose question and one other answerable one. It is counted as
boundary, not as an out-of-scope answer, and the trade is recorded here rather
than hidden.
