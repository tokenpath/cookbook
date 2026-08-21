## Default `/v1/attributions` on LongBench-Cite — val split

| Variant | expand | pad | min_conf | max_cites | fallback | R | P | F1 | uncited stmts | p50 (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| autoval_sent_c40_pad1 | sentence | 1 | 0.40 | 4 | none | 0.790 | 0.923 | **0.842** | 32.5% | 2.124 |
| autoval_sent_c30_pad1 | sentence | 1 | 0.30 | 4 | none | 0.794 | 0.916 | **0.842** | 31.7% | 2.124 |
| autoval_sent_c30 | sentence | 0 | 0.30 | 4 | none | 0.799 | 0.908 | **0.838** | 31.7% | 2.124 |
| autoval_sent_c30_pad1_max2 | sentence | 1 | 0.30 | 2 | none | 0.783 | 0.915 | **0.836** | 31.7% | 2.124 |
| autoval_sent_c30_pad2 | sentence | 2 | 0.30 | 4 | none | 0.788 | 0.905 | **0.833** | 31.7% | 2.124 |
| autoval_sent_c20_pad1 | sentence | 1 | 0.20 | 4 | none | 0.787 | 0.898 | **0.833** | 30.4% | 2.124 |
