# PDF attribution

Link statements in an answer to the exact supporting text in a PDF, then
highlight that text on the original page.

TokenPath attributes against text. A PDF extractor supplies the second half of
the job: a page and bounding box for each character in that text. When
TokenPath returns a source range, the same range selects the boxes to draw in
the PDF viewer.

![The revenue citation opens its exact supporting text on page 3.](https://docs.tokenpath.ai/images/pdf-attribution-revenue.jpg)

## Run the complete demo

You need a [TokenPath API key](https://platform.tokenpath.ai). The setup script
downloads Adobe's public Q2 FY2026 earnings PDF, verifies that it matches the
included Adobe Extract coordinate map, and makes a live TokenPath request.

```bash
git clone https://github.com/tokenpath/tokenpath-cookbook.git
cd tokenpath-cookbook/pdf-attribution

python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export TOKENPATH_API_KEY="YOUR_API_KEY"
python prepare_demo.py
python service.py
```

Open
[http://localhost:8000/attribution-viewer/?doc=adobe-earnings](http://localhost:8000/attribution-viewer/?doc=adobe-earnings).
Click a linked phrase in the answer. The viewer moves to the exact source text,
including evidence on another page.

The sample PDF comes from
[Adobe Investor Relations](https://www.adobe.com/cc-shared/assets/investor-relations/pdfs/11606202/c5y6yteraf.pdf).
It is downloaded at setup time and is not redistributed by this repository.

## The mapping

Keep these values index-aligned when you extract a PDF:

- `document`: the exact text or Markdown your model reads.
- `chars`: one PDF page and bounding box for each character in `document`.

`pdfmd.convert` uses Adobe PDF Extract with `getCharBounds: true` and builds
both values together:

```python
from pdfmd import convert

pdf = convert("report.pdf", out_dir="output/report")
document = pdf.markdown
characters = pdf.chars

assert len(characters) == len(document)
```

Send that exact `document`, your question, and the answer to TokenPath:

```python
import os
import requests

result = requests.post(
    "https://api.tokenpath.ai/v1/attributions",
    headers={"Authorization": f"Bearer {os.environ['TOKENPATH_API_KEY']}"},
    json={
        "document": document,
        "question": question,
        "answer": answer,
        "offset_encoding": "utf-32",
    },
    timeout=(10, 60),
)
result.raise_for_status()
attributions = result.json()["spans"]
```

Each `source` range selects the PDF coordinates directly:

```python
def boxes_for_source(source, characters):
    boxes_by_page = {}
    for char in characters[source["start"] : source["end"]]:
        if char is None:
            continue
        boxes_by_page.setdefault(char.page, []).append(char.bbox)
    return boxes_by_page
```

The runnable request and range checks live in [`attribute.py`](attribute.py).
The browser implementation is in [`attribution-viewer/`](attribution-viewer/).

## Use your own PDF

Create an Adobe PDF Services OAuth Server-to-Server credential, then set its
client ID and secret in a local `.env` file:

```bash
cp .env.example .env
# Fill in PDF_SERVICES_CLIENT_ID and PDF_SERVICES_CLIENT_SECRET.

python run.py path/to/report.pdf
```

`run.py` writes `output/report/bundle.json`. Generate an answer with the
bundle's `markdown`, then attribute that exact answer:

```bash
python attribute.py output/report/bundle.json \
  --question "What changed this quarter?" \
  --answer "Revenue reached $42 million."

python service.py
```

Open
`http://localhost:8000/attribution-viewer/?doc=report` to inspect the result.

## What is included

- `pdfmd.py`: the `convert()` API and index-aligned document type.
- `adobe_extract.py`: the Adobe PDF Extract REST flow with character bounds.
- `build_markdown.py`: Adobe structured data to Markdown and character boxes.
- `attribute.py`: the TokenPath request, offset checks, and viewer data.
- `attribution-viewer/`: clickable answer links and exact PDF highlights.
- `viewer/`: a lower-level Markdown-to-PDF coordinate inspector.

For scanned PDFs, use OCR that returns word or character coordinates. If you
change the extracted text, update its coordinate map in the same operation.
