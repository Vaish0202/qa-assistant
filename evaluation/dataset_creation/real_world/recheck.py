"""
Re-apply the CURRENT labelling rules of collect.py to an already-collected real_world.jsonl
(no GitHub calls). Use it after the rules improve, instead of re-running the whole collection.

  python recheck.py real_world.jsonl --out real_world.clean.jsonl

Each record is re-parsed from its stored log and fix files; it is dropped (with a reason) if
  - the fix is no longer a clean test-only / app-only change,
  - the fix is not related to the failing test (these go to a review CSV for a person),
  - the same failing test was already kept (one case per test).
"""
import argparse, collections, csv, json, re
from collect import (extract_failure, label_from_fix, fix_is_related, path_of_test,
                     guess_framework, describe)


def recheck(records):
    kept, dropped, seen, review = [], collections.Counter(), set(), []
    for r in records:
        label, why = label_from_fix(r["fix_files"])
        if not label:
            dropped[why] += 1
            continue
        runner, _, failing = extract_failure(r["log"])
        failing = failing or r.get("failing_test") or ""
        tpath = path_of_test(failing, r["log"])
        if not fix_is_related(r["fix_files"], tpath, r["project"]):
            dropped["fix_unrelated_to_test"] += 1
            review.append(dict(r, label=label, failing_test=failing))   # a human may still accept it
            continue
        key = (r["project"], re.sub(r"\[.*\]$", "", failing))
        if key in seen:
            dropped["same_test_again"] += 1
            continue
        seen.add(key)
        kept.append(dict(r, label=label, label_reason=why, failing_test=failing,
                         runner=runner or r["runner"],
                         description=describe(failing) or r.get("description", ""),
                         framework=guess_framework(runner, r["log"], r["code_snippet"], tpath)))
    return kept, dropped, review


def write_review(review, path):
    """Borderline cases: a person reads the commit message + fix files + log and answers yes/no."""
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["id", "keep (yes/no)", "label", "failing_test", "fix_files", "fix_commit_messages",
                    "fix_url", "log_start"])
        for r in review:
            w.writerow([r["id"], "", r["label"], r["failing_test"], " | ".join(r["fix_files"]),
                        " | ".join(r["fix_commit_messages"]), r["fix_url"], r["log"][:600]])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--out", default="real_world.clean.jsonl")
    a = ap.parse_args()
    recs = [json.loads(l) for l in open(a.path, encoding="utf-8")]
    kept, dropped, review = recheck(recs)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in kept:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"in {len(recs)}  kept {len(kept)}  {dict(collections.Counter(r['label'] for r in kept))}")
    print("dropped:", dict(dropped))
    rpath = a.out.replace(".jsonl", ".review.csv")
    write_review(review, rpath)
    print(f"review: {len(review)} borderline cases -> {rpath}")