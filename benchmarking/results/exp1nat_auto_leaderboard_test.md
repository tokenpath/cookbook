## Default `/v1/attributions` on LongBench-Cite — test split

| Variant | expand | pad | min_conf | max_cites | fallback | R | P | F1 | uncited stmts | p50 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| auto_sent_c30_pad1 | sentence | 1 | 0.30 | 4 | none | 0.779 | 0.916 | **0.829** | 30.7% | 1.885 |
| auto_sent_c30 | sentence | 0 | 0.30 | 4 | none | 0.780 | 0.887 | **0.819** | 30.7% | 1.885 |
| auto_explicit_only | sentence | 0 | 1.01 | 4 | explicit | 0.612 | 0.820 | **0.693** | 0.0% | 1.549 |
| auto_raw | none | 0 | 0.00 | 4 | none | 0.672 | 0.715 | **0.675** | 27.8% | 1.885 |
