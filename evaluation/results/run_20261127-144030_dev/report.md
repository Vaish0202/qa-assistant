# Evaluation: v1 / dev split (n=5)

Cases by source: {'legacy_sample': 5} · by label: {'failed_testcase': 3, 'bug': 2}

| Pipeline | Accuracy (95% CI) | Macro-F1 (95% CI) | Bug P / R / F1 | Failed-TC P / R / F1 | p50 time | Unparsed |
|---|---|---|---|---|---:|---:|
| llm (groq:openai/gpt-oss-20b) | 100.0% (100.0%–100.0%) | 1.000 (1.000–1.000) | 1.00 / 1.00 / 1.00 | 1.00 / 1.00 / 1.00 | 0.71 s | 0 |

## llm (groq:openai/gpt-oss-20b)

| true \ predicted | bug | failed_testcase | unparsed |
|---|---:|---:|---:|
| bug | 2 | 0 | 0 |
| failed_testcase | 0 | 3 | 0 |

| By framework | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| api | 1 | 100.0% | 1.000 |
| selenium | 4 | 100.0% | 1.000 |

| By source | n | Accuracy | Macro-F1 |
|---|---:|---:|---:|
| legacy_sample | 5 | 100.0% | 1.000 |

![confusion matrix](confusion_llm.png)

Unparsed LLM answers count as wrong. 95% CIs from 1,000 bootstrap resamples. Groups with small n are indicative only.
