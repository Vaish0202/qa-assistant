# Evaluation: v1 / dev split (n=155)

Cases by source: {'legacy_sample': 30, 'synthetic': 100, 'github': 25} · by label: {'failed_testcase': 78, 'bug': 77}

| Pipeline | Accuracy (95% CI) | Macro-F1 (95% CI) | Bug P / R / F1 | Failed-TC P / R / F1 | p50 time | Unparsed |
|---|---|---|---|---|---:|---:|
| hybrid (groq:openai/gpt-oss-20b) | 81.9% (75.5%–87.7%) | 0.818 (0.754–0.876) | 0.89 / 0.73 / 0.80 | 0.77 / 0.91 / 0.84 | 0.00 s | 0 |

## hybrid (groq:openai/gpt-oss-20b)

| true \ predicted | bug | failed_testcase | unparsed |
|---|---:|---:|---:|
| bug | 56 | 21 | 0 |
| failed_testcase | 7 | 71 | 0 |

| By framework | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| api | 30 | 66.7% | 0.661 |
| db | 26 | 73.1% | 0.710 |
| playwright | 32 | 96.9% | 0.965 |
| selenium | 30 | 83.3% | 0.824 |
| unit | 37 | 86.5% | 0.865 |

| By source | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| github | 25 | 64.0% | 0.571 |
| legacy_sample | 30 | 93.3% | 0.933 |
| synthetic | 100 | 83.0% | 0.829 |

LLM answered 55 of 155 cases (XGBoost confidence below 0.7).

![confusion matrix](confusion_hybrid.png)

Unparsed LLM answers count as wrong. 95% CIs from 1,000 bootstrap resamples. Groups with small n are indicative only.
