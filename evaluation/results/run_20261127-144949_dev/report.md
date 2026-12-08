# Evaluation: v1 / dev split (n=155)

Cases by source: {'legacy_sample': 30, 'synthetic': 100, 'github': 25} · by label: {'failed_testcase': 78, 'bug': 77}

| Pipeline | Accuracy (95% CI) | Macro-F1 (95% CI) | Bug P / R / F1 | Failed-TC P / R / F1 | p50 time | Unparsed |
|---|---|---|---|---|---:|---:|
| hybrid (groq:openai/gpt-oss-20b) | 89.0% (83.9%–93.5%) | 0.890 (0.838–0.935) | 0.89 / 0.88 / 0.89 | 0.89 / 0.90 / 0.89 | 0.56 s | 0 |

## hybrid (groq:openai/gpt-oss-20b)

| true \ predicted | bug | failed_testcase | unparsed |
|---|---:|---:|---:|
| bug | 68 | 9 | 0 |
| failed_testcase | 8 | 70 | 0 |

| By framework | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| api | 30 | 83.3% | 0.833 |
| db | 26 | 73.1% | 0.710 |
| playwright | 32 | 96.9% | 0.965 |
| selenium | 30 | 100.0% | 1.000 |
| unit | 37 | 89.2% | 0.891 |

| By source | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| github | 25 | 88.0% | 0.879 |
| legacy_sample | 30 | 93.3% | 0.933 |
| synthetic | 100 | 88.0% | 0.880 |

LLM answered 79 of 155 cases (XGBoost confidence below 0.8).

![confusion matrix](confusion_hybrid.png)

Unparsed LLM answers count as wrong. 95% CIs from 1,000 bootstrap resamples. Groups with small n are indicative only.
