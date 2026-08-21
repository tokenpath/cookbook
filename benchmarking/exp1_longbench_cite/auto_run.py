"""Exp 1-native, rerun on the shipped default endpoint instead of the heatmap.

Same design as `native_run.py` — the Anthropic Citations API writes one cited
answer per example, and every method attributes that SAME answer text, judged by
the same LongCite-ported judge — with one method swapped:

    old TokenPath row   POST /v1/attributions/heatmap  + harness-side aggregation
                        (row-norm, per-sentence mass threshold 0.30, merge)
    this run            POST /v1/attributions          with no `spans`
                        (document, question, answer -> list of attributions)

Stages, each cached so a rerun resumes:

  1. frozen answers — reused verbatim from the published run on TEST
     (`exp1nat_frozen.jsonl`); generated fresh for VAL, which the published run
     never needed.
  2. fetch — two calls per example against the default endpoint: automatic mode
     (the probe picks the phrases) and explicit-span mode over every statement
     (the fallback pool). Raw responses cached in `exp1nat_autoraw_{split}.jsonl`
     so the whole variant grid is swept without re-paying for attribution.
  3. build — post-process one cached response into citations per variant
     (see auto_attrib.py).
  4. judge + aggregate — reuses native_run's stages unchanged, so this row lands
     on exactly the same ruler as the published ones.

Discipline: the variant grid is swept on VAL and the winner is reported on TEST,
matching how the heatmap row's threshold was tuned.

    python -m benchmarking.exp1_longbench_cite.auto_run --split val --limit-per-dataset 12
    python -m benchmarking.exp1_longbench_cite.auto_run --split test --variants sent_c30
"""

from __future__ import annotations

import argparse
import json
import os
import time

import requests

from .. import config
from ..common import env
from ..common.io_utils import (append_jsonl, load_done_ids, parallel_append,
                               read_json, read_jsonl, read_jsonl_latest,
                               write_json)
from ..common.segment import statement_spans
from . import load_data, native_run
from .auto_attrib import BY_NAME, VARIANTS, DocIndex, Variant, build_statements
from .methods.base import CitedAnswer

RESULTS_DIR = native_run.RESULTS_DIR
# The published TokenPath row measured attributed tokens from the heatmap it
# already had. The default endpoint returns spans, not token offsets, but the
# billed quantity is a property of the (document, answer) pair, not of which
# endpoint asked — so the per-example counts are reused from that cache and only
# estimated for examples it never saw.
HEATMAP_CACHE = os.path.join(RESULTS_DIR, "exp1nat_cited_tokenpath.jsonl")
CHARS_PER_TOKEN = 3.8  # fallback only; measured against the cached counts below


def raw_path(split: str) -> str:
    return os.path.join(RESULTS_DIR, f"exp1nat_autoraw_{split}.jsonl")


def frozen_path(split: str) -> str:
    return (native_run.FROZEN_PATH if split == "test"
            else os.path.join(RESULTS_DIR, f"exp1nat_frozen_{split}.jsonl"))


def method_name(variant: str, split: str) -> str:
    return f"auto_{variant}" if split == "test" else f"autoval_{variant}"


# --------------------------------------------------------------------------- #
# Stage 1: frozen answers                                                     #
# --------------------------------------------------------------------------- #
def ensure_frozen(examples: list[dict], split: str, model: str) -> dict[str, str]:
    """The naturally-cited Sonnet answer per example — TEST is already on disk.

    Only the answer TEXT is written here. native_run.gen_native also emits the
    Citations API's own citations as a scored row; regenerating those for VAL
    would append val examples into the published test cache, so this path
    deliberately writes the frozen text and nothing else.
    """
    path = frozen_path(split)
    done = load_done_ids(path)
    todo = [e for e in examples if e["idx"] not in done]
    if todo:
        key = env.anthropic_key()
        if not key:
            raise SystemExit("ANTHROPIC_API_KEY required to generate frozen answers")
        api_url = config.ANTHROPIC_API_URL.rstrip("/")
        in_price, out_price = config.ANTHROPIC_PRICE.get(model, (0.0, 0.0))
        print(f"frozen[{split}]: {len(done)} cached, {len(todo)} to generate ({model})")

        def worker(e: dict) -> dict:
            data, seconds = native_run._call_citations_api(
                e["context"], e["query"], model, key, api_url)
            answer, _ = native_run._parse_native(data, e["context"])
            usage = data.get("usage", {})
            it, ot = usage.get("input_tokens") or 0, usage.get("output_tokens") or 0
            return {"idx": e["idx"], "dataset": e["dataset"], "query": e["query"],
                    "prediction": answer, "gen_model": data.get("model", model),
                    "gen_input_tokens": it, "gen_output_tokens": ot,
                    "gen_cost_usd": it / 1e6 * in_price + ot / 1e6 * out_price,
                    "gen_seconds": seconds}

        parallel_append(path, todo, worker, workers=6, desc=f"frozen:{split}")
    frozen = {r["idx"]: r["prediction"] for r in read_jsonl_latest(path)}
    return {e["idx"]: frozen[e["idx"]] for e in examples if e["idx"] in frozen}


