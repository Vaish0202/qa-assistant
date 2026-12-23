"""
Real-world test set collector (step 2.4) - the "final exam" data.

Idea (no guessing of labels):
  A CI run FAILED, and the next run of the same workflow on the same branch PASSED.
  Whatever the developer changed in between is the fix.
    - fix touched only TEST files -> label "failed_testcase"  (the test was wrong)
    - fix touched only APP files  -> label "bug"              (the product code was wrong)
    - anything else (both, CI/deps config, nothing)            -> skipped
  Same commit failing then passing = flaky -> skipped.

The model only ever sees the log of the FAILED run (and the failing test's source at that
commit), never the fix, so the label does not leak into the input.

Runs inside GitHub Actions with the read-only GITHUB_TOKEN. Writes JSONL incrementally.
Usage:
  python -u collect.py --repos pallets/flask,axios/axios --per-repo 12 --max-pages 5 --out real.jsonl
"""
import argparse, base64, json, os, re, time
from collections import Counter, defaultdict

try:
    import requests
except ImportError:            # offline self-test does not need it
    requests = None

API = "https://api.github.com"
MAX_LOG = 3000                 # same cap as the injected dataset
MAX_SNIPPET = 1500
MAX_FIX_COMMITS = 3            # fix must be small so we know what fixed it
MAX_FIX_FILES = 10

# Projects used to BUILD the training set - never collect from them (no leakage).
TRAINING_PROJECTS = {
    "jazzband/humanize", "astanin/python-tabulate", "mahmoud/boltons", "un33k/python-slugify",
    "pytoolz/toolz", "iamkun/dayjs", "vercel/ms", "blueimp/playwright-example",
}

# ------------------------------------------------------------------ file classification
DOC_RE = re.compile(r"(^|/)(docs?|changes|changelog\.d|newsfragments|\.changeset)/|"
                    r"\.(md|rst|txt|adoc)$|(^|/)(CHANGELOG|CHANGES|HISTORY|AUTHORS|NEWS)[^/]*$", re.I)
ENV_RE = re.compile(r"(^|/)\.github/|(^|/)requirements/|(^|/)(vendor|third_party|3rdparty)/|(^|/)(requirements[^/]*\.(txt|in)|setup\.(py|cfg)|pyproject\.toml|"
                    r"tox\.ini|noxfile\.py|Pipfile(\.lock)?|poetry\.lock|uv\.lock|package(-lock)?\.json|"
                    r"yarn\.lock|pnpm-lock\.yaml|pnpm-workspace\.yaml|Dockerfile|docker-compose[^/]*|Makefile|"
                    r"\.pre-commit-config\.yaml|tsconfig[^/]*\.json|(jest|vitest|playwright|cypress|babel|"
                    r"webpack|vite|rollup|eslint|\.eslintrc)[^/]*\.(c?js|mjs|ts|json)|\.nvmrc|"
                    r"\.python-version|codecov\.yml|\.gitignore|\.gitattributes)$", re.I)
TEST_RE = re.compile(r"(^|/)(tests?|__tests__|testing|e2e|cypress|playwright|spec|specs|test-data|testdata|"
                     r"__snapshots__|snapshots|_test_common|pytest[-_][\w-]+)/|\.(snap|ambr)$|"
                     r"(^|/)test_[^/]+\.py$|_test\.py$|(^|/)conftest\.py$|"
                     r"\.(test|spec|e2e|cy)\.(c?js|mjs|jsx|ts|tsx)$", re.I)


def classify_file(path):
    """-> 'doc' | 'env' | 'test' | 'app'"""
    if ENV_RE.search(path):
        return "env"
    if DOC_RE.search(path):
        return "doc"
    if TEST_RE.search(path):
        return "test"
    return "app"


def label_from_fix(paths):
    """Return (label or None, reason)."""
    kinds = {classify_file(p) for p in paths} - {"doc"}
    if not kinds:
        return None, "no_code_change"
    if "env" in kinds:
        return None, "env_change"
    if kinds == {"test"}:
        return "failed_testcase", "fix_only_tests"
    if kinds == {"app"}:
        return "bug", "fix_only_app"
    return None, "mixed_fix"


# Path pieces too generic to prove that a fix belongs to a test.
GENERIC = {"src", "lib", "libs", "test", "tests", "testing", "spec", "specs", "__tests__", "e2e",
           "packages", "package", "node", "apps", "utils", "util",
           "components", "component", "homeassistant", "snapshots", "fixtures", "conftest", "init",
           "common", "helpers", "helper", "base", "shared", "server", "client", "api", "py", "js", "ts"}


