# Licence notice

This is the text to show in the page footer and at the top of the README. It is
written to be read by an interviewer as much as by a lawyer: it states what the
corpus is, what the terms are, and what this project is not.

---

## Sources

This demo indexes and quotes the following World Health Organization
publications. Every passage shown in the interface comes from one of them.

- **Basic Emergency Care: approach to the acutely ill and injured.** Geneva:
  World Health Organization and International Committee of the Red Cross; 2018.
- **Integrated Management of Childhood Illness: management of the sick young
  infant aged up to 2 months.** IMCI chart booklet. Geneva: World Health
  Organization; 2019. ISBN 978-92-4-151636-5.
- **Interagency Integrated Triage Tool** (adult, paediatric and reference card).
  World Health Organization, Médecins Sans Frontières and International
  Committee of the Red Cross.

## Terms

All of the above are published under the Creative Commons
Attribution-NonCommercial-ShareAlike 3.0 IGO licence
([CC BY-NC-SA 3.0 IGO](https://creativecommons.org/licenses/by-nc-sa/3.0/igo/)).
Under that licence you may copy, redistribute and adapt the work for
non-commercial purposes, provided the work is appropriately cited, and any
adaptation is shared under the same licence.

This project is a **non-commercial demonstration**. The chunking, retrieval and
generated summaries in it are adaptations of the source works and are shared
under the same CC BY-NC-SA 3.0 IGO licence.

## What this is not

- **Not affiliated with or endorsed by WHO, ICRC or MSF.** Their names appear
  only as attribution. No suggestion of endorsement by any of them is intended
  or implied, and the WHO logo is not used.
- **Not medical advice and not a clinical tool.** It retrieves and quotes
  published guidance for a software demonstration. It does not triage patients,
  and it must not be used to make decisions about anyone's care.

## Third-party material

Some tables and figures inside the source documents are themselves attributed to
third parties in the original. Anyone reusing this corpus beyond the demo should
check those items in the source PDFs, which are linked from every citation.

---

## Where it lives in the repo

- `src/lib/documents.ts` carries the licence name, licence URL and source URL for
  every document, and they are copied onto every chunk at build time, so no
  chunk can exist without its terms attached.
- `db/schema.sql` stores `licence` and `licence_url` on each row for the same
  reason.
- The page footer renders the notice above; the API returns `licence` and
  `source_url` with every citation so the UI can link straight to the source.
