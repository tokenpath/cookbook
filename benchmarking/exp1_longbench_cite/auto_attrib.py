"""Turn the default `POST /v1/attributions` endpoint into LongBench-Cite citations.

The TokenPath row in the published benchmark was built on the raw heatmap:
one `/v1/attributions/heatmap` call per example, then our own aggregation
(row-normalize, threshold the per-sentence mass, merge adjacent passages) to
decide which document sentences to cite. That aggregation lives in the harness,
not in the product — a customer calling TokenPath does not get it.

Since then the product grew a default endpoint that needs none of that:
`POST /v1/attributions` with just `{document, question, answer}` and no `spans`
returns a list of attributions — the phrases in the answer worth citing (chosen
by the salience probe) each already resolved to a source span in the document.
This module asks the obvious question: if you use the shipped endpoint the way
a customer would, how close do you land to the tuned-heatmap number?

Two things still have to be bridged, and both are properties of the benchmark
rather than of the endpoint:

  1. **Unit.** LongBench-Cite scores whole *statements* (answer sentences) and
     expects *document sentences* as citations. The endpoint answers in
     phrases, so we group its answer phrases into the statement that contains
     them and widen each source phrase to the document sentence around it.
     Widening is what the judge needs to see: " Austro-Hungary" is the correct
     attribution but no judge will call a statement "fully supported" by it.
  2. **Coverage.** The probe deliberately declines to cite answer text that
     carries no source-bearing claim. A statement it skips has no citation,
     which LongCite's recall scores as supported only if the judge also thinks
     the statement needed no citation. `fallback="explicit"` gives those
     statements a second chance through the same endpoint's explicit-span mode.

Everything here is post-processing over one cached API response per example, so
the whole variant grid below is swept offline without re-paying for attribution.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Sequence

from ..common.segment import statement_spans


@dataclass(frozen=True)
class Variant:
    """One way of turning the endpoint's answer into benchmark citations.

    expand      "none" cites the source phrase verbatim; "sentence" widens it to
                the document sentences it touches (LongBench-Cite's native unit).
    pad         extra document sentences to include on each side of the widened
                span — context for statements a lone sentence underdetermines.
    min_conf    drop resolved spans below this confidence. The endpoint returns
                a confidence per span; low ones are the junk resolutions.
    max_cites   cap on citations per statement, highest confidence first. Every
                extra citation is another precision denominator in LongCite.
    fallback    "none", or "explicit" to re-ask the endpoint in explicit-span
                mode for statements the probe left uncited.
    """

    name: str
    expand: str = "sentence"
    pad: int = 0
    min_conf: float = 0.0
    max_cites: int = 4
    fallback: str = "none"

    @property
    def uses_auto(self) -> bool:
        """Whether the automatic call contributes anything.

        `min_conf` above 1.0 rejects every resolved span, which is how the
        explicit-span-only arm is expressed — that arm needs the explicit call
        alone, so it must not be billed or timed for an automatic one.
        """
        return self.min_conf <= 1.0

    def as_dict(self) -> dict:
        return {
            "expand": self.expand,
            "pad": self.pad,
            "min_conf": self.min_conf,
            "max_cites": self.max_cites,
            "fallback": self.fallback,
        }


@dataclass
class DocIndex:
    """Sentence-segmented document with a start-offset index for fast lookup."""

    text: str
    spans: list[list[int]]
    starts: list[int] = field(default_factory=list)

    @classmethod
    def build(cls, text: str) -> "DocIndex":
        spans = statement_spans(text)
        return cls(text=text, spans=spans, starts=[s for s, _ in spans])

    def sentence_window(self, start: int, end: int, pad: int = 0) -> tuple[int, int] | None:
        """The char span of the document sentences covering [start, end), padded.

        A source span can straddle a sentence boundary (the endpoint snaps to
        words, not sentences), so we take every sentence it touches, then widen
        by `pad` sentences on each side.
        """
        if not self.spans:
            return None
        first = max(bisect.bisect_right(self.starts, start) - 1, 0)
        last = first
        while last + 1 < len(self.spans) and self.spans[last + 1][0] < end:
            last += 1
        first = max(first - pad, 0)
        last = min(last + pad, len(self.spans) - 1)
        return int(self.spans[first][0]), int(self.spans[last][1])


def _overlaps(a: Sequence[int], b: Sequence[int]) -> bool:
    return a[1] > b[0] and a[0] < b[1]


def _merge(cites: list[dict]) -> list[dict]:
    """Fold citations onto overlapping document spans into one citation.

    Two answer phrases in the same statement often resolve into the same
    document sentence. Emitting it twice would double-count it in LongCite's
    precision denominator, so overlapping spans collapse and keep the best
    confidence.
    """
    if not cites:
        return []
    ordered = sorted(cites, key=lambda c: (c["source_start"], c["source_end"]))
    merged = [dict(ordered[0])]
    for c in ordered[1:]:
        prev = merged[-1]
        if c["source_start"] <= prev["source_end"]:
            prev["source_end"] = max(prev["source_end"], c["source_end"])
            prev["confidence"] = max(prev["confidence"], c["confidence"])
        else:
            merged.append(dict(c))
    return merged


def build_statements(
    *,
    document: str,
    answer: str,
    auto_spans: list[dict],
    variant: Variant,
    fallback_spans: dict[tuple[int, int], dict] | None = None,
    doc_index: DocIndex | None = None,
) -> tuple[list[dict], dict]:
    """Group the endpoint's spans into LongBench-Cite statement records.

    Returns the statements in the judge's schema plus a small coverage report
    (how many statements the probe covered, and how many the fallback rescued),
    which is the number that explains a recall difference between variants.
    """
    doc = doc_index or DocIndex.build(document)
    st_spans = statement_spans(answer)
    statements = [
        {"statement": answer[s:e], "span": [s, e], "citation": []} for s, e in st_spans
    ]

    def to_citation(source: dict) -> dict | None:
        start, end = int(source["start"]), int(source["end"])
        if variant.expand == "sentence":
            window = doc.sentence_window(start, end, variant.pad)
            if window is None:
                return None
            start, end = window
        text = document[start:end].strip()
        if not text:
            return None
        return {
            "cite": text,
            "source_start": start,
            "source_end": end,
            "confidence": float(source.get("confidence", 0.0)),
        }

    for span in auto_spans:
        source = span.get("source")
        if not source:
            continue
        if float(source.get("confidence", 0.0)) < variant.min_conf:
            continue
        cite = to_citation(source)
        if cite is None:
            continue
        a = span["answer"]
        a_span = (int(a["start"]), int(a["end"]))
        for st in statements:
            if _overlaps(a_span, st["span"]):
                st["citation"].append(cite)

    covered = sum(1 for st in statements if st["citation"])
    rescued = 0
    if variant.fallback == "explicit" and fallback_spans:
        for st in statements:
            if st["citation"]:
                continue
            resolved = fallback_spans.get(tuple(st["span"]))
            source = (resolved or {}).get("source")
            if not source:
                continue
            cite = to_citation(source)
            if cite is not None:
                st["citation"] = [cite]
                rescued += 1

    for st in statements:
        merged = _merge(st["citation"])
        merged.sort(key=lambda c: c["confidence"], reverse=True)
        st["citation"] = [
            {"cite": c["cite"], "source_start": c["source_start"],
             "source_end": c["source_end"], "confidence": round(c["confidence"], 4)}
            for c in merged[: variant.max_cites]
        ]

    coverage = {
        "n_statements": len(statements),
        "n_covered_by_probe": covered,
        "n_rescued_by_fallback": rescued,
        "n_uncited": sum(1 for st in statements if not st["citation"]),
        "n_citations": sum(len(st["citation"]) for st in statements),
    }
    return statements, coverage


# The grid swept on VAL. Deliberately small and interpretable: the only real
# knobs are how wide a citation gets, how much confidence it needs, and whether
# statements the probe skipped are rescued.
VARIANTS: tuple[Variant, ...] = (
    Variant("raw", expand="none"),
    Variant("sent"),
    Variant("sent_pad1", pad=1),
    Variant("sent_c30", min_conf=0.30),
    Variant("sent_c50", min_conf=0.50),
    Variant("sent_c30_pad1", min_conf=0.30, pad=1),
    Variant("sent_c30_max2", min_conf=0.30, max_cites=2),
    # Refinement around the val winner: is the confidence bar a plateau or a
    # spike, and does more surrounding context keep helping?
    Variant("sent_c20_pad1", min_conf=0.20, pad=1),
    Variant("sent_c40_pad1", min_conf=0.40, pad=1),
    Variant("sent_c30_pad2", min_conf=0.30, pad=2),
    Variant("sent_c30_pad1_max2", min_conf=0.30, pad=1, max_cites=2),
    Variant("sent_fb", fallback="explicit"),
    Variant("sent_c30_fb", min_conf=0.30, fallback="explicit"),
    Variant("sent_c30_pad1_fb", min_conf=0.30, pad=1, fallback="explicit"),
    Variant("explicit_only", min_conf=1.01, fallback="explicit"),
)

BY_NAME = {v.name: v for v in VARIANTS}
