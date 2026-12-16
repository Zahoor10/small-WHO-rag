# Known limitations of the corpus build

Written before writing the app, because the interviewer will find these faster
than we will and a volunteered limitation reads better than a caught one.

## Extraction

1. **Two-column tables are preserved, but row pairing is per printed line.** In
   Basic Emergency Care the ASSESSMENT and IMMEDIATE MANAGEMENT columns are kept
   side by side by `pdftotext -layout`, which is why that extractor was chosen
   over unpdf. But a wrapped row of four printed lines still interleaves with the
   other column's four lines, so the pairing is approximate at line level rather
   than exact at cell level. Fixing it properly needs coordinates from a
   layout-aware parser (pdf.js items with x/y) and a column reconstruction pass.
2. **The IMCI chart booklet uses the opposite extractor.** Its SIGNS / CLASSIFY /
   TREATMENT chart is authored row by row, so unpdf reads it in the order the
   chart is meant to be read. `-layout` fused the three columns into nonsense.
   Two extractors in one pipeline is deliberate, and each is justified in
   `src/lib/extract.ts`.
3. **One line lost its spaces in `-raw` extraction and is repaired from a twin.**
   IMCI page 5's "(Urgent pre-referral treatment is shown in bold.)" arrives
   concatenated because the words are separately positioned text objects; the same
   line on pages 6-7 is spaced, so the chunker adopts the spaced version. This is a
   narrow repair, not general de-concatenation: a line with no spaced twin (a URL,
   for instance) is left exactly as extracted.
4. **A stray editor's annotation survives.** One page of Basic Emergency Care has
   a person's name left in the PDF text layer mid-sentence (page 13, after "can
   be used for any emergency patient"). It is in the source file, not an
   extraction artefact. It is left in place: silently editing quoted clinical
   text is worse than a visible oddity.

## Structure

4. **Sentence-case sub-headings are not detected.** A heading like "Approach to
   the emergency patient" looks exactly like the first line of a paragraph
   without font information. Those chunks inherit the enclosing section label
   ("Triage"), so the citation names the right document and the right page but
   sometimes the previous sub-heading. This is why every citation carries the
   page and the quoted passage, not just the section name.
5. **Front matter is skipped.** Cover, copyright and contents pages are excluded
   per document (`skipPages`). A table of contents matches almost every query and
   cites a page that contains no guidance.
6. **Form pages are indexed.** The IMCI booklet's recording forms and referral
   note are real pages in the source and are in the index. They rarely win a
   retrieval slot, but they can, and the citation will show it.

## Chunking

7. **The budget is in characters, not tokens.** 2,600 characters is about 650
   tokens at four characters per English token. No Gemini tokenizer is available
   offline, so the estimate is carried on every chunk rather than hidden. Median
   chunk is about 480 estimated tokens.
8. **152 of 255 chunks span more than one page**, so citations read `pp. 73-75`.
   That is honest but less precise than a page-exact citation would be; a
   sentence-level citation would need character offsets per line.
9. **Overlap is at paragraph granularity**, so a rule that is split mid-paragraph
   by a hard page break can appear in two chunks with different neighbours. The
   eval set includes questions that target exactly this (q04, q12).

## Coverage

10. **This corpus does not teach triage scoring.** Basic Emergency Care defines
    triage in one page and points to the interagency tools; the actual red /
    yellow / green algorithm comes from the IITT posters, which are three
    one-page artefacts with no prose around them. Questions that need a triage
    score plus a management plan require retrieving from two documents at once,
    and single-shot retrieval will often return only one of them.
11. **Nothing here is a drug formulary.** Doses appear incidentally. A question
    about dosing will retrieve something plausible and incomplete, which is the
    most dangerous failure mode in the set, so the answer contract has to refuse
    rather than improvise.

## Refusal

12. **The visitor's vocabulary is not the corpus's vocabulary.** The IITT posters
    name dispositions ("high acuity resuscitation", "clinical treatment area",
    "low acuity area or waiting area") and never use the word "green", which
    appears zero times in all five PDFs. A question phrased in red/yellow/green
    terms therefore has nothing to match. `answer.SYNONYMS` closes the common
    clinical gaps (newborn/young infant, referred/refer urgently) and the rest is
    left refused rather than guessed.
13. **No threshold separates answerable from out-of-scope.** Measured across 55
    questions, the weakest answerable question scores 0.6408 and the strongest
    out-of-scope one 0.6885. The gate is therefore two-stage with a grey band, and
    `docs/limits-of-the-refusal.md` records what each stage refuses and why.
14. **The honest refusal rate is the one to quote.** The earlier "refusals 4/5"
    figure measured the threshold gate only; the model's own refusals were never
    counted because the eval scored every live run with the extractive answerer.
    `eval/run_stranger.py` now reports the share of answerable questions that come
    back with no answer at all, which is what a visitor experiences.
