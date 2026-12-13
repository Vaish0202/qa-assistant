"""
Merge the generator's per-project outputs into one dataset file and print a
summary (markdown). Used by the "Generate dataset v2" workflow.

    python evaluation/dataset_creation/paired_injection/merge.py <folder with *.jsonl> <output.jsonl>
"""
import collections
import glob
import json
import os
import sys


def main(folder, output):
    records, stats = [], []
    for path in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        with open(path, encoding="utf-8") as f:
            records += [json.loads(line) for line in f if line.strip()]
    for path in sorted(glob.glob(os.path.join(folder, "*.stats.json"))):
        with open(path, encoding="utf-8") as f:
            stats.append(json.load(f))
    with open(output, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"## Dataset v2 (injected): {len(records)} cases\n")
    by_label = collections.Counter(r["label"] for r in records)
    print(f"bug: **{by_label['bug']}**, failed_testcase: **{by_label['failed_testcase']}**\n")
    print("| project | bug | failed_testcase | attempts | minutes | top skip reasons | error |")
    print("|---|---|---|---|---|---|---|")
    for s in stats:
        skips = sorted(s.get("skipped", {}).items(), key=lambda kv: -kv[1])[:3]
        print(f"| {s['project']} | {s['kept']['bug']} | {s['kept']['failed_testcase']} | "
              f"{s.get('attempts', 0)} | {s.get('minutes', '-')} | "
              f"{', '.join(f'{k} {v}' for k, v in skips)} | {(s.get('error') or '')[:60]} |")
    print("\n| framework | bug | failed_testcase |\n|---|---|---|")
    fw = collections.Counter((r["framework"], r["label"]) for r in records)
    for name in sorted({k[0] for k in fw}):
        print(f"| {name} | {fw[(name, 'bug')]} | {fw[(name, 'failed_testcase')]} |")
    print("\n| mutation type | count |\n|---|---|")
    for (side, mt), n in sorted(collections.Counter((r["mutation_side"], r["mutation_type"])
                                                     for r in records).items()):
        print(f"| {side}: {mt} | {n} |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])