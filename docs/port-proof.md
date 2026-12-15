# Port proof: TypeScript chunker -> Python chunker

The chunker was written in TypeScript first because that is where the iteration
was fastest while the extraction and heading rules were being worked out from the
actual documents. The runtime for this project is Python, so it was ported, and
the port had to prove it changed nothing.

## The test

Both implementations were run over the same five PDFs with the same poppler
version and the same flags, and every emitted row was compared field by field.

```
python - <<'PY'
import json
ts = [json.loads(l) for l in open("/tmp/chunks-ts.jsonl")]   # TypeScript output
py = [json.loads(l) for l in open("data/chunks.jsonl")]      # Python output
ts_by_id = {c["id"]: c for c in ts}
py_by_id = {c["id"]: c for c in py}
assert set(ts_by_id) == set(py_by_id)
assert all(ts_by_id[i] == py_by_id[i] for i in ts_by_id)
PY
```

## Result, 15 December 2026

- 256 chunks from 5 documents, same ids in both.
- **256 of 256 `content_hash` values identical.**
- **0 rows differing in any field**, including `citation`, `page_start`,
  `page_end`, `chars` and `est_tokens`.

The manifest of the resulting corpus is in `data/chunks.sha256`.

## Why it matched, and what would have broken it

The two implementations share one extractor: poppler, in `-layout` mode for the
two-column tables and `-raw` for the IMCI chart. Using the same tool with the
same flags in both languages means extraction is identical by construction, so
the comparison tests the porting of my own logic rather than testing whether two
different PDF libraries read a file the same way. An earlier draft used unpdf
for the chart, and a port would then have had to reproduce a JavaScript PDF
library's reading order in Python — a comparison that proves nothing about the
code I wrote.

The one place a mismatch could still have appeared is the oversize-paragraph
path, which uses LangChain's `RecursiveCharacterTextSplitter` (JavaScript in one
implementation, Python in the other). It produced identical splits, so no row
differed.

## After the proof

One later change touched a single chunk: a space-less line on IMCI page 5 was
repaired from its spaced twin on pages 6-7 (`corpus/clean.py`,
`repair_missing_spaces`). That changed exactly one `content_hash`
(`imci-sick-infant-2019#0001`) and no chunk boundaries, so the port proof above
still stands for every other row; `data/content-hashes.txt` is the current state.

## What was deleted

The TypeScript chunker, its `package.json`, `tsconfig.json` and `node_modules`
were removed once the proof passed. The repository is Python plus the Next.js
front end. The proof above is the record; `data/chunks.sha256` is the artefact.