def path_tokens(path):
    """'tests/components/paperless_ngx/test_sensor.py' -> {'paperless_ngx', 'sensor', ...}"""
    toks = set()
    for part in re.split(r"[/\\]", path or ""):
        stem = re.sub(r"(\.(test|spec|e2e|cy))?\.\w+$", "", part)        # drop extensions
        stem = re.sub(r"^test_|_test$", "", stem).lower()
        for t in {stem, *re.split(r"[_\-.]", stem)} if stem else ():
            if len(t) >= 3 and t not in GENERIC:
                toks.add(t)
    return toks


def fix_is_related(fix_files, test_path, repo=""):
    """The fix must share a component/folder/file name with the failing test; otherwise the
    test probably passed for another reason (e.g. someone else fixed main).
    Words from the repo's own name (e.g. 'vite') are in every path, so they don't count."""
    if not test_path:
        return False
    repo_words = path_tokens(repo.replace("/", "_"))
    tt = path_tokens(test_path) - repo_words
    return any(tt & (path_tokens(f) - repo_words) for f in fix_files)


def refine_mixed(file_objs, failing_test_path):
    """A fix that changes app code AND test files is still a clear BUG when the tests were only
    ADDED to (new regression tests), and the failing test itself was not touched:
      - the failing test's own file is not changed, or only has added lines (no line removed/edited)
      - every changed test file has only added lines (a patch with a '-' line = a test was edited).
    Anything else is ambiguous -> skip."""
    tests = [f for f in file_objs if classify_file(f["filename"]) == "test"]
    apps = [f for f in file_objs if classify_file(f["filename"]) == "app"]
    if not apps or not tests or not failing_test_path:
        return None, "mixed_fix"
    for f in tests:
        patch = f.get("patch")
        if not patch:                                   # too large / binary: cannot prove it
            return None, "mixed_fix"
        if any(l.startswith("-") for l in patch.splitlines()):
            return None, "mixed_fix"                    # an existing test was changed
    return "bug", "fix_app_plus_new_tests"


# ------------------------------------------------------------------ log handling
TS_RE = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z ?", re.M)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
GH_CMD_RE = re.compile(r"^##\[(group|endgroup|command|section)\].*$", re.M)
RUNNER_PATH_RE = re.compile(r"/home/runner/work/[^/\s]+/[^/\s]+/|[A-Z]:\\a\\[^\\\s]+\\[^\\\s]+\\|"
                            r"/Users/runner/work/[^/\s]+/[^/\s]+/")
TIMING_RE = re.compile(r"\(\d+(\.\d+)?\s*m?s\)|\bin \d+(\.\d+)?s\b")

# Markers that prove a TEST failed (not lint / build / install).
FAIL_MARKERS = [
    ("pytest", re.compile(r"^=+ FAILURES =+$", re.M)),
    ("pytest", re.compile(r"^FAILED \S+::\S+", re.M)),
    ("pytest", re.compile(r"^=+ ERRORS =+$", re.M)),
    ("vitest", re.compile(r"^\s*FAIL\s+\S+\s+>\s+.+$", re.M)),
    ("jest", re.compile(r"^\s*● .+ › .+$", re.M)),
    ("jest", re.compile(r"^\s*FAIL\s+\S+\.(test|spec)\.\w+", re.M)),
    ("mocha", re.compile(r"^\s*\d+ failing\s*$", re.M)),
    ("playwright", re.compile(r"^\s*\d+\)\s+\[[\w-]+\]\s+›\s+.+$", re.M)),
    ("playwright", re.compile(r"^\s*✘\s+\d+\s+\[[\w-]+\]", re.M)),
    ("cypress", re.compile(r"^\s*\d+\) .+\n\s+.+:\n\s+(AssertionError|CypressError)", re.M)),
]
UI_HINT = re.compile(r"(?<![\w-])(playwright|cypress|selenium)(?![\w-])|webdriver|page\.goto\(|getByRole\(|"
                     r"page\.locator\(|cy\.get\(|toBeVisible\(", re.I)
API_HINT = re.compile(r"status_code|response\.status\b|resp\.status\b|\bHTTP/\d|"
                      r"\b(GET|POST|PUT|DELETE|PATCH) /|TestClient|supertest|toHaveStatus")


