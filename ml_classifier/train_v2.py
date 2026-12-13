"""
Stage 1 retrain: train the classifier on MORE data and compare honestly.

    python -m ml_classifier.train_v2            # compare models, print report
    python -m ml_classifier.train_v2 --save     # ...and save the chosen model

Training data : 47 original hand-written examples (training_data.py; real_data.py is empty)
                + evaluation dataset v1 "dev" split (155 cases)
Model choice  : 5-fold cross-validation on the training data only, with
                GROUPED folds (all variants of one synthetic template, all
                cases from one GitHub repo, stay in the same fold -> no leakage)
Final check   : the frozen v1 "test" split (57 cases), never used for training
                or for choosing. Compared with the old model (McNemar test).

Always writes evaluation/results/stage1_retrain.json.
--save also replaces ml_classifier/qa_classifier_model.pkl (old one kept as
qa_classifier_model_v0.pkl) and writes ml_classifier/model_card.json.
"""
import argparse
import itertools
import json
import os
import pickle
import shutil
from datetime import datetime, timezone

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from evaluation.datasets import dataset_io
from evaluation.metrices import bootstrap_ci, classification_metrics, mcnemar_p
from ml_classifier.feature_extractor import extract_features
from ml_classifier.real_data import REAL_DATA
from ml_classifier.training_data import TRAINING_DATA

MODEL_PATH = "ml_classifier/qa_classifier_model.pkl"
OLD_BACKUP = "ml_classifier/qa_classifier_model_v0.pkl"
CARD_PATH = "ml_classifier/model_card.json"
RESULTS_PATH = "evaluation/results/stage1_retrain.json"
DATASET = "v1"
SEED = 42


# ------------------------------------------------------------------ data
def originals():
    """The 47 original hand-written examples, in the same shape as v1 records."""
    out = []
    for i, x in enumerate(TRAINING_DATA + REAL_DATA):
        out.append({"id": f"orig-{i:03d}", "log": x["logs"], "stacktrace": "",
                    "code_snippet": x["code"], "description": x["description"],
                    "label": x["label"], "source": "original", "source_ref": "",
                    "framework": "unknown"})
    return out


def group_of(r):
    """Cases that must stay together in one CV fold."""
    if r["source"] == "synthetic":                 # e.g. inject.py:server_error
        return "tpl:" + r["source_ref"]
    if r["source"] == "github":                    # gh-<owner>-<repo>-<pr>
        return "repo:" + r["id"].rsplit("-", 1)[0]
    return "one:" + r["id"]                        # legacy / original: on its own


def as_inputs(r):
    p = dataset_io.to_pipeline_input(r)
    return p["testcase_logs"], p["testcase_description"], p["testcase_code"]


def features(records):
    return np.array([extract_features(*as_inputs(r)) for r in records])


def texts(records):
    return [" ".join(as_inputs(r)) for r in records]


def labels(records):
    return np.array([1 if r["label"] == "bug" else 0 for r in records])


def to_label(y):
    return ["bug" if v == 1 else "failed_testcase" for v in y]


# ---------------------------------------------------------------- models
def make_xgb(**p):
    base = dict(n_estimators=100, max_depth=4, learning_rate=0.1,
                eval_metric="logloss", random_state=SEED, n_jobs=1)
    base.update(p)
    return XGBClassifier(**base)


def make_tfidf(C=1.0):
    return Pipeline([("tfidf", TfidfVectorizer(max_features=2000, ngram_range=(1, 2),
                                               sublinear_tf=True)),
                     ("clf", LogisticRegression(C=C, max_iter=2000, random_state=SEED))])


def cv_macro_f1(make, X, y, groups, n_splits=5):
    scores = []
    for tr, va in GroupKFold(n_splits=n_splits).split(X, y, groups):
        Xtr = [X[i] for i in tr] if isinstance(X, list) else X[tr]
        Xva = [X[i] for i in va] if isinstance(X, list) else X[va]
        m = make()
        m.fit(Xtr, y[tr])
        scores.append(f1_score(y[va], m.predict(Xva), average="macro"))
    return float(np.mean(scores)), float(np.std(scores))


XGB_GRID = {"max_depth": [2, 3, 4, 6], "n_estimators": [100, 300],
            "learning_rate": [0.05, 0.1], "min_child_weight": [1, 3]}


# ---------------------------------------------------------------- report
def evaluate(name, y_true_lbl, pred_lbl, conf=None):
    m = classification_metrics(y_true_lbl, pred_lbl)
    lo, hi = bootstrap_ci(y_true_lbl, pred_lbl, metric="macro_f1")
    row = {"model": name, "n": m["n"], "accuracy": round(m["accuracy"], 4),
           "macro_f1": round(m["macro_f1"], 4), "macro_f1_ci95": [round(lo, 4), round(hi, 4)]}
    return row


