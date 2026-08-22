/* PDF <-> Markdown character map viewer.
 *
 * Loads a bundle produced by build_markdown.py:
 *   { pdf, markdown, pages:[{width,height}], chars:[null | {p, b:[x0,y0,x1,y1]}] }
 *
 * Left pane: the markdown as plain text (a single text node, so character
 * offsets map 1:1 to `chars[]`). Click (or hover) a character -> highlight its
 * bounding box in the PDF on the right and scroll to it. We resolve the clicked
 * character with the caret API (caretPositionFromPoint) instead of wrapping
 * every glyph in a span -- large docs (tens of thousands of chars) stay fast.
 *
 * `chars[i].b` is in PDF points (origin bottom-left); PDF.js converts to canvas
 * pixels via viewport.convertToViewportRectangle (handles the y-flip).
 */

const { pdfjsLib } = window;
pdfjsLib.GlobalWorkerOptions.workerSrc =
  "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";

const $ = (id) => document.getElementById(id);
const statusEl = $("status");

function setStatus(msg, isError = false) {
  if (!msg) {
    statusEl.classList.remove("show");
    return;
  }
  statusEl.textContent = msg;
  statusEl.classList.toggle("error", isError);
  statusEl.classList.add("show");
}

const pageState = [];      // per page: {wrap, layer, viewport}; index = Adobe page
let bundle = null;
let mdTextNode = null;     // the single text node inside #md
let loadedPdf = null;
let pendingHighlight = null; // {index, strong} waiting for its page to render

async function main() {
  const params = new URLSearchParams(location.search);
  const doc = params.get("doc");
  if (!doc) {
    setStatus("Add ?doc=<name> to the URL (the folder under output/).", true);
    return;
  }
  $("docname").textContent = doc;

  const base = `../output/${encodeURIComponent(doc)}`;
  setStatus("Loading bundle…");
  try {
    bundle = await (await fetch(`${base}/bundle.json`)).json();
  } catch (e) {
    setStatus(`Could not load ${base}/bundle.json — run run.py first.`, true);
    return;
  }

  renderMarkdown(bundle);
  reportCoverage(bundle);
  wireInteractions();        // interactive immediately, before the PDF finishes

  setStatus("Rendering PDF…");
  try {
    await setupPages(base);
    setStatus("");
  } catch (e) {
    console.error(e);
    setStatus(`Failed to render PDF: ${e.message}`, true);
  }
}

function reportCoverage(b) {
  let nonWs = 0, nonWsMapped = 0;
  for (let i = 0; i < b.markdown.length; i++) {
    if (/\S/.test(b.markdown[i])) {
      nonWs++;
      if (b.chars[i]) nonWsMapped++;
    }
  }
  const pct = nonWs ? Math.round((100 * nonWsMapped) / nonWs) : 0;
  $("coverage").textContent = `${nonWsMapped}/${nonWs} non-space chars mapped (${pct}%)`;
}

function renderMarkdown(b) {
  const mdEl = $("md");
  mdEl.textContent = b.markdown;       // one text node -> offset == global index
  mdTextNode = mdEl.firstChild;
}

// ---------------------------------------------------------------------------
// PDF rendering
// ---------------------------------------------------------------------------

let pageObserver = null;
let docBase = "";

// Each page exposes box(b) -> {left,top,width,height} in display pixels, mapping
// a PDF-point box (origin bottom-left) onto the on-screen page. Pages rasterize
// lazily as they scroll into view, so multi-page docs stay responsive.
async function setupPages(base) {
  docBase = base;
  const pdfPane = $("pdf");
  pdfPane.innerHTML = "";
  pageState.length = 0;

  const avail = pdfPane.clientWidth || pdfPane.parentElement.clientWidth || 720;
  const colWidth = Math.max(avail - 32, 200);

  if (pageObserver) pageObserver.disconnect();
  pageObserver = new IntersectionObserver(
    (entries) => {
      for (const e of entries) {
        if (e.isIntersecting) rasterize(+e.target.dataset.page).catch(console.error);
      }
    },
    { root: pdfPane, rootMargin: "800px 0px" }
  );

  if (bundle.pageImages && bundle.pageImages.length) {
    setupImagePages(pdfPane, colWidth);
  } else {
    await setupPdfjsPages(pdfPane, colWidth);
  }

  // Eagerly render the first pages so content shows immediately even if the
  // IntersectionObserver is slow to fire; the rest load lazily on scroll.
  for (let n = 1; n <= Math.min(2, pageState.length); n++) {
    await rasterize(n);
  }
}