def clean_log(text):
    text = TS_RE.sub("", text)
    text = ANSI_RE.sub("", text)
    text = GH_CMD_RE.sub("", text)
    text = RUNNER_PATH_RE.sub("", text)
    text = TIMING_RE.sub("", text)
    return text


def find_runner(text):
    for name, rx in FAIL_MARKERS:
        if rx.search(text):
            return name
    return None


def extract_failure(raw):
    """From a full CI job log, return (runner, excerpt, failing_test) or (None, None, None)."""
    text = clean_log(raw)
    runner = find_runner(text)
    if not runner:
        return None, None, None
    lines = text.splitlines()

    if runner == "pytest":
        start = next((i for i, l in enumerate(lines) if re.match(r"^=+ (FAILURES|ERRORS) =+$", l)), None)
        summ = next((i for i, l in enumerate(lines) if "short test summary info" in l), None)
        failed = [l for l in lines if re.match(r"^(FAILED|ERROR) \S+::", l)]
        body = lines[start:summ] if start is not None else []
        # keep the first failure block in full, then the summary lines
        if body:
            nxt = next((i for i, l in enumerate(body[1:], 1) if re.match(r"^_{3,} .+ _{3,}$", l)
                        and i > 1), len(body))
            body = body[:nxt]
        excerpt = "\n".join(body + [""] + failed[:10])
        m = re.match(r"^(?:FAILED|ERROR) (\S+::\S+)", failed[0]) if failed else None
        failing = m.group(1) if m else None
        if not failing:                       # no summary line: use the block header / collect error
            ce = re.search(r"ERROR collecting (\S+\.py)", excerpt)
            hd = re.search(r"^_{3,} (?:ERROR at setup of )?([\w\[\]\-.]+) _{3,}$", excerpt, re.M)
            loc = re.search(r"^(\S*test\S*\.py):\d+: ", excerpt, re.M)
            if ce:
                failing = f"{ce.group(1)}::<collection>"
            elif hd:
                failing = f"{loc.group(1)}::{hd.group(1)}" if loc else f"::{hd.group(1)}"
    else:
        first = None
        for n, r in FAIL_MARKERS:
            if n == runner:
                m = r.search(text)
                if m and (first is None or m.start() < first):
                    first = m.start()
        line_no = text[:first].count("\n")
        excerpt = "\n".join(lines[max(0, line_no - 2): line_no + 60])
        failing = None
        title = None
        m = re.search(r"FAIL\s+(\S+?\.(?:test|spec)\.\w+)(?::\d+)?\s+>\s+(.+)$", excerpt, re.M)
        if m and runner in ("vitest", "jest"):                     # "FAIL path:line > describe > test"
            title = f"{m.group(1)} > {m.group(2).strip()}"
        elif runner == "jest" and "●" not in excerpt:              # "FAIL path\n<test name> > ..."
            fm = re.search(r"^\s*FAIL\s+(\S+\.(?:test|spec)\.\w+)\s*\n(.+)$", excerpt, re.M)
            if fm:
                title = f"{fm.group(1)} > {fm.group(2).strip()}"
        if title:
            failing = title
            m = None
        else:
            m = re.search(r"●\s+(.+? › .+)$", excerpt, re.M) or \
                re.search(r"\[[\w-]+\]\s+›\s+(\S+\.(?:spec|test)\.\w+:\d+:\d+\s+›\s+.+)$", excerpt, re.M) or \
                re.search(r"^\s*\d+\)\s+(.+)$", excerpt, re.M)
            if m:
                failing = m.group(1).strip()
    excerpt = re.sub(r"\n{3,}", "\n\n", excerpt).strip()
    return runner, excerpt[:MAX_LOG], failing


def guess_framework(runner, excerpt, snippet, test_path):
    blob = f"{excerpt}\n{snippet}\n{test_path or ''}"
    if runner in ("playwright", "cypress") or UI_HINT.search(blob):
        return "ui"
    if API_HINT.search(blob) or re.search(r"(^|/)(api|routes|endpoints)(/|_)", test_path or ""):
        return "api"
    return "unit"


def path_of_test(failing, excerpt):
    if failing and "::" in failing:
        return failing.split("::")[0] or None
    if failing and " > " in failing and re.search(r"\.(test|spec)\.\w+$", failing.split(" > ")[0]):
        return failing.split(" > ")[0]
    m = re.search(r"(\S+\.(?:test|spec|e2e|cy)\.(?:c?js|mjs|jsx|ts|tsx))", f"{failing or ''}\n{excerpt}")
    return m.group(1).lstrip("./") if m else None


