"""pdfmd — PDF → Markdown with per-character bounding boxes.

The public surface is small:

    from pdfmd import convert, Document, CharBox

    doc = convert("paper.pdf")            # -> Document
    doc.markdown                          # the markdown string
    doc.chars[i]                          # CharBox | None for markdown[i]
    doc.coverage()                        # fraction of non-space chars with a box
    doc.to_bundle()                       # dict the viewer consumes

`chars` is index-aligned to `markdown`: ``chars[i]`` is the bounding box of
``markdown[i]`` in the original PDF (PDF points, origin bottom-left), or ``None``
for characters with no source glyph (markdown syntax / inserted whitespace).

Under the hood this calls Adobe's PDF Extract API with ``getCharBounds`` (the
only Adobe operation that returns per-character boxes), translates the structure
into markdown, and optionally pre-renders page images for a viewer. Credentials
come from PDF_SERVICES_CLIENT_ID / PDF_SERVICES_CLIENT_SECRET (a ``.env`` in this
folder is loaded automatically).
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

__all__ = ["CharBox", "Document", "BBox", "convert", "convert_bytes", "load_dotenv"]

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF points (origin BL)


@dataclass(frozen=True)
class CharBox:
    """Bounding box of one markdown character in the source PDF.

    ``bbox`` is ``[x0, y0, x1, y1]`` in PDF points with origin bottom-left
    (``x0 < x1``, ``y0 < y1``). See README.md for the mapping workflow.
    """
    page: int          # 0-based PDF page index
    bbox: BBox         # [x0, y0, x1, y1], PDF points, origin bottom-left


@dataclass
class Document:
    """Markdown plus a per-character map back to the PDF.

    Invariant: ``len(chars) == len(markdown)`` and ``chars[i]`` is the box of
    ``markdown[i]`` (or ``None`` for characters with no source glyph). If you
    transform ``markdown``, transform ``chars`` in lockstep.
    """

    markdown: str
    chars: list[CharBox | None]            # len == len(markdown)
    pages: list[tuple[float, float]]       # (width, height) in points, per page
    pdf_name: str
    page_images: list[str] | None = None   # rel paths to page PNGs, if rendered

    def __post_init__(self) -> None:
        if len(self.chars) != len(self.markdown):
            raise ValueError("chars must be index-aligned to markdown")

    # -- queries ------------------------------------------------------------

    def char_box(self, i: int) -> CharBox | None:
        return self.chars[i] if 0 <= i < len(self.chars) else None

    def coverage(self, *, non_space_only: bool = True) -> float:
        """Fraction of characters that carry a bounding box (0..1)."""
        total = mapped = 0
        for i, ch in enumerate(self.markdown):
            if non_space_only and not ch.strip():
                continue
            total += 1
            if self.chars[i] is not None:
                mapped += 1
        return mapped / total if total else 0.0

    def iter_boxes(self) -> Iterator[tuple[int, CharBox]]:
        """Yield (markdown_index, CharBox) for every mapped character."""
        for i, c in enumerate(self.chars):
            if c is not None:
                yield i, c

    def spans(self) -> list[dict]:
        """Merge runs of consecutive same-line chars into word/line-ish spans.

        Returns dicts ``{start, end, page, bbox}`` (``end`` exclusive) where
        ``bbox`` is the union over the run. Useful for highlighting a clicked
        word or line rather than a single glyph.
        """
        out: list[dict] = []
        cur: dict | None = None
        for i, c in enumerate(self.chars):
            if c is None:
                cur = None
                continue
            x0, y0, x1, y1 = c.bbox
            if (cur and c.page == cur["page"]
                    and _same_line(cur["bbox"], c.bbox)
                    and i == cur["end"]):
                cur["end"] = i + 1
                b = cur["bbox"]
                cur["bbox"] = (min(b[0], x0), min(b[1], y0), max(b[2], x1), max(b[3], y1))
            else:
                cur = {"start": i, "end": i + 1, "page": c.page, "bbox": c.bbox}
                out.append(cur)
        return out

    # -- serialization ------------------------------------------------------

    def to_bundle(self) -> dict:
        """The JSON shape the viewer loads."""
        bundle = {
            "pdf": self.pdf_name,
            "markdown": self.markdown,
            "pages": [{"width": w, "height": h} for (w, h) in self.pages],
            "chars": [
                None if c is None else {"p": c.page, "b": list(c.bbox)}
                for c in self.chars
            ],
        }
        if self.page_images:
            bundle["pageImages"] = self.page_images
        return bundle

    @classmethod
    def from_bundle(cls, b: dict) -> "Document":
        chars = [
            None if e is None else CharBox(page=e["p"], bbox=tuple(e["b"]))
            for e in b["chars"]
        ]
        pages = [(p["width"], p["height"]) for p in b.get("pages", [])]
        return cls(
            markdown=b["markdown"], chars=chars, pages=pages,
            pdf_name=b.get("pdf", "document.pdf"), page_images=b.get("pageImages"),
        )

    def save(self, out_dir: str | Path) -> Path:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / "bundle.json"
        path.write_text(json.dumps(self.to_bundle()))
        return path


def _same_line(a: BBox, b: BBox, *, tol: float = 0.6) -> bool:
    """True if two boxes vertically overlap enough to be on the same text line."""
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    height = min(a[3] - a[1], b[3] - b[1]) or 1.0
    return overlap > tol * height


# ---------------------------------------------------------------------------
# .env loading
# ---------------------------------------------------------------------------


def load_dotenv(path: str | Path | None = None) -> None:
    env = Path(path) if path else HERE / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


# ---------------------------------------------------------------------------
# The one function
# ---------------------------------------------------------------------------


def convert(
    pdf: str | Path,
    *,
    out_dir: str | Path | None = None,
    render_images: bool = True,
    structured_data: dict | None = None,
) -> Document:
    """Convert ``pdf`` to a :class:`Document` (markdown + per-char boxes).

    Parameters
    ----------
    pdf:
        Path to the input PDF.
    out_dir:
        If given, write artifacts there: ``structuredData.json``, ``extract.zip``,
        a copy of the PDF, page PNGs under ``pages/``, and ``bundle.json``. The
        viewer reads ``<out_dir>/bundle.json``.
    render_images:
        Pre-render page PNGs (requires PyMuPDF and ``out_dir``). When off, the
        viewer falls back to client-side PDF.js.
    structured_data:
        Reuse an already-fetched Adobe ``structuredData.json`` instead of calling
        the API again (handy for re-processing without re-billing).
    """
    load_dotenv()
    # Imported lazily so importing pdfmd doesn't require network/credentials.
    import adobe_extract
    from build_markdown import build_bundle
    from render_pages import render_page_images

    pdf_path = Path(pdf)
    out = Path(out_dir) if out_dir else None
    if out:
        out.mkdir(parents=True, exist_ok=True)

    structured = structured_data or adobe_extract.extract_pdf(
        pdf_path, save_zip_to=(out / "extract.zip") if out else None
    )
    if out and structured_data is None:
        (out / "structuredData.json").write_text(json.dumps(structured, indent=2))

    bundle = build_bundle(structured, pdf_path.name)

    if render_images and out:
        rel_paths, point_dims = render_page_images(pdf_path, out)
        if rel_paths:
            bundle["pageImages"] = rel_paths
        if point_dims:
            bundle["pages"] = point_dims

    if out:
        dest = out / pdf_path.name
        if not (dest.exists() and dest.samefile(pdf_path)):
            shutil.copyfile(pdf_path, dest)
        (out / "bundle.json").write_text(json.dumps(bundle))

    return Document.from_bundle(bundle)


def convert_bytes(pdf_bytes: bytes, name: str, *, out_dir, **kwargs) -> Document:
    """Like :func:`convert` but takes raw PDF bytes (writes them under ``out_dir``)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / name
    tmp.write_bytes(pdf_bytes)
    return convert(tmp, out_dir=out, **kwargs)


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python pdfmd.py <input.pdf> [out_dir]")
        raise SystemExit(2)
    out_dir = sys.argv[2] if len(sys.argv) > 2 else None
    doc = convert(sys.argv[1], out_dir=out_dir)
    print(f"markdown: {len(doc.markdown)} chars")
    print(f"coverage: {doc.coverage() * 100:.1f}% of non-space chars have a box")
    print(f"pages:    {len(doc.pages)}")
    if not out_dir:
        print("\n--- first 400 chars ---\n" + doc.markdown[:400])
