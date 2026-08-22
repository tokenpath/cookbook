"""Adobe PDF Extract API client.

Given a PDF, calls the Adobe PDF Services "Extract" operation with character
bounding boxes enabled and returns the parsed ``structuredData.json``.

REST flow (https://developer.adobe.com/document-services/docs/apis/#tag/Extract-PDF):

  1. POST  /token                  -> access_token            (client_id + secret)
  2. POST  /assets                 -> {assetID, uploadUri}
  3. PUT   uploadUri               <- the raw PDF bytes
  4. POST  /operation/extractpdf   -> 201 + Location (job status URL)
  5. GET   Location (poll)         -> {status, content.downloadUri}
  6. GET   downloadUri             -> ZIP containing structuredData.json

Credentials come from a PDF Services "OAuth Server-to-Server" credential:
set PDF_SERVICES_CLIENT_ID and PDF_SERVICES_CLIENT_SECRET (see .env.example).
"""

from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path

import requests

BASE = "https://pdf-services.adobe.io"
TOKEN_URL = f"{BASE}/token"
ASSETS_URL = f"{BASE}/assets"
EXTRACT_URL = f"{BASE}/operation/extractpdf"


class AdobeExtractError(RuntimeError):
    pass


def _get_credentials() -> tuple[str, str]:
    client_id = os.environ.get("PDF_SERVICES_CLIENT_ID")
    client_secret = os.environ.get("PDF_SERVICES_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise AdobeExtractError(
            "Missing credentials. Set PDF_SERVICES_CLIENT_ID and "
            "PDF_SERVICES_CLIENT_SECRET (see .env.example)."
        )
    return client_id, client_secret


def _access_token(client_id: str, client_secret: str) -> str:
    resp = requests.post(
        TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={"client_id": client_id, "client_secret": client_secret},
        timeout=30,
    )
    if resp.status_code != 200:
        raise AdobeExtractError(f"token request failed ({resp.status_code}): {resp.text}")
    return resp.json()["access_token"]


def _auth_headers(token: str, client_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-API-Key": client_id}


def _create_asset(token: str, client_id: str) -> tuple[str, str]:
    resp = requests.post(
        ASSETS_URL,
        headers={**_auth_headers(token, client_id), "Content-Type": "application/json"},
        json={"mediaType": "application/pdf"},
        timeout=30,
    )
    if resp.status_code != 200:
        raise AdobeExtractError(f"asset create failed ({resp.status_code}): {resp.text}")
    body = resp.json()
    return body["assetID"], body["uploadUri"]


def _upload(upload_uri: str, pdf_bytes: bytes) -> None:
    # uploadUri is a presigned URL; no auth header, just the bytes.
    resp = requests.put(
        upload_uri,
        headers={"Content-Type": "application/pdf"},
        data=pdf_bytes,
        timeout=120,
    )
    if resp.status_code not in (200, 201):
        raise AdobeExtractError(f"upload failed ({resp.status_code}): {resp.text}")


def _submit_job(token: str, client_id: str, asset_id: str) -> str:
    resp = requests.post(
        EXTRACT_URL,
        headers={**_auth_headers(token, client_id), "Content-Type": "application/json"},
        json={
            "assetID": asset_id,
            "elementsToExtract": ["text", "tables"],
            "getCharBounds": True,
            "tableOutputFormat": "csv",
        },
        timeout=30,
    )
    if resp.status_code != 201:
        raise AdobeExtractError(f"job submit failed ({resp.status_code}): {resp.text}")
    location = resp.headers.get("location") or resp.headers.get("Location")
    if not location:
        raise AdobeExtractError("job submit returned no Location header")
    return location


def _poll(token: str, client_id: str, status_url: str, *, timeout_s: int = 300) -> str:
    deadline = time.time() + timeout_s
    delay = 1.5
    while True:
        resp = requests.get(status_url, headers=_auth_headers(token, client_id), timeout=30)
        if resp.status_code != 200:
            raise AdobeExtractError(f"poll failed ({resp.status_code}): {resp.text}")
        body = resp.json()
        status = body.get("status")
        if status == "done":
            content = body.get("content") or {}
            download_uri = content.get("downloadUri") or body.get("downloadUri")
            if not download_uri:
                raise AdobeExtractError(f"job done but no downloadUri: {json.dumps(body)[:500]}")
            return download_uri
        if status == "failed":
            raise AdobeExtractError(f"extract job failed: {json.dumps(body)[:1000]}")
        if time.time() > deadline:
            raise AdobeExtractError(f"timed out after {timeout_s}s (last status: {status})")
        time.sleep(delay)
        delay = min(delay * 1.4, 8.0)


def _download_structured(download_uri: str) -> tuple[dict, bytes]:
    resp = requests.get(download_uri, timeout=120)
    if resp.status_code != 200:
        raise AdobeExtractError(f"download failed ({resp.status_code}): {resp.text}")
    raw = resp.content
    if raw[:2] == b"PK":  # ZIP (present when renditions are requested)
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            name = next((n for n in zf.namelist() if n.endswith("structuredData.json")), None)
            if name is None:
                raise AdobeExtractError(f"structuredData.json not in zip: {zf.namelist()}")
            data = json.loads(zf.read(name))
        return data, raw
    # Otherwise the downloadUri points straight at the JSON.
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise AdobeExtractError(f"unexpected download payload (first 200B): {raw[:200]!r}")
    return data, raw


def extract_pdf(pdf_path: str | Path, *, save_zip_to: str | Path | None = None) -> dict:
    """Run the full Extract pipeline for ``pdf_path`` and return structuredData."""
    pdf_path = Path(pdf_path)
    pdf_bytes = pdf_path.read_bytes()

    client_id, client_secret = _get_credentials()
    print("[adobe] requesting access token...")
    token = _access_token(client_id, client_secret)
    print("[adobe] creating asset + uploading PDF...")
    asset_id, upload_uri = _create_asset(token, client_id)
    _upload(upload_uri, pdf_bytes)
    print("[adobe] submitting extract job (getCharBounds=true)...")
    status_url = _submit_job(token, client_id, asset_id)
    print("[adobe] polling for result...")
    download_uri = _poll(token, client_id, status_url)
    print("[adobe] downloading structuredData.json...")
    data, zip_bytes = _download_structured(download_uri)
    if save_zip_to is not None:
        Path(save_zip_to).write_bytes(zip_bytes)
    print(f"[adobe] done: {len(data.get('elements', []))} elements")
    return data


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python adobe_extract.py <input.pdf> [out.json]")
        raise SystemExit(2)
    out = sys.argv[2] if len(sys.argv) > 2 else "structuredData.json"
    result = extract_pdf(sys.argv[1])
    Path(out).write_text(json.dumps(result, indent=2))
    print(f"wrote {out}")
