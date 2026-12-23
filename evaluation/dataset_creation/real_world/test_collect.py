"""Offline tests for collect.py (no network). Run: python -m pytest test_collect.py -q"""
from collect import (refine_mixed, fix_is_related, classify_file, label_from_fix, extract_failure, pair_runs,
                     guess_framework, snippet_from, describe, path_of_test)

PYTEST_LOG = """2024-05-01T10:00:00.1234567Z ##[group]Run pytest
2024-05-01T10:00:01.0000000Z ============================= test session starts ==============================
2024-05-01T10:00:02.0000000Z collected 120 items
2024-05-01T10:00:03.0000000Z tests/test_views.py ...F.....                                    [100%]
2024-05-01T10:00:04.0000000Z =================================== FAILURES ===================================
2024-05-01T10:00:04.0000000Z ________________________________ test_slugify _________________________________
2024-05-01T10:00:04.0000000Z
2024-05-01T10:00:04.0000000Z     def test_slugify():
2024-05-01T10:00:04.0000000Z >       assert slugify("Hello World") == "hello-world"
2024-05-01T10:00:04.0000000Z E       AssertionError: assert 'hello_world' == 'hello-world'
2024-05-01T10:00:04.0000000Z
2024-05-01T10:00:04.0000000Z /home/runner/work/proj/proj/tests/test_views.py:12: AssertionError
2024-05-01T10:00:04.0000000Z ________________________________ test_other _________________________________
2024-05-01T10:00:04.0000000Z     def test_other():
2024-05-01T10:00:04.0000000Z E       assert 1 == 2
2024-05-01T10:00:05.0000000Z =========================== short test summary info ============================
2024-05-01T10:00:05.0000000Z FAILED tests/test_views.py::test_slugify - AssertionError: assert 'hello_world' == 'hello-world'
2024-05-01T10:00:05.0000000Z FAILED tests/test_views.py::test_other - assert 1 == 2
2024-05-01T10:00:05.0000000Z ========================= 2 failed, 118 passed in 3.21s =========================
"""

JEST_LOG = """2024-05-01T10:00:00.0000000Z > jest
2024-05-01T10:00:01.0000000Z FAIL test/format.test.js
2024-05-01T10:00:01.0000000Z   ● format › handles negative numbers
2024-05-01T10:00:01.0000000Z
2024-05-01T10:00:01.0000000Z     expect(received).toBe(expected) // Object.is equality
2024-05-01T10:00:01.0000000Z
2024-05-01T10:00:01.0000000Z     Expected: "-1"
2024-05-01T10:00:01.0000000Z     Received: "1"
2024-05-01T10:00:01.0000000Z       at Object.<anonymous> (test/format.test.js:10:5)
2024-05-01T10:00:02.0000000Z Tests:       1 failed, 40 passed, 41 total
"""

PW_LOG = """2024-05-01T10:00:00.0000000Z Running 12 tests using 2 workers
2024-05-01T10:00:05.0000000Z   ✘  3 [chromium] › e2e/login.spec.ts:14:3 › login › shows error (5.1s)
2024-05-01T10:00:09.0000000Z   1) [chromium] › e2e/login.spec.ts:14:3 › login › shows error ─────────
2024-05-01T10:00:09.0000000Z     Error: Timed out 5000ms waiting for expect(locator).toBeVisible()
2024-05-01T10:00:09.0000000Z     Locator: getByRole('alert')
2024-05-01T10:00:09.0000000Z   1 failed
"""

LINT_LOG = """2024-05-01T10:00:00.0000000Z Run ruff check .
2024-05-01T10:00:01.0000000Z src/app.py:3:1: F401 `os` imported but unused
2024-05-01T10:00:01.0000000Z Found 1 error.
"""

