"""Fetch the source PDFs and verify them byte for byte.

    python -m corpus.fetch

The PDFs are not committed: they are third-party documents under CC BY-NC-SA, and
redistributing them is not necessary when the source URLs are stable and their
sha256 is recorded. `corpus.build` refuses to run if a file is missing or does not
match, so the corpus cannot silently drift from the documents it claims to index.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

from .documents import DOCUMENTS

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; triage-rag-corpus-build)"


def main() -> int:
    ok = 0
    for spec in DOCUMENTS:
        dest = ROOT / spec.pdf_path
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == spec.sha256:
            print(f"ok      {spec.id:24} {dest.stat().st_size:>9,} bytes")
            ok += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"fetch   {spec.id:24} {spec.source_url[:70]}...")
        request = urllib.request.Request(spec.source_url, headers={"User-Agent": UA})
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        digest = hashlib.sha256(data).hexdigest()
        if digest != spec.sha256:
            print(f"  REFUSED: sha256 {digest} does not match the recorded {spec.sha256}")
            continue
        dest.write_bytes(data)
        print(f"ok      {spec.id:24} {len(data):>9,} bytes, sha256 verified")
        ok += 1
    print(f"\n{ok}/{len(DOCUMENTS)} documents present and verified")
    return 0 if ok == len(DOCUMENTS) else 1


if __name__ == "__main__":
    sys.exit(main())
