"""
Dataset v2 generator: PAIRED FAULT INJECTION on real projects.

For one project from projects.json:
  1. clone + set up (pinned commit), run its tests once -> tests passing on clean code
  2. repeatedly make ONE small change, run the tests, then undo the change:
       - change APPLICATION code (operator, constant, return value, condition)
             -> a passing test now fails  -> label "bug"
       - change TEST code only (expected value, assertion, locator, URL, setup line)
             -> a passing test now fails  -> label "failed_testcase"
  3. save each kept failure as one dataset record (real runner output as "log")

Labels are correct by construction: we know which side we broke.

    python evaluation/dataset_creation/paired_injection/generate.py --project humanize
    python evaluation/dataset_creation/paired_injection/generate.py --project humanize --per-class 25 --max-minutes 30

Runs third-party code: meant for GitHub Actions (no secrets), not your laptop.
Writes out/<project>.jsonl (records) and out/<project>.stats.json.
"""
import argparse
import ast
import glob
import hashlib
import json
import os
import random
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_project import check, load_projects, run_tests  # noqa: E402

MAX_LOG = 3000          # characters of runner output kept per record
MAX_SNIPPET = 60        # lines of test code kept per record
# errors that mean our test edit broke the test file itself (unrealistic)
ARTIFACT_ERRORS = re.compile(r"NameError|ReferenceError|SyntaxError|IndentationError|is not defined")


# ============================================================ helpers
def mask_strings(line):
    """Same-length copy of `line` with string contents and comments replaced by
    spaces, so operator/number searches never touch text inside quotes."""
    out, quote, i = [], None, 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                out.append("  ")
                i += 2
                continue
            if c == quote:
                quote = None
                out.append(c)
            else:
                out.append(" ")
        elif c in "\"'`":
            quote = c
            out.append(c)
        elif c == "#" or line.startswith("//", i):
            out.append(" " * (len(line) - i))
            break
        else:
            out.append(c)
        i += 1
    return "".join(out)[:len(line)].ljust(len(line))


def is_code_line(line):
    s = line.strip()
    return bool(s) and not s.startswith(("#", "//", "*", "/*", '"""', "'''", "import ", "from ", "export ", "@"))


def lang_of(path):
    return "py" if path.endswith(".py") else "js"


def files_for(project, work, which):
    files = []
    for g in project[f"{which}_globs"]:
        files += glob.glob(os.path.join(work, g), recursive=True)
    excl = project.get(f"{which}_exclude", [])
    files = [f for f in sorted(set(files))
             if not any(glob.fnmatch.fnmatch(os.path.basename(f), e) for e in excl)]
    if which == "app":          # never mutate tests through the app globs
        tests = set(files_for(project, work, "test"))
        files = [f for f in files if f not in tests and "/test" not in f.replace(work, "")]
    return files


# ============================================================ mutators
# Each mutator: (name, kind, function(line, lang) -> list of new lines)
def _replace_at(line, start, end, new):
    return line[:start] + new + line[end:]


def m_arith(line, lang):
    masked, out = mask_strings(line), []
    for a, b in ((" + ", " - "), (" - ", " + "), (" * ", " // " if lang == "py" else " / ")):
        i = masked.find(a)
        if i >= 0:
            out.append(_replace_at(line, i, i + len(a), b))
    return out


def m_compare(line, lang):
    masked, out = mask_strings(line), []
    pairs = (("<=", "<"), (">=", ">"), ("===", "!=="), ("!==", "==="), ("==", "!="), ("!=", "=="),
             (" < ", " <= "), (" > ", " >= "))
    for a, b in pairs:
        i = masked.find(a)
        if i >= 0 and not (a == "==" and masked[i:i + 3] in ("===",)) and \
                not (a in ("==", "!=") and lang == "js" and masked[i:i + 3] in ("===", "!==")):
            out.append(_replace_at(line, i, i + len(a), b))
            break
    return out


def m_boolean(line, lang):
    masked = mask_strings(line)
    pairs = ((" and ", " or "), (" or ", " and ")) if lang == "py" else ((" && ", " || "), (" || ", " && "))
    for a, b in pairs:
        i = masked.find(a)
        if i >= 0:
            return [_replace_at(line, i, i + len(a), b)]
    return []