function makeWrap(pdfPane, n, w, h) {
  const wrap = document.createElement("div");
  wrap.className = "page-wrap";
  wrap.dataset.page = String(n);
  wrap.style.width = `${w}px`;
  wrap.style.height = `${h}px`;
  const layer = document.createElement("div");
  layer.className = "layer";
  wrap.appendChild(layer);
  pdfPane.appendChild(wrap);
  pageObserver.observe(wrap);
  return { wrap, layer };
}

// --- Image mode (server pre-rendered PNGs) ---------------------------------

function setupImagePages(pdfPane, colWidth) {
  bundle.pageImages.forEach((src, i) => {
    const dims = bundle.pages[i] || { width: 612, height: 792 };
    const sx = colWidth / dims.width;
    const dispH = dims.height * sx;
    const { wrap, layer } = makeWrap(pdfPane, i + 1, colWidth, dispH);
    pageState[i] = {
      wrap, layer, rendered: false, src,
      box: (b) => ({
        left: b[0] * sx,
        top: (dims.height - b[3]) * sx,   // flip bottom-left -> top-left
        width: (b[2] - b[0]) * sx,
        height: (b[3] - b[1]) * sx,
      }),
    };
  });
}

// --- PDF.js fallback (client-side rasterization) ---------------------------

async function setupPdfjsPages(pdfPane, colWidth) {
  loadedPdf = await pdfjsLib.getDocument(`${docBase}/${bundle.pdf}`).promise;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  for (let n = 1; n <= loadedPdf.numPages; n++) {
    const page = await loadedPdf.getPage(n);
    const scale = colWidth / page.getViewport({ scale: 1 }).width;
    const viewport = page.getViewport({ scale });
    const { wrap, layer } = makeWrap(pdfPane, n, viewport.width, viewport.height);
    pageState[n - 1] = {
      wrap, layer, rendered: false, page, viewport, dpr,
      box: (b) => {
        const r = viewport.convertToViewportRectangle(b);
        return {
          left: Math.min(r[0], r[2]), top: Math.min(r[1], r[3]),
          width: Math.abs(r[2] - r[0]), height: Math.abs(r[3] - r[1]),
        };
      },
    };
  }
}

async function rasterize(n) {
  const st = pageState[n - 1];
  if (!st || st.rendered) return;
  st.rendered = true; // guard against double render

  if (st.src) {
    const img = document.createElement("img");
    img.className = "page-img";
    img.decoding = "async";
    img.src = `${docBase}/${st.src}`;
    st.wrap.insertBefore(img, st.layer);
  } else {
    const canvas = document.createElement("canvas");
    canvas.width = Math.floor(st.viewport.width * st.dpr);
    canvas.height = Math.floor(st.viewport.height * st.dpr);
    canvas.style.width = `${st.viewport.width}px`;
    canvas.style.height = `${st.viewport.height}px`;
    st.wrap.insertBefore(canvas, st.layer);
    await st.page.render({
      canvasContext: canvas.getContext("2d"),
      viewport: st.viewport,
      transform: st.dpr !== 1 ? [st.dpr, 0, 0, st.dpr, 0, 0] : undefined,
    }).promise;
  }

  if (pendingHighlight && pendingHighlight.page === n - 1) {
    const ph = pendingHighlight;
    pendingHighlight = null;
    highlight(ph.index, { strong: ph.strong });
  }
}

// ---------------------------------------------------------------------------
// Highlighting
// ---------------------------------------------------------------------------

