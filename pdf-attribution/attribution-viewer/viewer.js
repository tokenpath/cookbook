const { pdfjsLib } = window;
pdfjsLib.GlobalWorkerOptions.workerSrc =
  "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const docName = params.get("doc") || "adobe-earnings";
const base = `../output/${encodeURIComponent(docName)}`;

let bundle;
let demo;
let pdf;
const pages = [];

function sourceRuns(chars, start, end) {
  const runs = [];
  let current = null;

  for (let index = start; index < end; index += 1) {
    const entry = chars[index];
    if (!entry) continue;
    const box = entry.b;
    const verticalOverlap = current
      ? (Math.min(current.bounds[3], box[3]) - Math.max(current.bounds[1], box[1])) /
        (Math.min(current.bounds[3] - current.bounds[1], box[3] - box[1]) || 1)
      : 0;
    const sameLine = current && current.page === entry.p && verticalOverlap > 0.55 &&
      box[0] >= current.bounds[0] - 2 && box[0] - current.bounds[2] < 20;

    if (sameLine) {
      current.bounds = [
        Math.min(current.bounds[0], box[0]),
        Math.min(current.bounds[1], box[1]),
        Math.max(current.bounds[2], box[2]),
        Math.max(current.bounds[3], box[3]),
      ];
    } else {
      current = { page: entry.p, bounds: [...box] };
      runs.push(current);
    }
  }
  return runs;
}

function renderAnswer() {
  $("question").textContent = demo.question;
  $("link-count").textContent = demo.attributions.length;
  const root = $("answer");
  let cursor = 0;

  demo.attributions.forEach((item, index) => {
    const span = item.answer;
    root.append(document.createTextNode(demo.answer.slice(cursor, span.start)));
    const citation = document.createElement("span");
    citation.className = "citation";
    citation.dataset.index = index;
    citation.setAttribute("role", "button");
    citation.tabIndex = 0;
    citation.append(document.createTextNode(demo.answer.slice(span.start, span.end)));
    const number = document.createElement("sup");
    number.textContent = String(index + 1).padStart(2, "0");
    citation.append(number);
    citation.addEventListener("click", () => selectAttribution(index));
    citation.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectAttribution(index);
      }
    });
    root.append(citation);
    cursor = span.end;
  });
  root.append(document.createTextNode(demo.answer.slice(cursor)));
}

async function setupPdf() {
  pdf = await pdfjsLib.getDocument(`${base}/${bundle.pdf}`).promise;
  const pane = $("pdf");
  const available = Math.max(pane.clientWidth - 64, 320);
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  for (let pageNumber = 1; pageNumber <= pdf.numPages; pageNumber += 1) {
    const page = await pdf.getPage(pageNumber);
    const scale = available / page.getViewport({ scale: 1 }).width;
    const viewport = page.getViewport({ scale });
    const wrap = document.createElement("div");
    wrap.className = "page-wrap";
    wrap.style.width = `${viewport.width}px`;
    wrap.style.height = `${viewport.height}px`;
    const label = document.createElement("span");
    label.className = "page-label";
    label.textContent = `Page ${pageNumber} of ${pdf.numPages}`;
    const layer = document.createElement("div");
    layer.className = "highlight-layer";
    wrap.append(label, layer);
    pane.append(wrap);
    pages[pageNumber - 1] = { page, viewport, wrap, layer, dpr, rendered: false };
  }
}

async function renderPage(pageIndex) {
  const state = pages[pageIndex];
  if (!state || state.rendered) return;
  state.rendered = true;
  const canvas = document.createElement("canvas");
  canvas.width = Math.floor(state.viewport.width * state.dpr);
  canvas.height = Math.floor(state.viewport.height * state.dpr);
  canvas.style.width = `${state.viewport.width}px`;
  canvas.style.height = `${state.viewport.height}px`;
  state.wrap.insertBefore(canvas, state.layer);
  await state.page.render({
    canvasContext: canvas.getContext("2d"),
    viewport: state.viewport,
    transform: state.dpr === 1 ? undefined : [state.dpr, 0, 0, state.dpr, 0, 0],
  }).promise;
}

async function selectAttribution(index) {
  const item = demo.attributions[index];
  if (!item?.source) return;
  document.querySelectorAll(".citation").forEach((node) => {
    node.classList.toggle("active", Number(node.dataset.index) === index);
  });

  $("evidence-number").textContent = String(index + 1).padStart(2, "0");
  $("confidence").textContent = `${Math.round(item.source.confidence * 100)}% confidence`;
  $("source-text").textContent = `“${item.source.text}”`;

  const runs = sourceRuns(bundle.chars, item.source.start, item.source.end);
  if (!runs.length) return;
  const pageIndex = runs[0].page;
  $("location").textContent = `Exact source text · page ${pageIndex + 1}`;
  $("page-status").textContent = `Page ${pageIndex + 1} · exact evidence highlighted`;

  document.querySelectorAll(".source-box").forEach((node) => node.remove());
  await renderPage(pageIndex);
  let firstBox = null;
  for (const run of runs) {
    await renderPage(run.page);
    const state = pages[run.page];
    const rect = state.viewport.convertToViewportRectangle(run.bounds);
    const box = document.createElement("div");
    box.className = "source-box";
    box.style.left = `${Math.min(rect[0], rect[2])}px`;
    box.style.top = `${Math.min(rect[1], rect[3])}px`;
    box.style.width = `${Math.abs(rect[2] - rect[0])}px`;
    box.style.height = `${Math.abs(rect[3] - rect[1])}px`;
    state.layer.append(box);
    if (!firstBox) firstBox = box;
  }
  if (firstBox) {
    const pane = $("pdf");
    const evidenceRect = firstBox.getBoundingClientRect();
    const paneRect = pane.getBoundingClientRect();
    pane.scrollTo({
      top: pane.scrollTop + evidenceRect.top - paneRect.top - pane.clientHeight / 2,
      behavior: "auto",
    });
  }
}

async function main() {
  try {
    [bundle, demo] = await Promise.all([
      fetch(`${base}/bundle.json`).then((response) => {
        if (!response.ok) throw new Error("Missing bundle.json");
        return response.json();
      }),
      fetch(`${base}/demo.json`).then((response) => {
        if (!response.ok) throw new Error("Missing demo.json");
        return response.json();
      }),
    ]);
    renderAnswer();
    await setupPdf();
    await renderPage(0);
    await selectAttribution(0);
  } catch (error) {
    $("error").hidden = false;
    $("error").textContent = `${error.message}. Run prepare_demo.py first.`;
  }
}

main();
