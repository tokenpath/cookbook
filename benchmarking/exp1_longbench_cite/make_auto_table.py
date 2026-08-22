"""Render the default-endpoint rows next to the published LongBench-Cite rows.

Every row here was produced on the same 480 answers, judged by the same
`gemini-2.5-flash` port of LongCite's auto_scorer, and averaged LongCite's way
(gov_report / hotpotqa / longbench-chat; multifieldqa_en reported but excluded
from the headline). So the only thing that differs between the published
TokenPath row and the new ones is how the answer was turned into citations.
"""

from __future__ import annotations

import argparse
import os

from ..common.io_utils import read_json

RESULTS_DIR = os.path.join(os.path.dirname(__file__), "..", "results")

# (score file stem, label) — the published four, in the post's order.
PUBLISHED = [
    ("prompted", "GPT-5.5 add-citations pass"),
    ("tokenpath", "TokenPath — heatmap + tuned harness aggregation *(published)*"),
    ("citations_api", "Anthropic Citations — Sonnet-5 (native)"),
    ("embedding", "Embedding retrieve + rerank"),
]

AUTO_LABEL = {
    "auto_sent_c30_pad1": "**TokenPath `/v1/attributions` — default endpoint, tuned post-processing**",
    "auto_sent_c30": "TokenPath `/v1/attributions` — same, no sentence padding",
    "auto_raw": "TokenPath `/v1/attributions` — raw spans, no post-processing",
    "auto_explicit_only": "TokenPath `/v1/attributions` — explicit statement spans",
}

DATASETS = ["gov_report", "hotpotqa", "longbench-chat", "multifieldqa_en"]


def _load(stem: str) -> dict | None:
    return read_json(os.path.join(RESULTS_DIR, f"exp1nat_scores_{stem}.json"))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--auto", nargs="+", default=list(AUTO_LABEL))
    ap.add_argument("--out", default=os.path.join(RESULTS_DIR, "exp1nat_auto_table.md"))
    args = ap.parse_args()

    rows = [(stem, label, _load(stem)) for stem, label in PUBLISHED]
    rows += [(s, AUTO_LABEL.get(s, s), _load(s)) for s in args.auto]
    rows = [(s, l, d) for s, l, d in rows if d]

    lines = [
        "## LongBench-Cite — the shipped `/v1/attributions` endpoint vs the published rows",
        "",
        "Same 480 answers, same judge (`gemini-2.5-flash`), LongCite's "
        "three-dataset average.",
        "",
        "| Method | Recall | Precision | F1 | p50 (s) | $/query | cite len |",
        "|---|---|---|---|---|---|---|",
    ]
    for _, label, d in rows:
        r, c = d["avg_reported"], d["cost_latency"]
        lines.append(
            f"| {label} | {r['citation_recall']:.3f} | {r['citation_precision']:.3f} "
            f"| **{r['citation_f1']:.3f}** | {c['latency_p50_s']} "
            f"| ${c['usd_per_query_mean']:.4f} | {d['citation_length']['mean']} |")

    lines += ["", "### Per-dataset F1", "",
              "| Method | " + " | ".join(DATASETS) + " |",
              "|---" * (len(DATASETS) + 1) + "|"]
    for _, label, d in rows:
        cells = [f"{d['per_dataset'][ds]['citation_f1']:.3f}"
                 if ds in d["per_dataset"] else "—" for ds in DATASETS]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    cov_rows = [(l, read_json(os.path.join(RESULTS_DIR, f"exp1nat_coverage_{s}.json")))
                for s, l, _ in rows if s.startswith("auto_")]
    cov_rows = [(l, c) for l, c in cov_rows if c]
    if cov_rows:
        lines += ["", "### What the endpoint chose to cite", "",
                  "| Method | statements | cited by probe | left uncited | citations |",
                  "|---|---|---|---|---|"]
        for label, c in cov_rows:
            t = c["totals"]
            pct = t["n_uncited"] / t["n_statements"] * 100 if t["n_statements"] else 0
            lines.append(
                f"| {label} | {t['n_statements']} | {t['n_covered_by_probe']} "
                f"| {t['n_uncited']} ({pct:.1f}%) | {t['n_citations']} |")

    table = "\n".join(lines) + "\n"
    with open(args.out, "w") as f:
        f.write(table)
    print(table)
    print("wrote", args.out)


if __name__ == "__main__":
    main()