def m_constant(line, lang):
    masked = mask_strings(line)
    for m in re.finditer(r"(?<![\w.])(\d+)(?![\w.])", masked):
        n = int(line[m.start():m.end()])
        return [_replace_at(line, m.start(), m.end(), str(n + 1 if n != 1 else 2))]
    for a, b in (("True", "False"), ("False", "True"), ("true", "false"), ("false", "true")):
        m = re.search(rf"\b{a}\b", masked)
        if m:
            return [_replace_at(line, m.start(), m.end(), b)]
    return []


def m_return(line, lang):
    if lang == "py":
        m = re.match(r"^(\s*)return\s+(?!None\b)(.+)$", line)
        return [f"{m.group(1)}return None"] if m else []
    m = re.match(r"^(\s*)return\s+(?!undefined\b)([^;]+);?\s*$", line)
    return [f"{m.group(1)}return undefined;"] if m else []


def m_negate_if(line, lang):
    if lang == "py":
        m = re.match(r"^(\s*)(if|elif)\s+(.+):\s*$", line)
        return [f"{m.group(1)}{m.group(2)} not ({m.group(3)}):"] if m else []
    m = re.match(r"^(\s*)(?:\}\s*else\s+)?if\s*\((.+)\)\s*(\{?)\s*$", line)
    if m:
        prefix = line[:line.index("if")]
        return [f"{prefix}if (!({m.group(2)})) {m.group(3)}".rstrip()]
    return []


# ---- test-side mutators (only applied to test files)
def natural_variant(text):
    """A realistic small change to a string a developer might mistype or leave
    outdated (no artificial markers a model could memorise)."""
    if re.search(r"\d", text):                                   # bump the last digit
        i = max(k for k, ch in enumerate(text) if ch.isdigit())
        return text[:i] + str((int(text[i]) + 1) % 10) + text[i + 1:]
    if len(text) > 3 and text.endswith("s"):
        return text[:-1]
    if len(text) > 3 and text[-1].isalpha():
        return text + "s"
    if text[:1].isalpha():
        return text[0].swapcase() + text[1:]
    return text + "_"

EXCEPTIONS = ["ValueError", "TypeError", "KeyError", "IndexError", "AttributeError",
              "RuntimeError", "LookupError", "OverflowError"]

ASSERT_PY = re.compile(r"\bassert\b|assert[A-Z]\w*\(|pytest\.approx")
ASSERT_JS = re.compile(r"\bexpect\(|\bassert[.(]")


def _is_assert(line, lang):
    return bool((ASSERT_PY if lang == "py" else ASSERT_JS).search(line))


def t_expected_number(line, lang):
    if not _is_assert(line, lang):
        return []
    masked = mask_strings(line)
    nums = list(re.finditer(r"(?<![\w.])(\d+)(?![\w.])", masked))
    if not nums:
        return []
    m = nums[-1]                                     # the expected value is usually last
    n = int(line[m.start():m.end()])
    return [_replace_at(line, m.start(), m.end(), str(n + 1))]


def t_expected_string(line, lang):
    if not _is_assert(line, lang):
        return []
    strs = list(re.finditer(r"(['\"])([^'\"\\]{1,80})\1", line))
    if not strs:
        return []
    m = strs[-1]
    return [_replace_at(line, m.start(2), m.end(2), natural_variant(m.group(2)))]


def t_flip_assert(line, lang):
    masked = mask_strings(line)
    if lang == "py":
        m = re.search(r"\bassert\b.*?(==|!=| is not | is | in | not in )", masked)
        if m:
            a = m.group(1)
            b = {"==": "!=", "!=": "==", " is ": " is not ", " is not ": " is ",
                 " in ": " not in ", " not in ": " in "}[a]
            return [_replace_at(line, m.start(1), m.end(1), b)]
        m = re.search(r"\b(assertTrue|assertFalse|assertEqual|assertNotEqual)\(", line)
        if m:
            b = {"assertTrue": "assertFalse", "assertFalse": "assertTrue",
                 "assertEqual": "assertNotEqual", "assertNotEqual": "assertEqual"}[m.group(1)]
            return [_replace_at(line, m.start(1), m.end(1), b)]
        return []
    for a, b in ((".not.to", ".to"), (".toBe(", ".not.toBe("), (".toEqual(", ".not.toEqual("),
                 (".toStrictEqual(", ".not.toStrictEqual("), (".toBeTruthy()", ".toBeFalsy()"),
                 (".toBeFalsy()", ".toBeTruthy()"), (".toHaveText(", ".not.toHaveText("),
                 (".toBeVisible()", ".toBeHidden()"), (".toHaveCount(", ".not.toHaveCount(")):
        i = line.find(a)
        if i >= 0:
            return [_replace_at(line, i, i + len(a), b)]
    return []