def snippet_from(source, failing, test_path):
    """Pull the failing test's source out of the file (best effort)."""
    if not source:
        return ""
    name = None
    if failing and "::" in failing:
        name = re.split(r"[\[]", failing.split("::")[-1])[0]
    elif failing:
        name = re.split(r"›| > ", failing)[-1].strip()
    lines = source.splitlines()
    if name and test_path and test_path.endswith(".py"):
        for i, l in enumerate(lines):
            if re.match(rf"\s*(async\s+)?def {re.escape(name)}\b", l):
                ind = len(l) - len(l.lstrip())
                end = next((j for j in range(i + 1, len(lines)) if lines[j].strip()
                            and len(lines[j]) - len(lines[j].lstrip()) <= ind), len(lines))
                return "\n".join(lines[i:end])[:MAX_SNIPPET]
    if name:
        for i, l in enumerate(lines):
            if name[:60] in l:
                return "\n".join(lines[i:i + 40])[:MAX_SNIPPET]
    return ""


def describe(failing):
    if not failing:
        return ""
    name = re.split(r"›| > ", failing.split("::")[-1])[-1]
    name = re.sub(r"\[.*\]$", "", name).strip()
    name = re.sub(r"^test_?", "", name)
    return name.replace("_", " ").strip()


# ------------------------------------------------------------------ pairing failed -> next passed
EVENTS = ("push", "pull_request", "pull_request_target")
IGNORED = ("cancelled", "skipped", "action_required", "neutral", "stale", "startup_failure", None)


def pair_runs(runs, after=None):
    """runs: workflow-run dicts (any order). Yields (failed, next_passed) pairs, where
    'next' = the next DECISIVE run (success/failure; cancelled/skipped runs are ignored -
    busy projects cancel the old run when a new commit is pushed) of the same workflow,
    branch and head repo. `after`, if given, is a Counter of what followed each failure."""
    groups = defaultdict(list)
    for r in runs:
        if r.get("status") != "completed" or r.get("event") not in EVENTS:
            continue
        if r.get("conclusion") in IGNORED:
            continue
        br = r.get("head_branch") or ""
        if br.startswith(("dependabot/", "renovate/", "pre-commit-ci", "gh-readonly-queue/")):
            continue
        repo = (r.get("head_repository") or {}).get("full_name", "")
        groups[(r["workflow_id"], br, repo)].append(r)
    for g in groups.values():
        g.sort(key=lambda r: (r["created_at"], r["id"]))
        for i, a in enumerate(g):
            if a.get("conclusion") != "failure":
                continue
            b = g[i + 1] if i + 1 < len(g) else None
            if after is not None:
                after[b["conclusion"] if b else "nothing_after"] += 1
            if b and b.get("conclusion") == "success":
                yield a, b


# ------------------------------------------------------------------ GitHub API
class GH:
    def __init__(self, token):
        self.s = requests.Session()
        self.s.headers.update({"Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28"})
        if token:
            self.s.headers["Authorization"] = f"Bearer {token}"
        self.remaining = None
        self.calls = 0

    def get(self, path, raw=False, **params):
        url = path if path.startswith("http") else API + path
        for attempt in range(3):
            r = self.s.get(url, params=params or None, timeout=60, allow_redirects=True)
            self.calls += 1
            rem = r.headers.get("X-RateLimit-Remaining")
            if rem is not None and "api.github.com" in r.url:
                self.remaining = int(rem)
            if r.status_code in (502, 503, 504):
                time.sleep(5 * (attempt + 1))
                continue
            break
        if r.status_code != 200:
            return None, r.status_code
        return (r.content if raw else r.json()), 200


def fetch_failed_runs(gh, repo, since, max_pages):
    """Most recent FAILED runs (newest first) created on/after `since` (logs still downloadable)."""
    runs = []
    for page in range(1, max_pages + 1):
        data, st = gh.get(f"/repos/{repo}/actions/runs", status="failure", created=f">={since}",
                          per_page=100, page=page)
        if not data:
            print(f"  failed-runs page {page}: HTTP {st}", flush=True)
            break
        runs += data.get("workflow_runs", [])
        if len(data.get("workflow_runs", [])) < 100:
            break
    return runs