# --------------------------------------------------------------------------- #
# Stage 2: fetch the endpoint's answer, once per example                      #
# --------------------------------------------------------------------------- #
def _post(session, url, key, payload, timeout=900, max_retries=6):
    """POST with backoff; `seconds` times only the successful attempt."""
    last = None
    for attempt in range(max_retries):
        t0 = time.perf_counter()
        try:
            resp = session.post(url, headers={"Authorization": f"Bearer {key}"},
                                json=payload, timeout=timeout)
            seconds = time.perf_counter() - t0
        except requests.RequestException as exc:
            last = exc
            time.sleep(min(2 ** attempt, 30))
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            last = RuntimeError(f"tokenpath {resp.status_code}: {resp.text[:200]}")
            retry_after = resp.headers.get("retry-after")
            time.sleep(float(retry_after)
                       if retry_after and retry_after.replace(".", "", 1).isdigit()
                       else min(2 ** attempt, 30))
            continue
        if not resp.ok:
            raise RuntimeError(
                f"tokenpath {resp.status_code} (request_id="
                f"{resp.headers.get('x-request-id')}): {resp.text[:300]}")
        return resp.json(), seconds
    raise last


def fetch_stage(examples: list[dict], frozen: dict[str, str], split: str,
                workers: int = 4, skip_fallback: bool = False) -> str:
    """Cache the automatic and explicit-span responses for every example.

    Offsets are requested in utf-32 so every index in the response slices a
    Python string directly — the same index space the harness segments in.
    """
    out = raw_path(split)
    done = load_done_ids(out)
    todo = [e for e in examples if e["idx"] not in done and e["idx"] in frozen]
    print(f"fetch[{split}]: {len(done)} cached, {len(todo)} to fetch")
    if not todo:
        return out

    key = os.environ.get("TOKENPATH_API_KEY", "")
    if not key:
        raise SystemExit("TOKENPATH_API_KEY is required")
    url = config.TOKENPATH_API_URL.rstrip("/") + "/v1/attributions"

    def worker(e: dict) -> dict:
        answer = frozen[e["idx"]]
        base = {"document": e["context"], "question": e["query"], "answer": answer,
                "offset_encoding": "utf-32"}
        session = requests.Session()
        try:
            auto, auto_s = _post(session, url, key, dict(base))
            spans = statement_spans(answer)
            fb, fb_s = ({"spans": []}, 0.0) if skip_fallback else _post(
                session, url, key, {**base, "spans": [list(s) for s in spans]})
        except Exception as exc:
            return {"idx": e["idx"], "dataset": e["dataset"],
                    "extra": {"error": str(exc)[:300]}}
        finally:
            session.close()
        return {"idx": e["idx"], "dataset": e["dataset"], "query": e["query"],
                "prediction": answer, "auto_spans": auto.get("spans", []),
                "auto_seconds": auto_s,
                "statement_spans": [list(s) for s in statement_spans(answer)],
                "fallback_spans": fb.get("spans", []), "fallback_seconds": fb_s}

    parallel_append(out, todo, worker, workers=workers, desc=f"fetch:{split}")
    failures = [r for r in read_jsonl_latest(out) if (r.get("extra") or {}).get("error")]
    if failures:
        print(f"  WARNING: {len(failures)} example(s) failed; rerun retries them. "
              f"First: {failures[0]['extra']['error'][:200]}")
    return out


# --------------------------------------------------------------------------- #
# Stage 3: build cited records per variant (offline, no API calls)            #
# --------------------------------------------------------------------------- #
def _attributed_tokens() -> dict[str, int]:
    """Per-example attributed-token counts measured by the published run."""
    counts = {}
    for r in read_jsonl_latest(HEATMAP_CACHE):
        n = (r.get("extra") or {}).get("attributed_tokens")
        if n:
            counts[r["idx"]] = int(n)
    return counts