function clearTransient() {
  for (const s of pageState) {
    if (s) s.layer.querySelectorAll(".box:not(.active)").forEach((el) => el.remove());
  }
}

function clearAll() {
  for (const st of pageState) if (st) st.layer.innerHTML = "";
}

function highlight(index, { strong }) {
  const entry = bundle.chars[index];
  if (!entry) return;
  const st = pageState[entry.p];
  if (!st) return;
  if (!st.rendered) {
    // Page not rasterized yet: kick it off and apply the highlight when ready.
    if (strong) {
      pendingHighlight = { index, page: entry.p, strong };
      st.wrap.scrollIntoView({ behavior: "smooth", block: "center" });
      rasterize(entry.p + 1).catch(console.error);
    }
    return;
  }

  if (strong) clearAll();
  else clearTransient();

  const r = st.box(entry.b);
  const box = document.createElement("div");
  box.className = strong ? "box active" : "box";
  box.style.left = `${r.left}px`;
  box.style.top = `${r.top}px`;
  box.style.width = `${Math.max(r.width, 2)}px`;
  box.style.height = `${Math.max(r.height, 2)}px`;
  st.layer.appendChild(box);

  if (strong) box.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
}

function selectChar(index) {
  if (!mdTextNode) return;
  try {
    const sel = window.getSelection();
    sel.removeAllRanges();
    const range = document.createRange();
    range.setStart(mdTextNode, index);
    range.setEnd(mdTextNode, Math.min(index + 1, mdTextNode.length));
    sel.addRange(range);
  } catch (_) { /* ignore selection edge cases */ }
}

// ---------------------------------------------------------------------------
// Mapping a pointer position -> character index
// ---------------------------------------------------------------------------

function offsetFromPoint(x, y) {
  let node = null, offset = -1;
  if (document.caretPositionFromPoint) {
    const pos = document.caretPositionFromPoint(x, y);
    if (pos) { node = pos.offsetNode; offset = pos.offset; }
  } else if (document.caretRangeFromPoint) {
    const r = document.caretRangeFromPoint(x, y);
    if (r) { node = r.startContainer; offset = r.startOffset; }
  }
  if (node !== mdTextNode || offset < 0) return -1;
  return offset;
}

// The caret lands on a boundary; prefer whichever adjacent char has a bbox.
function resolveIndex(rawOffset) {
  if (rawOffset < 0) return -1;
  const md = bundle.markdown;
  for (const i of [rawOffset, rawOffset - 1]) {
    if (i >= 0 && i < md.length && bundle.chars[i]) return i;
  }
  return Math.min(rawOffset, md.length - 1);
}

function wireInteractions() {
  const mdEl = $("md");
  const hoverToggle = $("hoverToggle");

  let lastHover = -1;
  mdEl.addEventListener("mousemove", (e) => {
    if (!hoverToggle.checked) return;
    const i = resolveIndex(offsetFromPoint(e.clientX, e.clientY));
    if (i === lastHover) return;
    lastHover = i;
    if (i >= 0 && bundle.chars[i]) highlight(i, { strong: false });
    else clearTransient();
  });
  mdEl.addEventListener("mouseleave", () => { lastHover = -1; clearTransient(); });

  mdEl.addEventListener("click", (e) => {
    const i = resolveIndex(offsetFromPoint(e.clientX, e.clientY));
    if (i < 0) return;
    const entry = bundle.chars[i];
    if (!entry) {
      setStatus(`char #${i} (“${printable(bundle.markdown[i])}”) — no bbox: markdown syntax / inserted whitespace.`);
      return;
    }
    highlight(i, { strong: true });
    selectChar(i);
    setStatus(`char #${i} (“${printable(bundle.markdown[i])}”) → page ${entry.p + 1}, bbox [${entry.b.join(", ")}]`);
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { setupPages(docBase).catch(console.error); }, 250);
  });
}

function printable(ch) {
  if (ch === "\n") return "\\n";
  if (ch === "\t") return "\\t";
  if (ch === " ") return "space";
  return ch;
}

main();