def test_classify():
    assert classify_file("src/flask/app.py") == "app"
    assert classify_file("tests/test_app.py") == "test"
    assert classify_file("lib/core_test.py") == "test"
    assert classify_file("src/__tests__/a.js") == "test"
    assert classify_file("e2e/login.spec.ts") == "test"
    assert classify_file("src/utils.test.ts") == "test"
    assert classify_file("CHANGES.rst") == "doc"
    assert classify_file("docs/api.md") == "doc"
    assert classify_file("package.json") == "env"
    assert classify_file(".github/workflows/ci.yml") == "env"
    assert classify_file("requirements/tests.txt") == "env"
    assert classify_file("playwright.config.ts") == "env"
    assert classify_file("tests/conftest.py") == "test"

def test_labels():
    assert label_from_fix(["tests/test_a.py", "CHANGES.rst"]) == ("failed_testcase", "fix_only_tests")
    assert label_from_fix(["src/a.py"]) == ("bug", "fix_only_app")
    assert label_from_fix(["src/a.py", "tests/test_a.py"])[0] is None
    assert label_from_fix(["src/a.py", "pyproject.toml"])[1] == "env_change"
    assert label_from_fix(["README.md"])[1] == "no_code_change"

def test_pytest_extract():
    runner, ex, failing = extract_failure(PYTEST_LOG)
    assert runner == "pytest"
    assert failing == "tests/test_views.py::test_slugify"
    assert "hello_world" in ex and "/home/runner" not in ex and "2024-05-01T" not in ex
    assert "test_other():" not in ex                 # only first failure block kept
    assert "FAILED tests/test_views.py::test_other" in ex   # but summary kept
    assert describe(failing) == "slugify"

def test_jest_extract():
    runner, ex, failing = extract_failure(JEST_LOG)
    assert runner == "jest" and failing == "format › handles negative numbers"
    assert 'Received: "1"' in ex
    assert path_of_test(failing, ex) == "test/format.test.js"

def test_playwright_extract():
    runner, ex, failing = extract_failure(PW_LOG)
    assert runner == "playwright", runner
    assert "getByRole" in ex and "(5.1s)" not in ex
    assert guess_framework(runner, ex, "", "e2e/login.spec.ts") == "ui"

def test_lint_is_not_test_failure():
    assert extract_failure(LINT_LOG) == (None, None, None)

def test_pairing():
    def run(i, t, concl, sha, wf=1, br="main", ev="push", repo="o/r"):
        return dict(id=i, created_at=t, conclusion=concl, head_sha=sha, workflow_id=wf,
                    head_branch=br, event=ev, status="completed", head_repository={"full_name": repo})
    runs = [run(1, "t1", "failure", "a"), run(2, "t2", "success", "b"),     # pair
            run(3, "t3", "failure", "c"), run(4, "t4", "failure", "d"),     # fail->fail: no
            run(5, "t5", "success", "e", wf=2),                             # other workflow
            run(6, "t6", "failure", "f", br="x", repo="fork/r"),
            run(7, "t7", "success", "g", br="x", repo="other/r"),           # other fork: no
            run(10, "t10", "failure", "j", wf=3), run(11, "t11", "cancelled", "k", wf=3),
            run(12, "t12", "success", "l", wf=3),                           # cancelled in between: pair
            run(8, "t8", "failure", "h", br="dependabot/npm/x"),
            run(9, "t9", "success", "i", br="dependabot/npm/x")]            # bots: no
    pairs = [(a["id"], b["id"]) for a, b in pair_runs(runs)]
    assert sorted(pairs) == [(1, 2), (10, 12)], pairs

def test_snippet_python():
    src = "import x\n\ndef test_slugify():\n    assert slugify('a b') == 'a-b'\n\ndef test_other():\n    pass\n"
    sn = snippet_from(src, "tests/test_views.py::test_slugify", "tests/test_views.py")
    assert sn.startswith("def test_slugify") and "test_other" not in sn

def test_framework_api():
    assert guess_framework("pytest", "assert response.status_code == 200", "", "tests/test_x.py") == "api"
    assert guess_framework("pytest", "assert 1 == 2", "", "tests/test_math.py") == "unit"


