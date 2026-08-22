"""Pre-render PDF pages to PNGs (via PyMuPDF) so the viewer doesn't depend on
client-side PDF.js rasterization.

The viewer maps a PDF-point box to image pixels using only the page's
point dimensions and the displayed image width, so the render zoom here is
just a quality knob -- it cancels out of the coordinate math.
"""

from __future__ import annotations

from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None


def render_page_images(pdf_path: str | Path, out_dir: str | Path, *, zoom: float = 2.0):
    """Render each page to ``out_dir/pages/page-N.png``.

    Returns ``(rel_paths, point_dims)`` where ``rel_paths`` are paths relative to
    ``out_dir`` and ``point_dims`` is a list of ``{"width","height"}`` in PDF points.
    Returns ``(None, None)`` if PyMuPDF is unavailable.
    """
    if fitz is None:
        return None, None

    out_dir = Path(out_dir)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    rel_paths: list[str] = []
    point_dims: list[dict] = []
    matrix = fitz.Matrix(zoom, zoom)

    with fitz.open(str(pdf_path)) as doc:
        for i in range(doc.page_count):
            page = doc.load_page(i)
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            fname = f"pages/page-{i + 1}.png"
            pix.save(str(out_dir / fname))
            rel_paths.append(fname)
            rect = page.rect  # points
            point_dims.append({"width": rect.width, "height": rect.height})

    return rel_paths, point_dims