def branch_runs(gh, repo, workflow_id, branch, since):
    """All completed runs of one workflow on one branch since `since` (max 200)."""
    runs = []
    for page in (1, 2):
        data, st = gh.get(f"/repos/{repo}/actions/workflows/{workflow_id}/runs", branch=branch,
                          status="completed", created=f">={since}", per_page=100, page=page)
        if not data:
            break
        runs += data.get("workflow_runs", [])
        if len(data.get("workflow_runs", [])) < 100:
            break
    return runs


def find_pairs(gh, repo, failed, since, max_calls, after):
    """Group failed runs by (workflow, branch); fetch each group's history once (1 API call)
    and take EVERY failed->passed pair in it."""
    keys = []
    for f in failed:
        br = f.get("head_branch") or ""
        if f.get("event") not in EVENTS or br.startswith(
                ("dependabot/", "renovate/", "pre-commit-ci", "gh-readonly-queue/")):
            continue
        k = (f["workflow_id"], br)
        if k not in keys:
            keys.append(k)
    pairs, seen_ids = [], set()
    for wid, br in keys:
        if gh.calls >= max_calls:
            after["not_checked_budget"] += 1
            continue
        hist = branch_runs(gh, repo, wid, br, since)
        hist += [f for f in failed if (f["workflow_id"], f.get("head_branch") or "") == (wid, br)]
        hist = list({r["id"]: r for r in hist}.values())
        for a, b in pair_runs(hist, after):
            if a["id"] not in seen_ids:
                seen_ids.add(a["id"])
                pairs.append((a, b))
    pairs.sort(key=lambda p: p[0]["created_at"], reverse=True)
    return pairs


def job_log(gh, repo, run_id):
    """Return (job_name, raw_log) of the first failed job whose log shows a test failure."""
    data, st = gh.get(f"/repos/{repo}/actions/runs/{run_id}/jobs", per_page=100)
    if not data:
        return None, None, f"jobs_http_{st}"
    failed = [j for j in data.get("jobs", []) if j.get("conclusion") == "failure"]
    if not failed:
        return None, None, "no_failed_job"
    last = "no_test_failure_in_log"
    for j in failed[:3]:
        raw, st = gh.get(f"/repos/{repo}/actions/jobs/{j['id']}/logs", raw=True)
        if raw is None:
            last = f"log_http_{st}"          # 410/404 = logs expired
            continue
        try:
            text = raw.decode("utf-8", "replace")
        except Exception:
            continue
        if find_runner(clean_log(text)):
            return j["name"], text, None
    return None, None, last


def file_at(gh, repo, path, sha):
    data, st = gh.get(f"/repos/{repo}/contents/{path}", ref=sha)
    if not data or isinstance(data, list) or data.get("encoding") != "base64":
        return ""
    try:
        return base64.b64decode(data["content"]).decode("utf-8", "replace")
    except Exception:
        return ""