def t_wrong_exception(line, lang):
    if lang == "py":
        m = re.search(r"(pytest\.raises|assertRaises)\(\s*(\w+)", line)
        if m:
            options = [e for e in EXCEPTIONS if e != m.group(2)]
            # deterministic but varied choice (no single exception name becomes a giveaway)
            new = options[int(hashlib.md5(line.encode()).hexdigest(), 16) % len(options)]
            return [_replace_at(line, m.start(2), m.end(2), new)]
        return []
    i = line.find(".toThrow(")
    return [_replace_at(line, i, i + len(".toThrow("), ".not.toThrow(")] if i >= 0 else []


def t_wrong_endpoint(line, lang):
    m = re.search(r"\.(get|post|put|patch|delete)\(\s*f?(['\"])(/[^'\"]*)\2", line)
    if not m:
        return []
    path = m.group(3)
    trail = "/" if path.endswith("/") and len(path) > 1 else ""
    core = path.rstrip("/")
    head, _, last = core.rpartition("/")
    if not last or last.startswith("{"):
        return []
    return [_replace_at(line, m.start(3), m.end(3), f"{head}/{natural_variant(last)}{trail}")]


def t_wrong_locator(line, lang):
    m = re.search(r"(getByTestId|getByPlaceholder|getByText|getByLabel|locator)\(\s*(['\"])([^'\"]+)\2", line)
    if m:
        return [_replace_at(line, m.start(3), m.end(3), natural_variant(m.group(3)))]
    m = re.search(r"getByRole\([^)]*name:\s*(['\"])([^'\"]+)\1", line)
    if m:
        return [_replace_at(line, m.start(2), m.end(2), natural_variant(m.group(2)))]
    return []


def t_drop_setup(line, lang):
    """Remove one ACTION line (a call like client.post(...), page.click(), db.commit())
    -> the test misses a step. Never removes assignments/declarations (that would
    only create an artificial NameError) or continuation lines."""
    s = line.strip()
    if _is_assert(line, lang) or s.startswith((".", ")", "}", "]", ",", "def ", "class ", "return", "with ",
                                                "for ", "if ", "elif ", "else", "try", "except", "test(", "it(",
                                                "describe(", "const ", "let ", "var ", "async ", "expect(")):
        return []
    call = r"^(await\s+)?[A-Za-z_][\w.\[\]'\"]*\(.*\)\s*;?\s*$"   # a single call statement
    before_call = mask_strings(s).split("(", 1)[0]          # "x = f()" is an assignment, "f(a=1)" is not
    if not re.match(call, s) or re.search(r"(?<![=!<>])=(?!=)", before_call):
        return []
    if not re.search(r"\.(post|put|patch|delete|add|insert|create|fill|click|press|type|check|goto|"
                     r"set\w*|append|update|commit|execute|login|register|save|push|reset)\(", s):
        return []
    return [""]                                  # step deleted (blank line keeps line numbers)


APP_MUTATORS = [("arith_operator", m_arith), ("comparison_operator", m_compare),
                ("boolean_operator", m_boolean), ("constant_value", m_constant),
                ("return_value", m_return), ("negated_condition", m_negate_if)]
TEST_MUTATORS = [("wrong_expected_number", t_expected_number), ("wrong_expected_string", t_expected_string),
                 ("flipped_assertion", t_flip_assert), ("wrong_exception", t_wrong_exception),
                 ("wrong_endpoint", t_wrong_endpoint), ("wrong_locator", t_wrong_locator),
                 ("missing_setup_step", t_drop_setup)]


def candidates(files, mutators, rng):
    """All possible one-line mutations, interleaved by mutator type for variety."""
    by_type = {name: [] for name, _ in mutators}
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().split("\n")
        except (UnicodeDecodeError, OSError):
            continue
        lang = lang_of(path)
        for no, line in enumerate(lines):
            if not is_code_line(line) or len(line) > 200:
                continue
            for name, fn in mutators:
                for new in fn(line, lang):
                    if new != line:
                        by_type[name].append((path, no, line, new, name))
    for v in by_type.values():
        rng.shuffle(v)
    order, queues = [], [q for q in by_type.values() if q]
    while queues:                                    # round-robin over mutator types
        for q in list(queues):
            order.append(q.pop())
            if not q:
                queues.remove(q)
    return order


