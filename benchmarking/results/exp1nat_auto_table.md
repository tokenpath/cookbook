## LongBench-Cite — the shipped `/v1/attributions` endpoint vs the published rows

Same 480 answers, same judge (`gemini-2.5-flash`), LongCite's three-dataset average.

| Method | Recall | Precision | F1 | p50 (s) | $/query | cite len |
|---|---|---|---|---|---|---|
| GPT-5.5 add-citations pass | 0.840 | 0.885 | **0.851** | 8.317 | $0.0900 | 35.43 |
| TokenPath — heatmap + tuned harness aggregation *(published)* | 0.735 | 0.938 | **0.815** | 1.605 | $0.0130 | 114.08 |
| Anthropic Citations — Sonnet-5 (native) | 0.761 | 0.915 | **0.812** | 9.93 | $0.0926 | 177.13 |
| Embedding retrieve + rerank | 0.645 | 0.630 | **0.622** | 5.185 | $0.0014 | 33.9 |
| **TokenPath `/v1/attributions` — default endpoint, tuned post-processing** | 0.779 | 0.916 | **0.829** | 1.885 | $0.0130 | 168.95 |
| TokenPath `/v1/attributions` — same, no sentence padding | 0.780 | 0.887 | **0.819** | 1.885 | $0.0130 | 71.07 |
| TokenPath `/v1/attributions` — raw spans, no post-processing | 0.672 | 0.715 | **0.675** | 1.885 | $0.0130 | 14.19 |
| TokenPath `/v1/attributions` — explicit statement spans | 0.612 | 0.820 | **0.693** | 1.549 | $0.0130 | 91.68 |

### Per-dataset F1

| Method | gov_report | hotpotqa | longbench-chat | multifieldqa_en |
|---|---|---|---|---|
| GPT-5.5 add-citations pass | 0.972 | 0.810 | 0.769 | 0.854 |
| TokenPath — heatmap + tuned harness aggregation *(published)* | 0.897 | 0.811 | 0.736 | 0.806 |
| Anthropic Citations — Sonnet-5 (native) | 0.947 | 0.732 | 0.758 | 0.807 |
| Embedding retrieve + rerank | 0.843 | 0.657 | 0.367 | 0.705 |
| **TokenPath `/v1/attributions` — default endpoint, tuned post-processing** | 0.942 | 0.730 | 0.815 | 0.797 |
| TokenPath `/v1/attributions` — same, no sentence padding | 0.940 | 0.766 | 0.752 | 0.804 |
| TokenPath `/v1/attributions` — raw spans, no post-processing | 0.850 | 0.546 | 0.631 | 0.644 |
| TokenPath `/v1/attributions` — explicit statement spans | 0.749 | 0.724 | 0.606 | 0.730 |

### What the endpoint chose to cite

| Method | statements | cited by probe | left uncited | citations |
|---|---|---|---|---|
| **TokenPath `/v1/attributions` — default endpoint, tuned post-processing** | 8654 | 5997 | 2657 (30.7%) | 6581 |
| TokenPath `/v1/attributions` — same, no sentence padding | 8654 | 5997 | 2657 (30.7%) | 8116 |
| TokenPath `/v1/attributions` — raw spans, no post-processing | 8654 | 6246 | 2408 (27.8%) | 11483 |
| TokenPath `/v1/attributions` — explicit statement spans | 8654 | 0 | 0 (0.0%) | 8654 |
