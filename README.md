# QA Assistant — Agentic Test-Failure Triage

![CI](https://github.com/Vaish0202/qa-assistant/actions/workflows/ci.yml/badge.svg)

When an automated test fails, someone has to decide: **is the application broken, or is the test broken?**
QA Assistant answers that from the test's log and code. For a product bug it drafts a **Jira ticket** (created only after a human approves it); for a broken test it **suggests a fix**.

**Live demo:** https://qa-assistant-five.vercel.app (demo mode: tickets are simulated as `DEMO-xxxxx`, no real Jira project is touched)
· [demo video — coming soon] · [papers](#papers)

[screenshot: Analyze page] [screenshot: result + Jira approval]

---

## How it works

```mermaid
flowchart LR
    A[Test log + code] --> B[Classifier agent<br/>framework detection + XGBoost]
    B -->|bug| C[Bug handler agent<br/>LLM]
    C --> D[Jira generator agent<br/>human approval before creating]
    B -->|failed_testcase| E[Failed-test agent<br/>LLM root cause]
    E --> F[Code suggestions agent<br/>LLM fix]
```

| Agent | What it does |
|---|---|
| Classifier | Detects the framework (Selenium, Playwright, pytest, API, DB), then classifies with XGBoost on 52 engineered features (LLM fallback if no model) |
| Bug handler | Writes the bug analysis: summary, steps, expected vs actual, suggested fix |
| Jira generator | Prepares the ticket; a human approves priority/severity before it is created |
| Failed-test handler | Finds the root cause in the test (locator, wait, test data, environment) |
| Code suggestions | Produces corrected test code and best practices |

**Stack:** LangGraph · LangChain · XGBoost · FastAPI · React (Vite, Tailwind) · Jira REST API · LangSmith · Docker
**LLM:** Groq (`openai/gpt-oss-20b`)
**Storage:** SQLite locally and in CI, Amazon DynamoDB in production. One repository layer (`database/repo.py`) is selected with `DB_BACKEND=sql|dynamodb`, so no agent or API code changes between them.

---

## Deployment (AWS + Vercel)

```mermaid
flowchart LR
    U[Browser] --> V[React app<br/>Vercel]
    V -->|HTTPS + JWT| L[AWS Lambda<br/>FastAPI container + Lambda Web Adapter<br/>Function URL]
    L --> D[(DynamoDB<br/>users · projects · sessions<br/>analyses · tickets)]
    L --> G[Groq LLM]
    L --> S[LangSmith tracing]
    L --> C[CloudWatch logs<br/>7-day retention]
    GH[GitHub Actions] -->|OIDC role, no stored AWS keys| CF[AWS SAM / CloudFormation]
    CF --> L
    CF --> D
```

- **Infrastructure as code:** `deploy/template.yaml` (AWS SAM) creates the Lambda function (container image, 1536 MB, 120 s timeout), the Function URL, the five DynamoDB tables and the log group.
- **CI/CD:** the `Deploy` workflow builds the image and deploys the stack. GitHub signs in to AWS with **OIDC** (a short-lived role), so no AWS access keys are stored anywhere. A `Teardown` workflow deletes everything.
- **Cost:** designed to stay inside the AWS free tier (DynamoDB provisioned 13 RCU / 13 WCU in total, Lambda pay-per-request, short log retention).
- **Security:** JWT auth with bcrypt passwords, per-user rate limit and input-size limit on `/api/analyze`, CORS allowlist, secrets only in GitHub Secrets / Lambda environment, `.env` never committed, LangSmith hides inputs/outputs in production, and Jira tickets need human approval.

---

## Evaluation

### Summary (honest version)
1. The deployed XGBoost model was trained on hand-written, template-style failures. On **real test runs from 10 open-source projects** it scores **0.38 macro-F1**, worse than a coin flip.
2. Simply adding 4× more template data did **not** help (0.632 → 0.635, McNemar p = 1.0).
3. So we built a new dataset from **real test runs** (below). Retrained on it, models reach **≈ 0.6 macro-F1 on projects they have never seen**. Better, but it shows that a small classifier alone is not enough, which motivates the LLM + calibrated hybrid routing being evaluated next.

### Dataset v2 — paired fault injection on real projects (433 cases)
Instead of writing failures by hand, we take real open-source projects, break them on purpose, and run their real test suites:
- change one line of **application code** (e.g. `+`→`-`, `<`→`<=`, a constant, a return value) → the failing test is a **bug**
- change one line of **test code** (wrong expected value, flipped assertion, wrong exception type, wrong endpoint/locator, missing setup step) → the failure is a **failed_testcase**

The label is correct by construction, every project contributes both classes, and the logs are real runner output (pytest, Jest, Playwright).

| | bug | failed_testcase |
|---|---:|---:|
| unit (Python + JavaScript) | 175 | 169 |
| API (Flask, FastAPI) | 33 | 45 |
| UI (Playwright, real browser) | 5 | 6 |
| **Total** | **213** | **220** |

Projects: humanize, python-tabulate, boltons, python-slugify, toolz, flaskr, fastapi-task-manager, dayjs, ms, blueimp/playwright-example (all pinned to a commit).
Quality checks: only tests that pass on clean code are used; 0 duplicate logs; 0 artificial errors (NameError/SyntaxError cases are rejected); timings and file paths stripped; each mutation type is capped so no single pattern can act as a shortcut.

**Leave-one-project-out** (train on 9 projects, test on the unseen 10th):

| Model | Macro-F1 |
|---|---:|
| Deployed XGBoost (trained on templates) | 0.38 |
| XGBoost, 52 features, retrained on v2 | 0.59 |
| TF-IDF + logistic regression | 0.62 |

Code: `evaluation/dataset_creation/paired_injection/` (`check_project.py`, `generate.py`, `merge.py`), run in GitHub Actions (`check-projects.yml`, `generate-dataset.yml`), with a memory cap, process-group kill and timeouts for safety.

### In progress
- **Real-world test set:** real CI failures from public GitHub projects, labelled by how the developer fixed them (fix changed only test files → failed_testcase; only app files → bug; anything else is skipped). Never used for training. Code: `evaluation/dataset_creation/real_world/collect.py`.
- **Retrain + calibrate + compare** XGBoost vs TF-IDF vs LLM vs hybrid routing (with expected calibration error), then deploy the best one.

### Dataset v1 and Stage 1 (earlier work)
Dataset v1 has 212 cases (150 template-injected, 32 real GitHub failures, 30 hand-written), with a frozen split of 155 dev / 57 test where templates in test are never seen in dev.

| Pipeline (v1 test, n = 57) | Macro-F1 (95% CI) | Notes |
|---|---|---|
| XGBoost (deployed) | 0.632 (0.491–0.752) | < 10 ms |
| LLM, Llama 3.2 3B via Ollama (earlier version) | 0.645 (0.505–0.763) | bug recall only 0.41 |
| Hybrid (LLM when XGBoost confidence < 0.7) | 0.632 (0.501–0.751) | XGBoost was confidently wrong, so the LLM was rarely asked |
| XGBoost retrained on 4× data (Stage 1) | 0.635 | McNemar vs deployed p = 1.0 |
| TF-IDF baseline (Stage 1) | 0.732 | higher, but not statistically significant (McNemar) |

CIs: 1,000 bootstrap resamples. Key lesson: at confidence ≥ 0.9 the model was right only 60% of the time. Its confidence is **not calibrated**, so a confidence-based hybrid cannot work until it is.

### Generated text — Jira drafts and fix suggestions
30 cases (15 bug, 15 failed); generator `openai/gpt-oss-20b` (Groq), judged by a model from a different family (rubric 1–5: correctness, groundedness, actionability) plus a rule-based check (`grounding.py`) that flags exception names, status codes, names and paths not present in the input.

| Output | Correctness | Groundedness | Actionability | Outputs with ≥ 1 invented fact (judge / rule check) |
|---|---:|---:|---:|---:|
| Jira drafts | 5.00 | 4.60 | 4.87 | 20% / 20% |
| Fix suggestions | 5.00 | 5.00 | 5.00 | 0% / 0% |

These are preliminary: the judge is **not yet validated against human labels**, and scores near 5 partly reflect that the agent is told the correct branch.

### Observability (LangSmith)
Each of the 5 agents is a traced run tagged `agent:<name>` with metadata (run id, framework, classification, model). `/api/analyze` returns `trace_run_id`.

![LangSmith trace](docs/images/tracing.png)

### CI
Every push/PR runs `pytest` and a **regression gate**: XGBoost macro-F1 on the frozen v1 test split must not drop more than 3 points below `evaluation/baseline.json`. No LLM calls or API keys are needed in CI.

---

## Run it locally

```bash
git clone https://github.com/Vaish0202/qa-assistant.git
cd qa-assistant
python -m venv venv && venv\Scripts\activate      # Windows (Linux/macOS: source venv/bin/activate)
pip install -r requirements.txt
cp .env.example .env                               # fill in your keys
uvicorn main:app --reload                          # API docs: http://localhost:8000/docs
cd frontend && npm install && npm run dev          # http://localhost:5173
```

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY`, `GROQ_MODEL` | LLM (Groq) |
| `DB_BACKEND` | `sql` (SQLite, default) or `dynamodb` |
| `JWT_SECRET` | Signing key for login tokens |
| `ALLOWED_ORIGINS` | Frontend URLs allowed by CORS (no trailing `/`) |
| `DEMO_MODE` | `true` = simulate Jira tickets |
| `ANALYZE_RATE_LIMIT`, `MAX_INPUT_CHARS` | Abuse limits |
| `JIRA_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY` | Real Jira integration |
| `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Tracing |

Frontend: set `VITE_API_URL` to the backend URL (no trailing `/`).

## Reproduce the evaluation

```bash
# tests + CI gate
python -m pytest tests -q
python -m evaluation.ci_gate

# dataset v1 + classification
python -m evaluation.run --dataset v1 --split test --pipeline all --threshold 0.7

# Stage 1 retrain comparison (writes evaluation/results/stage1_retrain.json)
python ml_classifier/train_v2.py

# generated-text evaluation
python -m evaluation.generation.generate --n 30
python -m evaluation.generation.judge
```

Dataset v2 and the real-world set are built in GitHub Actions: **Actions → Generate dataset v2** and **Actions → Collect real-world test set** (download the artifact when finished).

## Limitations
- Dataset v2 is still injected faults (real projects and real runners, but artificial one-line changes); the real-world CI set is meant to check how far that transfers.
- Few UI cases (11) and few API bug cases for one project; results per framework are indicative only.
- v1 test set is small (n = 57), so its confidence intervals are wide.
- XGBoost confidence is not calibrated yet.
- The LLM judge has not been validated against human ratings.
- Single author designed the features, templates and mutation operators.

## Roadmap
- Real-world CI test set (in progress)
- Calibrate the classifier (ECE, temperature/Platt scaling) and re-test hybrid routing
- Compare XGBoost vs TF-IDF vs LLM vs hybrid on held-out projects + real-world set; deploy the best
- Human validation of the judge (Cohen's κ)
- Demo video and screenshots

## Papers
- QA Assistant: An Agentic AI System for Intelligent Test Failure Classification and Automated Bug Diagnosis — https://doi.org/10.5281/zenodo.22793445
- When to Use ML, LLM, or Hybrid Approaches for Software Test Failure Classification: A Framework-Aware Comparative Study — https://doi.org/10.5281/zenodo.22902516 (a corrected version is in preparation; some numbers in it are superseded by the evaluation above)