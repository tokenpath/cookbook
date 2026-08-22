"""CLI: PDF -> Markdown + char->bbox bundle for the viewer.

    python run.py path/to/doc.pdf

Outputs land in ``output/<docname>/`` (structuredData.json, extract.zip, page
PNGs, a copy of the PDF, and bundle.json). Then:

    python service.py            # or: python serve.py
    open http://localhost:8000/viewer/?doc=<docname>

This is a thin wrapper around ``pdfmd.convert`` — use that directly as a library.
Set credentials first (see .env.example); a local ``.env`` is loaded automatically.
"""

from __future__ import annotations

import sys
from pathlib import Path

from pdfmd import convert

HERE = Path(__file__).resolve().parent


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: python run.py <input.pdf>")
        raise SystemExit(2)

    pdf_path = Path(sys.argv[1]).resolve()
    if not pdf_path.exists():
        print(f"no such file: {pdf_path}")
        raise SystemExit(1)

    name = pdf_path.stem
    out_dir = HERE / "output" / name
    doc = convert(pdf_path, out_dir=out_dir)

    print(f"\nmarkdown: {len(doc.markdown)} chars, "
          f"{doc.coverage() * 100:.0f}% of non-space chars mapped")
    print(f"output:   {out_dir}")
    print(f"\nnext:\n  python service.py\n  open http://localhost:8000/viewer/?doc={name}")


if __name__ == "__main__":
    main()