# ============================================================ records
def snippet_for(test_id, test_files, lang_hint):
    """Source of the failing test (read while the mutation is still applied)."""
    name = test_id.split("::")[-1]
    name = re.sub(r"\[.*\]$", "", name)                       # pytest params
    title = name.split(" > ")[-1] if " > " in name else name
    for path in test_files:
        try:
            with open(path, encoding="utf-8") as f:
                src = f.read()
        except (UnicodeDecodeError, OSError):
            continue
        if path.endswith(".py"):
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                    seg = ast.get_source_segment(src, node) or ""
                    return "\n".join(seg.split("\n")[:MAX_SNIPPET]), path
        else:
            # jest reports "describe title + test title"; find the longest quoted ending
            words = title.split()
            for k in range(len(words), 0, -1):
                cand = " ".join(words[-k:])
                i = -1
                for q in ("'", '"', "`"):
                    i = src.find(f"{q}{cand}{q}")
                    if i >= 0:
                        break
                if i >= 0:
                    start = src.rfind("\n", 0, i) + 1
                    depth, j, seen = 0, start, False
                    while j < len(src):
                        if src[j] == "{":
                            depth, seen = depth + 1, True
                        elif src[j] == "}":
                            depth -= 1
                            if seen and depth <= 0:
                                j += 1
                                break
                        j += 1
                    eol = src.find("\n", j)
                    seg = src[start:eol if eol >= 0 else len(src)]   # include "});"
                    return "\n".join(seg.split("\n")[:MAX_SNIPPET]), path
    return "", ""


def describe(test_id):
    name = test_id.split("::")[-1]
    name = re.sub(r"\[.*\]$", "", name)
    name = name.split(" > ")[-1] if " > " in name else name
    name = re.sub(r"^test_?", "", name)
    return re.sub(r"[_\s]+", " ", name).strip()


def clean_log(text, work):
    text = text.replace(work.rstrip("/") + "/", "").replace(work, "")
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)              # colour codes from jest/playwright
    text = re.sub(r"\(\d+(\.\d+)?\s*m?s\)", "", text)      # timings like "(343 ms)" are noise
    return text.strip()[:MAX_LOG]