def build_stage(variant: Variant, examples: list[dict], split: str) -> str:
    """Post-process the cached responses into judge-ready cited records."""
    by_idx = {e["idx"]: e for e in examples}
    raw = [r for r in read_jsonl_latest(raw_path(split))
           if not (r.get("extra") or {}).get("error") and r["idx"] in by_idx]
    name = method_name(variant.name, split)
    out = native_run._p(name, "cited")
    if os.path.exists(out):
        os.remove(out)  # pure post-processing: cheap to rebuild, never stale

    token_counts = _attributed_tokens()
    coverage_totals: dict[str, int] = {}
    for r in raw:
        e = by_idx[r["idx"]]
        document = e["context"]
        statements, coverage = build_statements(
            document=document,
            answer=r["prediction"],
            auto_spans=r["auto_spans"],
            variant=variant,
            fallback_spans={
                (int(s["answer"]["start"]), int(s["answer"]["end"])): s
                for s in r.get("fallback_spans", [])
            },
            doc_index=DocIndex.build(document),
        )
        for k, v in coverage.items():
            coverage_totals[k] = coverage_totals.get(k, 0) + v

        # One endpoint call is what the automatic path costs; the explicit
        # fallback is a second call over the same document, so it bills again.
        # The explicit-only arm skips the automatic call entirely.
        calls = int(variant.uses_auto) + int(variant.fallback == "explicit")
        tokens = token_counts.get(
            r["idx"], int((len(document) + len(r["prediction"])) / CHARS_PER_TOKEN))
        latency = ((r["auto_seconds"] if variant.uses_auto else 0.0)
                   + (r.get("fallback_seconds", 0.0)
                      if variant.fallback == "explicit" else 0.0))
        append_jsonl(out, CitedAnswer(
            idx=r["idx"], dataset=r["dataset"], query=r["query"],
            prediction=r["prediction"], statements=statements, method=name,
            latency_s=latency,
            cost_usd=calls * tokens / 1e6 * config.TOKENPATH_USD_PER_MTOK,
            extra={"variant": variant.as_dict(), "variant_name": variant.name,
                   "endpoint": "/v1/attributions", "api_calls": calls,
                   "attributed_tokens": tokens, "coverage": coverage,
                   "cache_signature": {"variant": variant.as_dict(),
                                       "n_auto_spans": len(r["auto_spans"])}},
        ).to_record())
    write_json(os.path.join(RESULTS_DIR, f"exp1nat_coverage_{name}.json"),
               {"variant": variant.as_dict(), "n_examples": len(raw),
                "totals": coverage_totals})
    return out


# --------------------------------------------------------------------------- #
# Stage 4: judge + aggregate (native_run's, unchanged)                        #
# --------------------------------------------------------------------------- #
def score_variant(variant: Variant, examples: list[dict], split: str) -> dict:
    build_stage(variant, examples, split)
    name = method_name(variant.name, split)
    native_run.judge_stage(name)
    summary = native_run.aggregate(name)
    cov = read_json(os.path.join(RESULTS_DIR, f"exp1nat_coverage_{name}.json"), {})
    summary["coverage"] = cov.get("totals", {})
    summary["variant"] = variant.as_dict()
    write_json(os.path.join(RESULTS_DIR, f"exp1nat_scores_{name}.json"), summary)
    return summary


def leaderboard(summaries: list[dict], split: str) -> str:
    rows = []
    for s in sorted(summaries, key=lambda x: -x["avg_reported"]["citation_f1"]):
        r, v, c = s["avg_reported"], s["variant"], s.get("coverage", {})
        uncited = (c.get("n_uncited", 0) / c["n_statements"] * 100
                   if c.get("n_statements") else 0.0)
        rows.append(
            f"| {s['method']} | {v['expand']} | {v['pad']} | {v['min_conf']:.2f} | "
            f"{v['max_cites']} | {v['fallback']} | {r['citation_recall']:.3f} | "
            f"{r['citation_precision']:.3f} | **{r['citation_f1']:.3f}** | "
            f"{uncited:.1f}% | {s['cost_latency']['latency_p50_s']} |")
    table = (
        f"## Default `/v1/attributions` on LongBench-Cite — {split} split\n\n"
        "| Variant | expand | pad | min_conf | max_cites | fallback | R | P | F1 "
        "| uncited stmts | p50 (s) |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n")
    out = os.path.join(RESULTS_DIR, f"exp1nat_auto_leaderboard_{split}.md")
    with open(out, "w") as f:
        f.write(table)
    print(table)
    print("wrote", out)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", choices=["val", "test"], default="val")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--limit-per-dataset", type=int, default=None)
    ap.add_argument("--variants", nargs="+", default=[v.name for v in VARIANTS])
    ap.add_argument("--citations-model", default=config.CITATIONS_API_MODEL)
    ap.add_argument("--fetch-workers", type=int, default=4)
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--skip-fallback", action="store_true",
                    help="fetch automatic mode only (no explicit-span pool)")
    args = ap.parse_args()

    examples = load_data.load_split(args.split, seed=args.seed, english_only=True,
                                    limit_per_dataset=args.limit_per_dataset)
    print(f"split={args.split} examples={len(examples)}")
    frozen = ensure_frozen(examples, args.split, args.citations_model)
    examples = [e for e in examples if e["idx"] in frozen]
    fetch_stage(examples, frozen, args.split, workers=args.fetch_workers,
                skip_fallback=args.skip_fallback)
    if args.fetch_only:
        return

    summaries = []
    for vname in args.variants:
        if vname not in BY_NAME:
            raise SystemExit(f"unknown variant {vname}; known: {sorted(BY_NAME)}")
        s = score_variant(BY_NAME[vname], examples, args.split)
        summaries.append(s)
        print(f"[{s['method']}] F1={s['avg_reported']['citation_f1']} "
              f"R={s['avg_reported']['citation_recall']} "
              f"P={s['avg_reported']['citation_precision']}")
    leaderboard(summaries, args.split)


if __name__ == "__main__":
    main()
