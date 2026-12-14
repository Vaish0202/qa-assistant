"""
Check one project from projects.json: clone it at the pinned commit, run its
setup, run its tests ONCE on clean code, and record which tests pass.

Only tests that pass on clean code are used later by the dataset generator:
then any failure after a mutation is caused by that mutation.

    python evaluation/dataset_creation/paired_injection/check_project.py --project humanize
    python evaluation/dataset_creation/paired_injection/check_project.py --list

Runs third-party code: meant for GitHub Actions (no secrets, read-only token),
not for your laptop. Writes out/<name>.json (summary + list of passing tests).
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECTS = os.path.join(HERE, "projects.json")


def load_projects():
    with open(PROJECTS, encoding="utf-8") as f:
        return {p["name"]: p for p in json.load(f)["projects"]}


def sh(cmd, cwd, timeout, mem_mb=None):
    """Run a bash command in its own process group; return (exit code, output).
    On timeout the WHOLE group is killed (no leftover child processes).
    mem_mb caps memory (ulimit -v) so a runaway test cannot crash the machine."""
    if mem_mb:
        cmd = f"ulimit -v {int(mem_mb) * 1024}; {cmd}"
    p = subprocess.Popen(["bash", "-c", cmd], cwd=cwd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, errors="replace",
                         start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
        return p.returncode, out or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, _ = p.communicate()
        return 124, (out or "") + f"\n[timeout after {timeout}s]"


def clone(repo, work):
    """Shallow, pinned clone (optionally sparse) into work/<dir>."""
    dest = os.path.join(work, repo["dir"])
    if os.path.isdir(os.path.join(dest, ".git")):
        return
    os.makedirs(dest, exist_ok=True)
    steps = ["git init -q", f"git remote add origin {repo['url']}"]
    if repo.get("sparse"):
        steps += ["git sparse-checkout init --cone",
                  "git sparse-checkout set " + " ".join(repo["sparse"])]
    steps += [f"git fetch -q --depth 1 --filter=blob:none origin {repo['sha']}",
              "git checkout -q FETCH_HEAD"]
    for s in steps:
        code, out = sh(s, dest, 600)
        if code != 0:
            raise RuntimeError(f"git failed in {repo['dir']}: {s}\n{out[-2000:]}")


# --------------------------------------------------------- result parsers
# Each parser returns {test_id: (status, message)}; status is
# "passed" | "failed" | "skipped" and message is the failure text ("" if none).
def parse_pytest_junit(path):
    out = {}
    for tc in ET.parse(path).getroot().iter("testcase"):
        tid = f"{tc.get('classname', '')}::{tc.get('name', '')}"
        bad = tc.find("failure")
        if bad is None:
            bad = tc.find("error")
        if bad is not None:
            msg = (bad.get("message") or "")
            text = (bad.text or "")
            out[tid] = ("failed", (msg + "\n" + text).strip())
        elif tc.find("skipped") is not None:
            out[tid] = ("skipped", "")
        else:
            out[tid] = ("passed", "")
    return out


def parse_jest_json(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}
    for file_result in data.get("testResults", []):
        fname = os.path.basename(file_result.get("name", ""))
        for a in file_result.get("assertionResults", []):
            status = a.get("status")
            st = "passed" if status == "passed" else "failed" if status == "failed" else "skipped"
            out[f"{fname}::{a.get('fullName', a.get('title', ''))}"] = (
                st, "\n".join(a.get("failureMessages") or []).strip())
        if not file_result.get("assertionResults") and file_result.get("status") == "failed":
            out[f"{fname}::<file failed to run>"] = ("failed", (file_result.get("message") or "").strip())
    return out


def parse_playwright_json(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    out = {}

    def walk(suite, prefix):
        title = suite.get("title", "")
        here = f"{prefix} > {title}" if prefix and title else (title or prefix)
        for spec in suite.get("specs", []):
            for t in spec.get("tests", []):
                results = t.get("results", [])
                last = results[-1] if results else {}
                status = last.get("status", "skipped")
                st = "passed" if status == "passed" else "skipped" if status == "skipped" else "failed"
                errs = [e.get("message", "") for e in (last.get("errors") or [])] or \
                       [(last.get("error") or {}).get("message", "")]
                key = f"{spec.get('file', '')}::{here} > {spec.get('title', '')}"
                out[key] = (st, "\n".join(e for e in errs if e).strip())
        for child in suite.get("suites", []):
            walk(child, here)

    for s in data.get("suites", []):
        walk(s, "")
    return out


PARSERS = {"pytest-junit": parse_pytest_junit, "jest-json": parse_jest_json,
           "playwright-json": parse_playwright_json}


def run_tests(project, work, results_path, timeout=900, mem_mb=None):
    """Run the project's test command.
    Returns ({test_id: (status, message)}, exit code, output, seconds)."""
    if os.path.exists(results_path):
        os.remove(results_path)
    cmd = project["test"].replace("{results}", results_path)
    start = time.time()
    code, out = sh(cmd, work, timeout, mem_mb)
    secs = round(time.time() - start, 1)
    statuses = {}
    if os.path.exists(results_path) and os.path.getsize(results_path) > 0:
        try:
            statuses = PARSERS[project["results"]](results_path)
        except Exception as e:                                  # broken results file
            out += f"\n[could not parse results: {e}]"
    return statuses, code, out, secs


def check(project, base):
    work = os.path.join(base, "work", project["name"])
    os.makedirs(work, exist_ok=True)
    report = {"name": project["name"], "group": project["group"],
              "framework": project["framework"], "license": project["license"],
              "ok": False, "stage": "clone"}
    try:
        for repo in project["repos"]:
            clone(repo, work)
        report["stage"] = "setup"
        for cmd in project["setup"]:
            code, out = sh(cmd, work, 1800)
            if code != 0:
                report["error"] = f"setup failed: {cmd}\n{out[-3000:]}"
                return report
        report["stage"] = "tests"
        results_path = os.path.join(base, "work", f"{project['name']}-results")
        statuses, code, out, secs = run_tests(project, work, results_path)
        passed = sorted(t for t, (st, _) in statuses.items() if st == "passed")
        failed = sorted(t for t, (st, _) in statuses.items() if st == "failed")
        report.update({"seconds": secs, "exit_code": code, "n_tests": len(statuses),
                       "n_passed": len(passed), "n_failed": len(failed),
                       "n_skipped": len(statuses) - len(passed) - len(failed),
                       "passing_tests": passed, "failing_tests_on_clean_code": failed,
                       "output_tail": out[-1500:]})
        report["ok"] = len(passed) >= 5           # usable: enough tests pass on clean code
        if not report["ok"]:
            report["error"] = "fewer than 5 tests pass on clean code"
        report["stage"] = "done"
    except Exception as e:
        report["error"] = str(e)[-3000:]
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project")
    ap.add_argument("--list", action="store_true", help="print project names as JSON")
    ap.add_argument("--only", default="", help="with --list: comma-separated subset (empty = all)")
    ap.add_argument("--base", default=os.getcwd(), help="folder for work/ and out/")
    args = ap.parse_args()

    projects = load_projects()
    if args.list:
        wanted = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = [n for n in wanted if n not in projects]
        if unknown:
            sys.exit(f"unknown project(s) {unknown}; choose from {sorted(projects)}")
        print(json.dumps(sorted(wanted or projects)))
        return
    if args.project not in projects:
        sys.exit(f"unknown project {args.project!r}; choose from {sorted(projects)}")

    report = check(projects[args.project], args.base)
    os.makedirs(os.path.join(args.base, "out"), exist_ok=True)
    with open(os.path.join(args.base, "out", f"{args.project}.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    status = "OK " if report["ok"] else "BAD"
    print(f"[{status}] {report['name']}: stage={report['stage']} "
          f"tests={report.get('n_tests')} passed={report.get('n_passed')} "
          f"failed={report.get('n_failed')} time={report.get('seconds')}s")
    if report.get("error"):
        print(report["error"])


if __name__ == "__main__":
    main()