# ============================================================ main loop
def generate(project, base, per_class, max_minutes, seed, out_path=None):
    rng = random.Random(f"{project['name']}-{seed}")
    work = os.path.join(base, "work", project["name"])
    stats = {"project": project["name"], "attempts": 0, "kept": {"bug": 0, "failed_testcase": 0},
             "skipped": {}, "by_mutator": {}}

    report = check(project, base)                        # clone, setup, baseline run
    if not report.get("ok"):
        stats["error"] = report.get("error", "baseline not usable")
        return [], stats
    passing = set(report["passing_tests"])
    results_path = os.path.join(base, "work", f"{project['name']}-results")
    app_files, test_files = files_for(project, work, "app"), files_for(project, work, "test")
    queues = {"bug": candidates(app_files, APP_MUTATORS, rng),
              "failed_testcase": candidates(test_files, TEST_MUTATORS, rng)}
    stats["candidates"] = {k: len(v) for k, v in queues.items()}
    limit_newly = max(3, int(0.2 * len(passing)))         # keep local failures, not crashes
    run_timeout = max(60, int(10 * report.get("seconds", 30)))   # 10x a normal test run
    mem_mb = project.get("mem_limit_mb")                  # e.g. 3072 for Python projects
    stats["run_timeout_s"] = run_timeout
    if out_path:
        open(out_path, "w").close()                       # start a fresh output file
    cap_type = max(2, int(0.35 * per_class + 0.999))     # no mutation type > ~35% of a class
    cap_flip = max(1, int(0.15 * per_class + 0.999))     # inverted assertions are rare in real life
    kept_type = {}
    records, seen_logs = [], set()
    deadline = time.time() + max_minutes * 60
    sha = {r["dir"]: r["sha"] for r in project["repos"]}
    url = {r["dir"]: r["url"] for r in project["repos"]}

    def skip(reason):
        stats["skipped"][reason] = stats["skipped"].get(reason, 0) + 1

    while time.time() < deadline:
        todo = [lbl for lbl in ("bug", "failed_testcase")
                if stats["kept"][lbl] < per_class and queues[lbl]]
        if not todo:
            break
        label = min(todo, key=lambda lbl: stats["kept"][lbl])   # keep the classes balanced
        path, no, old_line, new_line, mutator = queues[label].pop(0)
        if kept_type.get((label, mutator), 0) >= (cap_flip if mutator == "flipped_assertion" else cap_type):
            skip("type_cap_reached")
            continue
        stats["attempts"] += 1
        with open(path, encoding="utf-8") as f:
            original = f.read()
        lines = original.split("\n")
        if lines[no] != old_line:
            skip("stale_candidate")
            continue
        lines[no] = new_line
        mutated = "\n".join(lines)
        if path.endswith(".py"):
            try:
                ast.parse(mutated)
            except SyntaxError:
                skip("syntax_error")
                continue
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(mutated)
            statuses, code, out, secs = run_tests(project, work, results_path,
                                                  timeout=run_timeout, mem_mb=mem_mb)
            if code == 124:
                skip("timeout")
                continue
            newly = sorted(t for t in passing if statuses.get(t, ("missing", ""))[0] == "failed")
            if not statuses:
                skip("no_results")
                continue
            if not newly:
                skip("no_test_failed")
                continue
            if len(newly) > limit_newly:
                skip("too_many_failed")
                continue
            # for test mutations prefer a failing test from the file we changed
            rel = os.path.basename(path).rsplit(".", 1)[0]
            pick = next((t for t in newly if rel in t), newly[0])
            log = clean_log(statuses[pick][1], work)
            if len(log) < 20:
                skip("empty_log")
                continue
            if label == "failed_testcase" and ARTIFACT_ERRORS.search(log):
                skip("artifact_error")             # broken test file, not a realistic test mistake
                continue
            h = hashlib.sha1(log.encode()).hexdigest()
            if h in seen_logs:
                skip("duplicate_log")
                continue
            snippet, snippet_file = snippet_for(pick, test_files, lang_of(path))
            if not snippet:
                skip("no_snippet")
                continue
        finally:
            with open(path, "w", encoding="utf-8") as f:    # ALWAYS undo the change
                f.write(original)
        seen_logs.add(h)
        stats["kept"][label] += 1
        stats["by_mutator"][mutator] = stats["by_mutator"].get(mutator, 0) + 1
        kept_type[(label, mutator)] = kept_type.get((label, mutator), 0) + 1
        relpath = os.path.relpath(path, work)
        top = relpath.split(os.sep)[0]
        records.append({
            "id": f"inj-{project['name']}-{'bug' if label == 'bug' else 'tc'}-{stats['kept'][label]:03d}",
            "framework": project["framework"],
            "log": log,
            "stacktrace": "",
            "code_snippet": snippet,
            "description": describe(pick),
            "label": label,
            "source": "injected",
            "source_ref": f"{url.get(top, '')}@{sha.get(top, '')[:10]} {relpath}:{no + 1} {mutator}",
            "split": "",
            # traceability (not shown to models)
            "project": project["name"],
            "group": project["group"],
            "mutation_side": "app" if label == "bug" else "test",
            "mutation_type": mutator,
            "mutated_file": relpath,
            "mutated_line": no + 1,
            "line_before": old_line.strip()[:200],
            "line_after": new_line.strip()[:200],
            "failing_test": pick,
            "n_tests_failed": len(newly),
            "test_seconds": secs,
        })
        if out_path:                                      # save at once: a crash keeps what we have
            with open(out_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(records[-1], ensure_ascii=False) + "\n")
        print(f"  kept {label:<16} {mutator:<22} {relpath}:{no + 1}  -> {pick[:70]}", flush=True)
    stats["minutes"] = round((max_minutes * 60 - max(0, deadline - time.time())) / 60, 1)
    return records, stats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--per-class", type=int, default=25, help="cases per label (bug / failed_testcase)")
    ap.add_argument("--max-minutes", type=float, default=30)
    ap.add_argument("--seed", default="v2")
    ap.add_argument("--base", default=os.getcwd())
    args = ap.parse_args()

    projects = load_projects()
    if args.project not in projects:
        sys.exit(f"unknown project {args.project!r}")
    out_dir = os.path.join(args.base, "out")
    os.makedirs(out_dir, exist_ok=True)
    records, stats = generate(projects[args.project], args.base, args.per_class,
                              args.max_minutes, args.seed,
                              out_path=os.path.join(out_dir, f"{args.project}.jsonl"))
    with open(os.path.join(out_dir, f"{args.project}.stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()