def collect_repo(gh, repo, per_repo, max_pages, out, stats, seen, min_remaining,
                 since="2000-01-01", max_calls_per_repo=400):
    kept = {"bug": 0, "failed_testcase": 0}
    cap = max(1, per_repo // 2) + 2          # keep a repo from being all one label
    budget = gh.calls + max_calls_per_repo
    failed = fetch_failed_runs(gh, repo, since, max_pages)
    after = Counter()
    pairs = find_pairs(gh, repo, failed, since, budget - 60, after)
    print(f"[{repo}] failed runs={len(failed)} failed->passed pairs={len(pairs)} "
          f"next-run={dict(after)}", flush=True)
    st = stats.setdefault(repo, {"runs": len(failed), "pairs": len(pairs), "skipped": {},
                                  "kept": kept, "after_failure": dict(after)})
    skip = lambda why: st["skipped"].__setitem__(why, st["skipped"].get(why, 0) + 1)

    for fail, ok in pairs:
        if sum(kept.values()) >= per_repo:
            break
        if gh.calls >= budget:
            st["stopped"] = "repo_call_budget"
            break
        if gh.remaining is not None and gh.remaining < min_remaining:
            print(f"  stopping: API budget low ({gh.remaining} left)", flush=True)
            st["stopped"] = "rate_limit"
            return "rate_limit"
        if fail["head_sha"] == ok["head_sha"]:
            skip("flaky_same_commit"); continue
        key = (repo, fail["head_sha"])
        if key in seen:
            skip("duplicate_pair"); continue
        seen.add(key)

        cmp, code = gh.get(f"/repos/{repo}/compare/{fail['head_sha']}...{ok['head_sha']}")
        if not cmp:
            skip(f"compare_http_{code}"); continue
        if cmp.get("status") != "ahead" or cmp.get("ahead_by", 99) > MAX_FIX_COMMITS:
            skip("not_small_forward_fix"); continue
        files = [f["filename"] for f in cmp.get("files", [])]
        if not files or len(files) > MAX_FIX_FILES:
            skip("too_many_or_no_files"); continue
        label, why = label_from_fix(files)
        mixed = label is None and why == "mixed_fix"      # decided later, once we know the failing test
        if not label and not mixed:
            skip(why); continue
        if label and kept[label] >= cap:
            skip("label_cap"); continue

        job_name, raw, err = job_log(gh, repo, fail["id"])
        if not raw:
            skip(err); continue
        runner, excerpt, failing = extract_failure(raw)
        if not excerpt or len(excerpt) < 80:
            skip("excerpt_too_short"); continue

        tpath = path_of_test(failing, excerpt)
        if mixed:
            label, why = refine_mixed(cmp.get("files", []), tpath)
            if not label:
                skip(why); continue
            if kept[label] >= cap:
                skip("label_cap"); continue
        related_files = [f for f in files if classify_file(f) == "app"] if mixed else files
        if not fix_is_related(related_files, tpath, repo):      # mixed: the APP change must relate
            skip("fix_unrelated_to_test"); continue
        source = file_at(gh, repo, tpath, fail["head_sha"]) if tpath else ""
        snippet = snippet_from(source, failing, tpath)
        kept[label] += 1
        n = sum(kept.values())
        rec = {
            "id": f"real-{repo.replace('/', '-').lower()}-{n:03d}",
            "framework": guess_framework(runner, excerpt, snippet, tpath),
            "log": excerpt,
            "stacktrace": "",
            "code_snippet": snippet,
            "description": describe(failing),
            "label": label,
            "source": "github_ci",
            "source_ref": fail["html_url"],
            "split": "test_real",
            "project": repo,
            "group": repo,
            "runner": runner,
            "failing_test": failing or "",
            "job": job_name,
            "fail_sha": fail["head_sha"],
            "fix_sha": ok["head_sha"],
            "fix_url": cmp.get("html_url", ""),
            "fix_files": files,
            "fix_commit_messages": [c["commit"]["message"].splitlines()[0][:120]
                                    for c in cmp.get("commits", [])],
            "label_reason": why,
            "event": fail["event"],
            "run_created_at": fail["created_at"],
        }
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()
        print(f"  + {label:16s} {runner:10s} {rec['framework']:4s} {failing or '?'}  "
              f"fix={','.join(files)[:90]}", flush=True)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repos", required=True, help="comma-separated owner/repo list")
    ap.add_argument("--per-repo", type=int, default=12)
    ap.add_argument("--max-pages", type=int, default=5, help="x100 most recent FAILED runs per repo")
    ap.add_argument("--days", type=int, default=80, help="only runs newer than this (GitHub deletes logs after ~90 days)")
    ap.add_argument("--max-calls-per-repo", type=int, default=400)
    ap.add_argument("--min-remaining", type=int, default=40, help="stop when API budget drops below this")
    ap.add_argument("--out", default="real_world.jsonl")
    a = ap.parse_args()

    gh = GH(os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    repos = [r.strip() for r in a.repos.split(",") if r.strip()]
    stats, seen = {}, set()
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - a.days * 86400))
    print(f"looking at failed runs since {since}", flush=True)
    with open(a.out, "a", encoding="utf-8") as out:
        for repo in repos:
            if repo in TRAINING_PROJECTS:
                print(f"[{repo}] skipped: used for training data", flush=True)
                continue
            try:
                if collect_repo(gh, repo, a.per_repo, a.max_pages, out, stats, seen,
                                a.min_remaining, since, a.max_calls_per_repo) == "rate_limit":
                    break
            except Exception as e:                       # one bad repo must not kill the run
                print(f"[{repo}] ERROR {type(e).__name__}: {e}", flush=True)
                stats.setdefault(repo, {})["error"] = str(e)[:200]
    stats_path = os.path.splitext(a.out)[0] + ".stats.json"
    with open(stats_path, "w") as f:
        json.dump({"api_calls": gh.calls, "api_remaining": gh.remaining, "repos": stats}, f, indent=2)
    print(f"done. api_calls={gh.calls} remaining={gh.remaining}", flush=True)


if __name__ == "__main__":
    main()