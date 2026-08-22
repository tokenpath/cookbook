"""Attribute an answer and save the result for the PDF viewer.

The input bundle must contain the exact text sent to the model and one PDF
location per character. ``pdfmd.convert`` creates that bundle from Adobe PDF
Extract output.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
from pathlib import Path

import requests
import urllib3.util.connection


def use_ipv4() -> None:
    """Avoid slow IPv6 fallbacks on hosts without working IPv6 egress."""

    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET


def request_attributions(document: str, question: str, answer: str) -> dict:
    api_key = os.environ.get("TOKENPATH_API_KEY")
    if not api_key:
        raise RuntimeError("Set TOKENPATH_API_KEY before running this example.")

    use_ipv4()
    api_url = os.environ.get("TOKENPATH_API_URL", "https://api.tokenpath.ai")
    response = requests.post(
        f"{api_url.rstrip('/')}/v1/attributions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "document": document,
            "question": question,
            "answer": answer,
            # Python string indices count Unicode code points.
            "offset_encoding": "utf-32",
        },
        timeout=(10, 60),
    )
    response.raise_for_status()
    return response.json()


def build_demo(bundle: dict, question: str, answer: str, result: dict) -> dict:
    document = bundle["markdown"]
    characters = bundle["chars"]
    if len(characters) != len(document):
        raise ValueError("bundle chars must be index-aligned with bundle markdown")

    attributions = sorted(
        result.get("spans", []), key=lambda item: item["answer"]["start"]
    )
    for item in attributions:
        answer_range = item["answer"]
        if answer[answer_range["start"] : answer_range["end"]] != answer_range["text"]:
            raise ValueError("TokenPath returned an answer range that does not match answer text")

        source = item.get("source")
        if source is None:
            continue
        if document[source["start"] : source["end"]] != source["text"]:
            raise ValueError("TokenPath returned a source range that does not match source text")
        if not any(characters[source["start"] : source["end"]]):
            raise ValueError(f"No PDF coordinates for source text: {source['text']!r}")

    return {
        "question": question,
        "answer": answer,
        "attributions": attributions,
        "offset_encoding": result.get("offset_encoding", "utf-32"),
    }


def attribute_bundle(
    bundle_path: Path, question: str, answer: str, output_path: Path | None = None
) -> Path:
    bundle = json.loads(bundle_path.read_text())
    result = request_attributions(bundle["markdown"], question, answer)
    demo = build_demo(bundle, question, answer, result)
    destination = output_path or bundle_path.with_name("demo.json")
    destination.write_text(json.dumps(demo, indent=2))
    print(f"Saved {len(demo['attributions'])} answer-to-source links to {destination}")
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Attribute an answer against an extracted PDF bundle."
    )
    parser.add_argument("bundle", type=Path, help="path to bundle.json")
    parser.add_argument("--question", required=True)
    parser.add_argument("--answer", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    attribute_bundle(args.bundle, args.question, args.answer, args.output)


if __name__ == "__main__":
    main()