def hybrid_table(y_true_lbl, pred_lbl, conf):
    """If the model only answers when confidence >= t (rest -> LLM/human)."""
    rows = []
    for t in (0.5, 0.6, 0.7, 0.8, 0.9):
        idx = [i for i, c in enumerate(conf) if c >= t]
        acc = (sum(pred_lbl[i] == y_true_lbl[i] for i in idx) / len(idx)) if idx else None
        rows.append({"threshold": t, "handled_locally": round(len(idx) / len(conf), 3),
                     "accuracy_on_handled": None if acc is None else round(acc, 3)})
    return rows


def by_key(records, pred_lbl, key):
    out = {}
    for k in sorted({r[key] for r in records}):
        idx = [i for i, r in enumerate(records) if r[key] == k]
        yt = [records[i]["label"] for i in idx]
        yp = [pred_lbl[i] for i in idx]
        m = classification_metrics(yt, yp)
        out[k] = {"n": len(idx), "accuracy": round(m["accuracy"], 3),
                  "macro_f1": round(m["macro_f1"], 3)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--save", action="store_true", help="save the chosen model + model card")
    args = ap.parse_args()

    dev = dataset_io.load(DATASET, split="dev")
    test = dataset_io.load(DATASET, split="test")
    train = originals() + dev
    print(f"Training data: {len(train)}  ({len(train) - len(dev)} originals + {len(dev)} v1-dev)   "
          f"bug={sum(r['label'] == 'bug' for r in train)}  "
          f"failed_testcase={sum(r['label'] == 'failed_testcase' for r in train)}")
    print(f"Test data    : {len(test)}  (frozen v1-test, never used for training/choosing)\n")

    Xtr, ytr, gtr = features(train), labels(train), [group_of(r) for r in train]
    Ttr = texts(train)
    Xte, Tte = features(test), texts(test)
    yte_lbl = [r["label"] for r in test]

    # ---- 1. choose models with grouped CV (training data only)
    print("Cross-validation on training data (grouped 5-fold, macro-F1):")
    base_cv = cv_macro_f1(make_xgb, Xtr, ytr, gtr)
    print(f"  xgboost (old settings)   {base_cv[0]:.3f} ± {base_cv[1]:.3f}")

    best_p, best_cv = None, (-1, 0)
    keys = list(XGB_GRID)
    for values in itertools.product(*XGB_GRID.values()):
        p = dict(zip(keys, values))
        s = cv_macro_f1(lambda: make_xgb(**p), Xtr, ytr, gtr)
        if s[0] > best_cv[0]:
            best_p, best_cv = p, s
    print(f"  xgboost (tuned)          {best_cv[0]:.3f} ± {best_cv[1]:.3f}   {best_p}")

    best_C, tfidf_cv = None, (-1, 0)
    for C in (0.3, 1.0, 3.0, 10.0):
        s = cv_macro_f1(lambda: make_tfidf(C), Ttr, ytr, gtr)
        if s[0] > tfidf_cv[0]:
            best_C, tfidf_cv = C, s
    print(f"  tfidf + logistic reg.    {tfidf_cv[0]:.3f} ± {tfidf_cv[1]:.3f}   C={best_C}")

    # the deployed app uses the 52 engineered features -> pick between the XGBoost variants
    use_tuned = best_cv[0] > base_cv[0]
    chosen_params = best_p if use_tuned else {}
    chosen_name = "xgboost_v2_tuned" if use_tuned else "xgboost_v2"
    print(f"\nChosen for the app (by CV, not by test): {chosen_name}\n")

    # ---- 2. fit on all training data
    new = make_xgb(**chosen_params).fit(Xtr, ytr)
    tfidf = make_tfidf(best_C).fit(Ttr, ytr)
    with open(MODEL_PATH if not os.path.exists(OLD_BACKUP) else OLD_BACKUP, "rb") as f:
        old = pickle.load(f)                         # the model trained on the 47 originals

    # ---- 3. evaluate everything on the frozen test split
    old_pred = to_label(old.predict(Xte))
    new_pred = to_label(new.predict(Xte))
    new_conf = new.predict_proba(Xte).max(axis=1)
    tfidf_pred = to_label(tfidf.predict(Tte))

    rows = [evaluate(f"old xgboost ({len(train) - len(dev)} examples)", yte_lbl, old_pred),
            evaluate(f"{chosen_name} ({len(train)} examples)", yte_lbl, new_pred),
            evaluate("tfidf + logistic reg. (baseline)", yte_lbl, tfidf_pred)]
    print(f"Frozen test split (n={len(test)}):")
    print(f"  {'model':<36}{'accuracy':>9}{'macro-F1':>10}   95% CI")
    for r in rows:
        print(f"  {r['model']:<36}{r['accuracy']:>9.3f}{r['macro_f1']:>10.3f}   "
              f"[{r['macro_f1_ci95'][0]:.3f}, {r['macro_f1_ci95'][1]:.3f}]")

    def correct(pred):
        return [p == t for p, t in zip(pred, yte_lbl)]

    tests = {}
    print()
    for a_name, a, b_name, b in [("old", old_pred, "new", new_pred),
                                 ("new", new_pred, "tfidf", tfidf_pred),
                                 ("old", old_pred, "tfidf", tfidf_pred)]:
        p_val, only_a, only_b = mcnemar_p(correct(a), correct(b))
        tests[f"{a_name}_vs_{b_name}"] = {"p": round(p_val, 4), f"only_{a_name}_right": only_a,
                                          f"only_{b_name}_right": only_b}
        print(f"  McNemar {a_name:>3} vs {b_name:<5}: p = {p_val:.3f} "
              f"({'significant' if p_val < 0.05 else 'not significant'} at 0.05)   "
              f"only {a_name} right: {only_a}, only {b_name} right: {only_b}")
    p_val = tests["old_vs_new"]["p"]

    per_source = by_key(test, new_pred, "source")
    per_fw = by_key(test, new_pred, "framework")
    print("\n  New model by source   :", {k: v["accuracy"] for k, v in per_source.items()},
          "(accuracy; github has only", per_source.get("github", {}).get("n", 0), "cases)")
    print("  New model by framework:", {k: v["accuracy"] for k, v in per_fw.items()})

    hyb = hybrid_table(yte_lbl, new_pred, new_conf)
    print("\n  Hybrid routing (new model answers only if confident; the rest -> LLM):")
    print(f"  {'threshold':>9}{'handled locally':>17}{'accuracy there':>16}")
    for h in hyb:
        acc = "-" if h["accuracy_on_handled"] is None else f"{h['accuracy_on_handled']:.3f}"
        print(f"  {h['threshold']:>9}{h['handled_locally']:>17.0%}{acc:>16}")

    results = {"created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "train": {"n": len(train), "sources": "47 originals + v1 dev",
                         "bug": int(ytr.sum()), "failed_testcase": int(len(ytr) - ytr.sum())},
               "test": {"dataset": DATASET, "split": "test", "n": len(test)},
               "cv": {"xgboost_old_settings": base_cv, "xgboost_tuned": best_cv,
                      "xgboost_tuned_params": best_p, "tfidf_lr": tfidf_cv, "tfidf_C": best_C},
               "chosen": {"name": chosen_name, "params": chosen_params},
               "test_results": rows, "mcnemar": tests,
               "new_by_source": per_source, "new_by_framework": per_fw,
               "hybrid_routing": hyb}

    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    with open(RESULTS_PATH, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\nResults written to {RESULTS_PATH}")

    if not args.save:
        print("(model NOT replaced. Add --save to make the new model the app's model.)")
        return

    if not os.path.exists(OLD_BACKUP):
        shutil.copy(MODEL_PATH, OLD_BACKUP)
        print(f"\nOld model backed up to {OLD_BACKUP}")
    with open(MODEL_PATH, "wb") as f:
        pickle.dump(new, f)
    card = {"model": chosen_name, "file": MODEL_PATH, "created": results["created"],
            "features": "52 engineered features (ml_classifier/feature_extractor.py)",
            "params": {**make_xgb(**chosen_params).get_params(), "missing": None},
            "training_data": results["train"], "selection": "grouped 5-fold CV macro-F1",
            "test_metrics": rows[1], "mcnemar_vs_previous_p": p_val,
            "limitations": "Mostly synthetic data; only 7 real GitHub cases in the test split. "
                           "Dataset v2 (real execution logs) planned."}
    with open(CARD_PATH, "w", encoding="utf-8") as f:
        json.dump(card, f, indent=2, default=str)
    print(f"Saved: {MODEL_PATH}, {CARD_PATH}")


if __name__ == "__main__":
    main()git add ml_classifier/train_v2.py evaluation/results/stage1_retrain.json
git commit -m "feat: stage-1 retrain script (grouped CV, old vs new vs TF-IDF, McNemar, hybrid table) + results"
git push -u origin feat/stage1-retrain