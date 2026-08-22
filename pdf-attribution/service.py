"""HTTP service around pdfmd.convert.

    python service.py            # http://localhost:8000
    python service.py 9000

Endpoints:
    GET  /                       upload page (pick a PDF -> viewer)
    POST /convert?name=<file>    body = raw PDF bytes; runs the pipeline and
                                 returns {"doc","coverage","pages","markdownChars"}
    GET  /viewer/?doc=<name>     the visualizer (served statically)
    GET  /output/...             generated bundles + page images (static)

The /convert call is synchronous (it waits on Adobe), which is fine for a demo.
Credentials are read from the environment / local .env (see .env.example).
"""

from __future__ import annotations

import json
import re
import sys
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from pdfmd import convert_bytes, load_dotenv

HERE = Path(__file__).resolve().parent
OUTPUT = HERE / "output"

UPLOAD_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>pdfmd — PDF → Markdown + boxes</title>
<style>
  body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;background:#0e1116;color:#d7dde5;
       display:flex;min-height:100vh;margin:0;align-items:center;justify-content:center}
  .card{background:#161b22;border:1px solid #2a313c;border-radius:12px;padding:32px 36px;max-width:520px;width:90%}
  h1{margin:0 0 4px;font-size:20px}
  p{color:#8b97a7;font-size:14px;line-height:1.5}
  #drop{border:2px dashed #2a313c;border-radius:10px;padding:36px;text-align:center;cursor:pointer;
        transition:border-color .15s,background .15s;margin:18px 0}
  #drop.hover{border-color:#4aa3ff;background:rgba(74,163,255,.06)}
  #drop strong{color:#4aa3ff}
  input[type=file]{display:none}
  .status{font-size:13px;color:#8b97a7;min-height:18px}
  .status.err{color:#ff8b8b}
  a{color:#4aa3ff}
  ul{font-size:13px;color:#8b97a7;padding-left:18px}
</style></head>
<body><div class="card">
  <h1>PDF → Markdown <span style="color:#8b97a7">+ per-character boxes</span></h1>
  <p>Drop a PDF (or click) to extract markdown with a bounding box for (almost) every character, then open it in the visualizer.</p>
  <label id="drop"><input type="file" id="file" accept="application/pdf">
    <div>Drop a PDF here or <strong>browse</strong></div></label>
  <div class="status" id="status"></div>
  <p id="recent"></p>
</div>
<script>
const drop=document.getElementById('drop'),file=document.getElementById('file'),status=document.getElementById('status');
['dragenter','dragover'].forEach(e=>drop.addEventListener(e,ev=>{ev.preventDefault();drop.classList.add('hover')}));
['dragleave','drop'].forEach(e=>drop.addEventListener(e,ev=>{ev.preventDefault();drop.classList.remove('hover')}));
drop.addEventListener('drop',ev=>{ if(ev.dataTransfer.files[0]) upload(ev.dataTransfer.files[0]); });
file.addEventListener('change',()=>{ if(file.files[0]) upload(file.files[0]); });
async function upload(f){
  if(!f.name.toLowerCase().endsWith('.pdf')){ setErr('Please choose a PDF.'); return; }
  setStatus(`Converting “${f.name}” — calling Adobe Extract, this takes ~10–30s…`);
  try{
    const r=await fetch('/convert?name='+encodeURIComponent(f.name),{method:'POST',body:f});
    const j=await r.json();
    if(!r.ok) throw new Error(j.error||('HTTP '+r.status));
    setStatus(`Done — ${Math.round(j.coverage*100)}% of characters mapped across ${j.pages} pages. Opening viewer…`);
    location.href='/viewer/?doc='+encodeURIComponent(j.doc);
  }catch(e){ setErr('Failed: '+e.message); }
}
function setStatus(m){status.className='status';status.textContent=m;}
function setErr(m){status.className='status err';status.textContent=m;}
</script></body></html>
"""


def _slug(name: str) -> str:
    stem = Path(name).stem or "document"
    return re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-") or "document"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(HERE), **kwargs)

    def log_message(self, format, *args):  # quieter logs
        sys.stderr.write("[service] " + (format % args) + "\n")

    def do_GET(self):
        if urlparse(self.path).path in ("/", "/index.html"):
            body = UPLOAD_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/convert":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            pdf_bytes = self.rfile.read(length)
            if not pdf_bytes:
                raise ValueError("empty request body")
            name = parse_qs(parsed.query).get("name", ["document.pdf"])[0]
            slug = _slug(name)
            doc = convert_bytes(pdf_bytes, f"{slug}.pdf", out_dir=OUTPUT / slug)
            payload = {
                "doc": slug,
                "coverage": round(doc.coverage(), 4),
                "pages": len(doc.pages),
                "markdownChars": len(doc.markdown),
            }
            self._json(200, payload)
        except Exception as e:  # surface the message to the upload page
            traceback.print_exc()
            self._json(500, {"error": str(e)})

    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    load_dotenv()
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"PDF attribution service on http://localhost:{port}")
    print(f"  upload UI: http://localhost:{port}/")
    print(f"  viewer:    http://localhost:{port}/viewer/?doc=<name>")
    print(f"  attribution viewer: http://localhost:{port}/attribution-viewer/?doc=adobe-earnings")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
