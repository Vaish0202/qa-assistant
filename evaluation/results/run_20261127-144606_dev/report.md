# Evaluation: v1 / dev split (n=155)

Cases by source: {'legacy_sample': 30, 'synthetic': 100, 'github': 25} · by label: {'failed_testcase': 78, 'bug': 77}

| Pipeline | Accuracy (95% CI) | Macro-F1 (95% CI) | Bug P / R / F1 | Failed-TC P / R / F1 | p50 time | Unparsed |
|---|---|---|---|---|---:|---:|
| hybrid (groq:openai/gpt-oss-20b) | 73.5% (66.5%–80.0%) | 0.732 (0.658–0.798) | 0.80 / 0.62 / 0.70 | 0.69 / 0.85 / 0.76 | 0.00 s | 0 |

## hybrid (groq:openai/gpt-oss-20b)

| true \ predicted | bug | failed_testcase | unparsed |
|---|---:|---:|---:|
| bug | 48 | 29 | 0 |
| failed_testcase | 12 | 66 | 0 |

| By framework | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| api | 30 | 60.0% | 0.598 |
| db | 26 | 69.2% | 0.660 |
| playwright | 32 | 96.9% | 0.965 |
| selenium | 30 | 83.3% | 0.824 |
| unit | 37 | 59.5% | 0.584 |

| By source | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| github | 25 | 60.0% | 0.540 |
| legacy_sample | 30 | 80.0% | 0.792 |
| synthetic | 100 | 75.0% | 0.744 |

LLM answered 16 of 155 cases (XGBoost confidence below 0.6).

![confusion matrix](confusion_hybrid.png)

Unparsed LLM answers count as wrong. 95% CIs from 1,000 bootstrap resamples. Groups with small n are indicative only.