def test_collect_repo_end_to_end():
    """Fake GitHub API: one bug pair, one test-fix pair, one flaky pair, one env-fix pair."""
    import base64, io, json
    from collect import collect_repo

    def run(i, t, concl, sha):
        return dict(id=i, created_at=t, conclusion=concl, head_sha=sha, workflow_id=1, head_branch="main",
                    event="push", status="completed", head_repository={"full_name": "o/r"},
                    html_url=f"https://github.com/o/r/actions/runs/{i}")
    runs = [run(1, "t1", "failure", "a"), run(2, "t2", "success", "b"),   # app fix -> bug
            run(3, "t3", "failure", "c"), run(4, "t4", "success", "d"),   # test fix -> failed_testcase
            run(5, "t5", "failure", "e"), run(6, "t6", "success", "e"),   # same sha -> flaky
            run(7, "t7", "failure", "f"), run(8, "t8", "success", "g")]   # deps fix -> skip
    fixes = {("a", "b"): ["src/views.py"], ("c", "d"): ["tests/test_views.py"], ("f", "g"): ["pyproject.toml"]}
    src = "def test_slugify():\n    assert slugify('Hello World') == 'hello-world'\n"

    class FakeGH:
        remaining, calls = 999, 0
        def get(self, path, raw=False, **params):
            self.calls += 1
            if "/workflows/" in path:                       # one workflow+branch history
                return {"workflow_runs": runs}, 200
            if path.endswith("/actions/runs"):              # failed runs only
                assert params.get("status") == "failure"
                return {"workflow_runs": [r for r in runs if r["conclusion"] == "failure"][::-1]}, 200
            if "/compare/" in path:
                a, b = path.split("/compare/")[1].split("...")
                files = fixes[(a, b)]
                return {"status": "ahead", "ahead_by": 1, "html_url": "u",
                        "files": [{"filename": f} for f in files],
                        "commits": [{"commit": {"message": "fix things\nmore"}}]}, 200
            if path.endswith("/jobs"):
                return {"jobs": [{"id": 9, "name": "test (3.12)", "conclusion": "failure"}]}, 200
            if path.endswith("/logs"):
                return PYTEST_LOG.encode(), 200
            if "/contents/" in path:
                return {"encoding": "base64", "content": base64.b64encode(src.encode()).decode()}, 200
            raise AssertionError(path)

    out, stats = io.StringIO(), {}
    collect_repo(FakeGH(), "o/r", per_repo=10, max_pages=1, out=out, stats=stats, seen=set(), min_remaining=10)
    recs = [json.loads(l) for l in out.getvalue().splitlines()]
    assert sorted(r["label"] for r in recs) == ["bug", "failed_testcase"]
    assert recs[0]["code_snippet"].startswith("def test_slugify")
    assert recs[0]["failing_test"] == "tests/test_views.py::test_slugify"
    assert recs[0]["framework"] == "unit" and recs[0]["split"] == "test_real"
    assert "fix things" not in recs[0]["log"]          # fix info never inside model input
    sk = stats["o/r"]["skipped"]
    assert sk == {"flaky_same_commit": 1, "env_change": 1}, sk
    assert stats["o/r"]["runs"] == 4 and stats["o/r"]["pairs"] == 4


VITEST_LOG = """2026-12-01T10:00:00.0000000Z ⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯
2026-12-01T10:00:00.0000000Z
2026-12-01T10:00:00.0000000Z  FAIL  packages/vite/src/node/__tests__/commandLock.spec.ts:350 > command lock > still fails when late
2026-12-01T10:00:00.0000000Z TestTimeoutError: Test timed out in 20000ms.
2026-12-01T10:00:00.0000000Z  Test Files  1 failed | 86 passed (87)
"""

def test_vitest_extract():
    runner, ex, failing = extract_failure(VITEST_LOG)
    assert runner == "vitest", runner
    assert failing == "packages/vite/src/node/__tests__/commandLock.spec.ts > command lock > still fails when late"
    assert path_of_test(failing, ex) == "packages/vite/src/node/__tests__/commandLock.spec.ts"
    assert describe(failing) == "still fails when late"
    src = "describe('command lock', () => {\n  test('still fails when late', async () => {\n    expect(1).toBe(1)\n  })\n})\n"
    assert snippet_from(src, failing, "x.spec.ts").startswith("  test('still fails when late'")

