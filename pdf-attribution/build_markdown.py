"""Convert an Adobe ``structuredData.json`` into Markdown + a char->bbox map.

The headline output is a *bundle* (dict / JSON) consumed by the viewer:

    {
      "pdf":      "<filename>.pdf",
      "markdown": "<the full markdown string>",
      "pages":    [{"width": w, "height": h}, ...],   # PDF points, 1 per page
      "chars":    [ null | {"p": page, "b": [x0,y0,x1,y1]}, ... ]
    }

``chars`` has exactly ``len(markdown)`` entries, aligned by index: ``chars[i]``
is the bounding box (in PDF points, origin bottom-left) of ``markdown[i]`` in
the original PDF, or ``null`` for characters we inserted (markdown syntax,
layout whitespace, table pipes, ...) that have no source glyph.

Adobe gives us, per text element: ``Text``, ``Page``, ``Path`` (the structure
path, e.g. ``//Document/H1`` or ``//Document/Table/TR[2]/TD[1]/P``) and, when
``getCharBounds`` is enabled, ``CharBounds`` -- one ``[x0,y0,x1,y1]`` box per
character of ``Text``. We walk elements in reading order, translate the Path
into markdown structure, and carry each glyph's box through to ``chars``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# ---------------------------------------------------------------------------
# Output accumulator: two parallel lists kept exactly in sync.
# ---------------------------------------------------------------------------


# Latin ligature glyphs -> ASCII (matches what Adobe's PDF-to-Markdown emits).
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
             "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}


class MarkdownBuilder:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.boxes: list[dict | None] = []

    def text(self, s: str, page: int, char_bounds: list | None) -> None:
        """Emit source text, mapping each char to its CharBounds entry.

        Ligature glyphs (ﬁ, ﬂ, ...) are a single PDF glyph with one box but
        expand to multiple ASCII chars; every expanded char shares that box so
        the markdown stays readable and clickable.
        """
        cb = char_bounds or []
        for i, ch in enumerate(s):
            box = cb[i] if i < len(cb) else None
            entry = {"p": page, "b": [round(v, 2) for v in box]} if box and len(box) == 4 else None
            for out_ch in LIGATURES.get(ch, ch):
                self.chars.append(out_ch)
                self.boxes.append(entry)

    def syntax(self, s: str) -> None:
        """Emit characters we inserted ourselves (no source glyph)."""
        for ch in s:
            self.chars.append(ch)
            self.boxes.append(None)

    @property
    def markdown(self) -> str:
        return "".join(self.chars)


# ---------------------------------------------------------------------------
# Path parsing helpers.
# ---------------------------------------------------------------------------

# Tag may contain a digit (H1, H2, ...); [n] is the instance index, not the tag.
_LAST_SEG = re.compile(r"/([A-Za-z][A-Za-z0-9]*)(?:\[(\d+)\])?$")
_HEADING = re.compile(r"^H(\d)$")


def _tag(path: str) -> str:
    """Return the element-type tag, e.g. 'H1', 'P', 'LBody', 'TD'."""
    m = _LAST_SEG.search(path or "")
    return m.group(1) if m else ""


def _table_key(path: str) -> str | None:
    """Return the table prefix (``//Document/Table[2]``) if path is in a table."""
    m = re.search(r"^(.*?/Table(?:\[\d+\])?)/", path or "")
    return m.group(1) if m else None


def _cell_rc(path: str) -> tuple[int, int, str] | None:
    """Return (row, col, kind) for a table-cell path, kind in {'TH','TD'}."""
    m = re.search(r"/TR(?:\[(\d+)\])?/(TH|TD)(?:\[(\d+)\])?", path or "")
    if not m:
        return None
    row = int(m.group(1) or 1)
    col = int(m.group(3) or 1)
    return row, col, m.group(2)


# ---------------------------------------------------------------------------
# Page sizes.
# ---------------------------------------------------------------------------


def _page_sizes(data: dict) -> list[dict]:
    pages = data.get("pages") or []
    out: list[dict] = []
    for p in pages:
        out.append({"width": p.get("width", 612), "height": p.get("height", 792)})
    return out


# ---------------------------------------------------------------------------
# Main conversion.
# ---------------------------------------------------------------------------


def build_bundle(data: dict, pdf_filename: str) -> dict:
    """Adobe ``structuredData.json`` (dict) → viewer bundle dict.

    Walks ``data["elements"]`` in reading order, turning each element's ``Path``
    into markdown (headings/paragraphs/lists/GFM tables) and carrying each
    glyph's ``CharBounds`` entry into ``chars`` so it stays index-aligned to the
    markdown. Returns ``{pdf, markdown, pages, chars}`` (no page images — those
    are added by the caller). See the module docstring for the contract.
    """
    elements = data.get("elements", [])
    mb = MarkdownBuilder()

    # Group consecutive table elements so we can render a GFM table.
    pending_table: dict | None = None  # {key, page, cells: {(r,c): [text_parts]}, kinds}

    def flush_table() -> None:
        nonlocal pending_table
        if pending_table is None:
            return
        cells = pending_table["cells"]
        if cells:
            rows = sorted({r for (r, _c) in cells})
            cols = sorted({c for (_r, c) in cells})
            if mb.chars and not mb.markdown.endswith("\n\n"):
                mb.syntax("\n\n")
            for ri, r in enumerate(rows):
                mb.syntax("| ")
                for ci, c in enumerate(cols):
                    parts = cells.get((r, c), [])
                    for pi, (txt, page, cb) in enumerate(parts):
                        if pi:
                            mb.syntax(" ")
                        mb.text(txt.strip(), page, _trim_bounds(txt, cb, txt.strip()))
                    if ci != len(cols) - 1:
                        mb.syntax(" | ")
                mb.syntax(" |\n")
                if ri == 0:  # header separator row
                    mb.syntax("| " + " | ".join("---" for _ in cols) + " |\n")
            mb.syntax("\n")
        pending_table = None

    for el in elements:
        text = el.get("Text")
        path = el.get("Path", "")
        page = el.get("Page", 0)
        char_bounds = el.get("CharBounds")

        tkey = _table_key(path)
        if tkey is not None:
            # Accumulate into the current table (flushing a previous, different one).
            if pending_table is not None and pending_table["key"] != tkey:
                flush_table()
            if pending_table is None:
                pending_table = {"key": tkey, "cells": {}}
            rc = _cell_rc(path)
            if rc is not None and text:
                r, c, _kind = rc
                pending_table["cells"].setdefault((r, c), []).append((text, page, char_bounds))
            continue

        # Non-table element: flush any open table first.
        flush_table()

        if not text:
            continue

        tag = _tag(path)
        prefix_blank = "\n\n" if mb.chars else ""

        hm = _HEADING.match(tag)
        if tag == "Title":
            mb.syntax(prefix_blank + "# ")
            mb.text(text.rstrip(), page, char_bounds)
        elif hm:
            level = min(int(hm.group(1)), 6)
            mb.syntax(prefix_blank + "#" * level + " ")
            mb.text(text.rstrip(), page, char_bounds)
        elif tag in ("Lbl", "LBody") or "/L" in path and "/LI" in path:
            # List item. Lbl is the bullet/number; LBody is the content.
            if tag == "Lbl":
                mb.syntax(prefix_blank + "- ")
                # keep the source label text too (it has real glyphs)
                mb.text(text.rstrip(), page, char_bounds)
                mb.syntax(" ")
            else:
                if not mb.markdown.endswith(" ") and not mb.markdown.endswith("\n"):
                    mb.syntax(prefix_blank + "- ")
                mb.text(text.rstrip(), page, char_bounds)
        else:
            # Paragraph and everything else.
            mb.syntax(prefix_blank)
            mb.text(text.rstrip(), page, char_bounds)

    flush_table()

    markdown = mb.markdown
    assert len(markdown) == len(mb.boxes), "char map length mismatch"

    return {
        "pdf": pdf_filename,
        "markdown": markdown,
        "pages": _page_sizes(data),
        "chars": mb.boxes,
    }


def _trim_bounds(original: str, char_bounds: list | None, trimmed: str) -> list | None:
    """When we ``.strip()`` cell text, re-align CharBounds to the trimmed string."""
    if not char_bounds:
        return char_bounds
    start = original.find(trimmed)
    if start < 0:
        return char_bounds
    return char_bounds[start : start + len(trimmed)]


def main() -> None:
    import sys

    if len(sys.argv) < 3:
        print("usage: python build_markdown.py <structuredData.json> <pdf_filename> [out_bundle.json]")
        raise SystemExit(2)
    data = json.loads(Path(sys.argv[1]).read_text())
    bundle = build_bundle(data, sys.argv[2])
    out = sys.argv[3] if len(sys.argv) > 3 else "bundle.json"
    Path(out).write_text(json.dumps(bundle))
    mapped = sum(1 for b in bundle["chars"] if b is not None)
    total = len(bundle["chars"])
    print(f"markdown chars: {total}, with bbox: {mapped} ({100*mapped/max(total,1):.0f}%)")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
