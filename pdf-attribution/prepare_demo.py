"""Prepare the Adobe Q2 FY2026 PDF attribution demo.

The source PDF is downloaded from Adobe Investor Relations. Its checked-in
character map was created with Adobe PDF Extract using ``getCharBounds=true``.
The SHA-256 check makes sure the PDF still matches that map.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import requests

from attribute import attribute_bundle, use_ipv4

HERE = Path(__file__).resolve().parent
SAMPLE_BUNDLE = HERE / "sample" / "adobe-earnings.bundle.json"
OUTPUT = HERE / "output" / "adobe-earnings"
PDF_PATH = OUTPUT / "adobe-earnings.pdf"
BUNDLE_PATH = OUTPUT / "bundle.json"

PDF_URL = (
    "https://www.adobe.com/cc-shared/assets/investor-relations/pdfs/"
    "11606202/c5y6yteraf.pdf"
)
PDF_SHA256 = "d7989a5c36a6569c7c610f8311f69399ab16e7ae875f70104cb9711e212bbf15"

QUESTION = "How did Adobe perform in Q2 FY2026?"
ANSWER = (
    "Adobe reported $6.62 billion in Q2 revenue. Total Adobe ARR reached "
    "$27.10 billion, and AI-first ARR exceeded $500 million."
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_pdf() -> None:
    if PDF_PATH.exists() and sha256(PDF_PATH) == PDF_SHA256:
        return

    use_ipv4()
    print("Downloading the public Adobe earnings PDF...")
    response = requests.get(PDF_URL, timeout=(10, 60))
    response.raise_for_status()
    PDF_PATH.write_bytes(response.content)
    actual = sha256(PDF_PATH)
    if actual != PDF_SHA256:
        PDF_PATH.unlink(missing_ok=True)
        raise RuntimeError(
            "Adobe's PDF changed, so its coordinates may no longer match "
            f"(expected {PDF_SHA256}, got {actual})."
        )


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    download_pdf()

    bundle = json.loads(SAMPLE_BUNDLE.read_text())
    bundle["pdf"] = PDF_PATH.name
    BUNDLE_PATH.write_text(json.dumps(bundle))
    attribute_bundle(BUNDLE_PATH, QUESTION, ANSWER)

    print("Open http://localhost:8000/attribution-viewer/?doc=adobe-earnings")


if __name__ == "__main__":
    main()