def test_fix_relatedness():
    t = "tests/components/paperless_ngx/test_sensor.py"
    assert fix_is_related(["tests/components/paperless_ngx/snapshots/test_sensor.ambr"], t)
    assert fix_is_related(["homeassistant/components/paperless_ngx/sensor.py"], t)
    assert not fix_is_related(["homeassistant/auth/__init__.py", "homeassistant/auth/const.py"], t)  # the real wrong case
    assert fix_is_related(["packages/vite/src/node/server/middlewares/indexHtml.ts"],
                          "packages/vite/src/node/server/middlewares/__tests__/indexHtml.spec.ts")
    assert fix_is_related(["src/flask/app.py"], "tests/test_app.py")
    assert not fix_is_related(["src/flask/json.py"], "tests/test_app.py")
    assert not fix_is_related(["src/a.py"], None)
    # repo name alone is not evidence: everything in vite lives under packages/vite/
    assert not fix_is_related(["packages/vite/src/node/build.ts"],
                              "packages/vite/src/node/__tests__/commandLock.spec.ts", "vitejs/vite")
    assert fix_is_related(["packages/vite/src/node/commandLock.ts"],
                          "packages/vite/src/node/__tests__/commandLock.spec.ts", "vitejs/vite")


def test_new_file_rules():
    assert classify_file("test-data/unit/check-literal.test") == "test"
    assert classify_file("mypyc/test-data/irbuild-bytes.test") == "test"
    assert classify_file("tests/components/x/snapshots/test_sensor.ambr") == "test"
    assert classify_file("tests/format/__snapshots__/format.test.js.snap") == "test"
    assert classify_file("packages/pytest-homeassistant/plugins.py") == "test"
    assert classify_file("vendor/llhttp") == "env"                    # dependency upgrade, not a bug fix
    assert label_from_fix(["CHANGES/1.rst", "vendor/llhttp"])[1] == "env_change"


def test_pytest_without_summary_and_collection_error():
    log = ("=================================== FAILURES ===================================\n"
           "________________________ test_stream[aliases] ________________________\n"
           "tests/test_stream.py:12: AssertionError\n")
    assert extract_failure(log)[2] == "tests/test_stream.py::test_stream[aliases]"
    err = ("==================================== ERRORS ====================================\n"
           "___________________ ERROR collecting tests/test_http_parser.py ___________________\n"
           "E   NameError: name 'Request' is not defined\n")
    assert extract_failure(err)[2] == "tests/test_http_parser.py::<collection>"


def test_jest_fail_path_then_name():
    log = ("FAIL tests/format/scss/string/format.test.js\n"
           "string-concat.scss - {\"trailingComma\":\"none\"} > format\n"
           "    Error: expect(received).toMatchSnapshot()\n")
    runner, _, failing = extract_failure(log)
    assert runner == "jest" and failing.startswith("tests/format/scss/string/format.test.js > string-concat")


def test_framework_hints_are_strict():
    assert guess_framework("pytest", "tests for pytest-playwright plugin", "", "testing/test_x.py") == "unit"
    assert guess_framework("pytest", "assert 1 == 2", "", "tests/test_math.py") == "unit"
    assert guess_framework("pytest", "assert response.status_code == 200", "", "tests/test_x.py") == "api"
    assert guess_framework("jest", "await expect(page.locator('#a')).toBeVisible()", "", "e2e/a.spec.ts") == "ui"


def test_refine_mixed_app_fix_with_new_tests():
    app = {"filename": "src/flask/app.py", "patch": "@@ -1 +1 @@\n-x\n+y"}
    new_test = {"filename": "tests/test_app.py", "patch": "@@ -10,0 +11,4 @@\n+def test_regression():\n+    pass"}
    edited_test = {"filename": "tests/test_app.py", "patch": "@@ -5 +5 @@\n-assert a == 1\n+assert a == 2"}
    assert refine_mixed([app, new_test], "tests/test_app.py") == ("bug", "fix_app_plus_new_tests")
    assert refine_mixed([app, edited_test], "tests/test_app.py") == (None, "mixed_fix")   # a test was edited
    assert refine_mixed([app, {"filename": "tests/test_app.py"}], "tests/test_app.py")[0] is None  # no patch
    assert refine_mixed([app, new_test], None)[0] is None                                   # unknown failing test
    assert refine_mixed([new_test], "tests/test_app.py")[0] is None                          # no app change


def test_collect_repo_mixed_fix_becomes_bug():
    import io, json, base64
    from collect import collect_repo

    def run(i, t, concl, sha):
        return dict(id=i, created_at=t, conclusion=concl, head_sha=sha, workflow_id=1, head_branch="main",
                    event="push", status="completed", head_repository={"full_name": "o/r"},
                    html_url=f"https://github.com/o/r/actions/runs/{i}")
    runs = [run(1, "t1", "failure", "a"), run(2, "t2", "success", "b")]

    class FakeGH:
        remaining, calls = 999, 0
        def get(self, path, raw=False, **params):
            self.calls += 1
            if "/workflows/" in path:
                return {"workflow_runs": runs}, 200
            if path.endswith("/actions/runs"):
                return {"workflow_runs": [runs[0]]}, 200
            if "/compare/" in path:
                return {"status": "ahead", "ahead_by": 1, "html_url": "u",
                        "files": [{"filename": "src/views.py", "patch": "@@ -1 +1 @@\n-a\n+b"},
                                  {"filename": "tests/test_views.py", "patch": "@@ -9,0 +10,3 @@\n+def test_new():\n+    pass"}],
                        "commits": [{"commit": {"message": "fix views"}}]}, 200
            if path.endswith("/jobs"):
                return {"jobs": [{"id": 9, "name": "t", "conclusion": "failure"}]}, 200
            if path.endswith("/logs"):
                return PYTEST_LOG.encode(), 200
            if "/contents/" in path:
                return {"encoding": "base64", "content": base64.b64encode(b"def test_slugify():\n    pass\n").decode()}, 200
            raise AssertionError(path)

    out, stats = io.StringIO(), {}
    collect_repo(FakeGH(), "o/r", 10, 1, out, stats, set(), 10)
    recs = [json.loads(l) for l in out.getvalue().splitlines()]
    assert [(r["label"], r["label_reason"]) for r in recs] == [("bug", "fix_app_plus_new_tests")]


def test_mixed_fix_needs_related_app_change():
    """A new test file named like the failing test must not make an unrelated app change look related."""
    import io
    from collect import collect_repo
    def run(i, t, c, sha):
        return dict(id=i, created_at=t, conclusion=c, head_sha=sha, workflow_id=1, head_branch="main", event="push",
                    status="completed", head_repository={"full_name": "o/r"}, html_url="u")
    runs = [run(1, "t1", "failure", "a"), run(2, "t2", "success", "b")]
    class FakeGH:
        remaining, calls = 999, 0
        def get(self, path, raw=False, **params):
            self.calls += 1
            if "/workflows/" in path: return {"workflow_runs": runs}, 200
            if path.endswith("/actions/runs"): return {"workflow_runs": [runs[0]]}, 200
            if "/compare/" in path:
                return {"status": "ahead", "ahead_by": 1, "html_url": "u", "commits": [],
                        "files": [{"filename": "src/auth/tokens.py", "patch": "@@ -1 +1 @@\n-a\n+b"},
                                  {"filename": "tests/test_views.py", "patch": "@@ -9,0 +10,2 @@\n+def test_new():\n+    pass"}]}, 200
            if path.endswith("/jobs"): return {"jobs": [{"id": 9, "name": "t", "conclusion": "failure"}]}, 200
            if path.endswith("/logs"): return PYTEST_LOG.encode(), 200
            return {"encoding": "base64", "content": ""}, 200
    out, stats = io.StringIO(), {}
    collect_repo(FakeGH(), "o/r", 10, 1, out, stats, set(), 10)
    assert out.getvalue() == "" and stats["o/r"]["skipped"] == {"fix_unrelated_to_test": 1}, stats