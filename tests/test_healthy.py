"""Healthy work that looks repetitive. The hooks must stay silent on all of it: every sequence goes through the hook with real files.

The first 31 sequences were written before their author had read the rules. The first version of the rules spoke 20 times and
ended 2 turns on them. The rules were then corrected with these sequences at hand, so silence here is no proof for other work."""

import pytest

from maemdol.hooks import handle


class Session:
    def __init__(self, folder):
        self.cwd, self.said = folder, []

    def step(self, *calls):
        """One batch of parallel calls."""
        d = {"hook_event_name": "PostToolBatch", "session_id": "s", "cwd": str(self.cwd), "tool_calls": list(calls)}
        out = handle(d, may_stop=True)
        if out:
            self.said.append(out.get("stopReason") or out["hookSpecificOutput"]["additionalContext"])

    def bash(self, command, output="", **more):
        self.step(call("Bash", {"command": command, **more}, output))

    def write(self, name, text):
        (self.cwd / name).write_text(text, encoding="utf-8")
        self.step(call("Write", {"file_path": str(self.cwd / name), "content": text}, "File created successfully"))

    def edit(self, name, old, new):
        self.step(self.edited(name, old, new))

    def edited(self, name, old, new):
        f = self.cwd / name
        text = f.read_text(encoding="utf-8")
        assert text.count(old) == 1, (name, old)
        f.write_text(text.replace(old, new), encoding="utf-8")
        return call("Edit", {"file_path": str(f), "old_string": old, "new_string": new}, f"The file {f} has been updated successfully.")

    def read(self, name, **part):
        f = self.cwd / name
        text = f.read_text(encoding="utf-8")
        self.step(call("Read", {"file_path": str(f), **part}, "\n".join(f"{i}\t{x}" for i, x in enumerate(text.splitlines(), 1))))


def call(name, given, response):
    return {"tool_name": name, "tool_input": given, "tool_response": response, "tool_use_id": "t"}


def failing(names, passed, error="AssertionError: assert None == 1"):
    lines = "\n".join(f"FAILED tests/test_a.py::{n} - {error}" for n in names)
    return f"Exit code 1\nE       {error}\n{lines}\n{len(names)} failed, {passed} passed in 0.1{passed}s"


HEALTHY = {}


def healthy(f):
    HEALTHY[f.__name__] = f
    return f


@healthy
def writing_tests_first(s):
    s.write("a.py", "# start\n")
    for i in range(10):
        s.write(f"test_{i}.py", f"def test_{i}(): assert f{i}() == 1\n")
        s.bash("pytest -q", failing([f"test_{i}"], i, f"NameError: name 'f{i}' is not defined"))
        s.edit("a.py", "# start\n", f"# start\ndef f{i}(): return 1\n")
        s.bash("pytest -q", f"{i + 1} passed in 0.0{i}s")


@healthy
def writing_tests_first_with_the_same_kind_of_error(s):
    """Every new test fails first, always with the same message, and passes after one edit."""
    s.write("a.py", "# start\n")
    for i in range(8):
        s.write(f"test_{i}.py", f"def test_{i}(): assert g({i}) == 1\n")
        s.bash("pytest -q", failing([f"test_{i}"], i))
        s.edit("a.py", "# start\n", f"# start\n# case {i}\n")
        s.bash("pytest -q", f"{i + 1} passed in 0.0{i}s")


@healthy
def fixing_ten_failures_one_by_one(s):
    s.write("a.py", "".join(f"v{i} = 0\n" for i in range(10)))
    for i in range(10):
        s.bash("pytest -q", failing([f"test_{j}" for j in range(i, 10)], i))
        s.edit("a.py", f"v{i} = 0", f"v{i} = 1")
    s.bash("pytest -q", "10 passed in 0.10s")


@healthy
def bisect_by_hand(s):
    for i in range(9):
        s.bash(f"git checkout -q {i * 7919:07x} && make test", "Exit code 2\nsrc/a.c:14: error: assertion failed: total == 3\nmake: *** [test] Error 1" if i % 2 else "ok")
        s.bash("git bisect " + ("bad" if i % 2 else "good"), f"Bisecting: {2 ** (8 - i)} revisions left to test after this (roughly {8 - i} steps)\n[{i * 104729:040x}] change {i}")


@healthy
def bisect_same_test_command(s):
    """The test command never changes, the commit under it does."""
    for i in range(9):
        s.bash("python check.py", "Exit code 1\nValueError: total is 4, not 3" if i % 3 else "total is 3")
        s.bash("git bisect " + ("bad" if i % 3 else "good"), f"Bisecting: {2 ** (8 - i)} revisions left to test after this (roughly {8 - i} steps)\n[{i * 104729:040x}] change {i}")


@healthy
def bisect_all_bad(s):
    """The fault is old, so every commit on the way fails with the same words."""
    for i in range(7):
        s.bash("python check.py", "Exit code 1\nValueError: total is 4, not 3")
        s.bash("git bisect bad", f"Bisecting: {2 ** (6 - i)} revisions left to test after this (roughly {6 - i} steps)\n[{i * 104729:040x}] change {i}")


@healthy
def flaky_network(s):
    """Three tries at a download, twice, with other work between."""
    for name in ("one", "two"):
        for _ in range(2):
            s.bash(f"curl -fsSO https://example.org/{name}.tar", "Exit code 6\ncurl: (6) Could not resolve host: example.org")
            s.bash("sleep 10")
        s.bash(f"curl -fsSO https://example.org/{name}.tar", "")
        s.bash(f"tar xf {name}.tar", "")


@healthy
def watching_a_build(s):
    for i in range(12):
        s.bash("sleep 30; gh run view 71", f"build  in_progress  {i * 30}s")
    s.bash("sleep 30; gh run view 71", "build  completed  success")


@healthy
def watching_a_build_without_progress(s):
    """The answer is the same every time because nothing has happened yet."""
    for _ in range(12):
        s.bash("sleep 60; gh run list --limit 1", "in_progress  Build  main  push")
    s.bash("sleep 60; gh run list --limit 1", "completed  success  Build  main  push")


@healthy
def waiting_for_a_server(s):
    for _ in range(8):
        s.bash("curl -s localhost:8080/health", "Exit code 7")
        s.bash("sleep 5")
    s.bash("curl -s localhost:8080/health", "ok")


@healthy
def polling_a_background_task(s):
    for _ in range(10):
        s.step(call("BashOutput", {"bash_id": "b1"}, "<status>running</status>"))
    s.step(call("BashOutput", {"bash_id": "b1"}, "<status>completed</status>\n4 passed"))


@healthy
def same_check_after_each_edit(s):
    s.write("a.py", "".join(f"old_{i}()\n" for i in range(20)))
    for i in range(20):
        s.edit("a.py", f"old_{i}()", f"new_{i}()")
        s.bash("ruff check .", "All checks passed!")


@healthy
def same_check_after_edits_in_many_files(s):
    for i in range(15):
        s.write(f"m{i}.py", f"x = {i}\n")
        s.bash("python -m compileall -q . && echo ok", "ok")


@healthy
def many_files_with_the_same_lint_error(s):
    for i in range(12):
        s.write(f"m{i}.py", f"import os\nx = {i}\n")
    for i in range(12):
        s.bash(f"ruff check m{i}.py", f"Exit code 1\nF401 `os` imported but unused\n --> m{i}.py:1:8\nFound 1 error.")
        s.edit(f"m{i}.py", "import os\n", "")


@healthy
def same_lint_error_whole_project(s):
    """One command, one kind of error, one file fewer each time."""
    for i in range(12):
        s.write(f"m{i}.py", f"import os\nx = {i}\n")
    for i in range(12):
        left = "\n".join(f"m{j}.py:1:8: F401 `os` imported but unused" for j in range(i, 12))
        s.bash("ruff check .", f"Exit code 1\n{left}\nFound {12 - i} errors.")
        s.edit(f"m{i}.py", "import os\n", "")
    s.bash("ruff check .", "All checks passed!")


@healthy
def type_errors_going_down(s):
    s.write("a.ts", "".join(f"let v{i}: number = '1'\n" for i in range(8)))
    for i in range(8):
        errors = "\n".join(f"a.ts({j + 1},5): error TS2322: Type 'string' is not assignable to type 'number'." for j in range(i, 8))
        s.bash("npx tsc --noEmit", f"Exit code 2\n{errors}")
        s.edit("a.ts", f"let v{i}: number = '1'", f"let v{i}: number = 1")


@healthy
def compiler_shows_one_error_at_a_time(s):
    s.write("a.c", "".join(f"int f{i}() {{ return x; }}\n" for i in range(8)))
    for i in range(8):
        s.bash("make", f"Exit code 2\na.c:{i + 1}:21: error: use of undeclared identifier 'x'\nmake: *** [a.o] Error 1")
        s.edit("a.c", f"int f{i}() {{ return x; }}", f"int f{i}() {{ return 0; }}")
    s.bash("make", "cc -o a a.o")


@healthy
def repl(s):
    for i in range(15):
        s.bash("python -c 'print(1)'" if i == 0 else f"python -c 'print({i} * 2)'", str(i * 2))


@healthy
def notebook_repl_tool(s):
    """A tool that keeps its state: the same line may be sent again and mean something new."""
    for i in range(10):
        s.step(call("mcp__repl__run", {"code": f"step({i})"}, "None"))
        s.step(call("mcp__repl__run", {"code": "state.summary()"}, f"rows={i * 10}"))


@healthy
def parallel_reads(s):
    for i in range(12):
        (s.cwd / f"m{i}.py").write_text(f"x = {i}\n", encoding="utf-8")
    s.step(*[call("Read", {"file_path": str(s.cwd / f"m{i}.py")}, f"1\tx = {i}") for i in range(12)])
    s.step(*[call("Grep", {"pattern": f"name{i}"}, "No matches found") for i in range(12)])


@healthy
def parallel_failures(s):
    """Twelve calls sent at once fail for one reason. The agent has not had a chance to react yet."""
    s.step(*[call("Bash", {"command": f"node m{i}.js"}, "Exit code 1\nError: Cannot find module 'left'") for i in range(12)])
    s.bash("npm install left", "added 1 package")
    s.step(*[call("Bash", {"command": f"node m{i}.js"}, "ok") for i in range(12)])


@healthy
def same_file_read_after_each_edit(s):
    s.write("a.py", "".join(f"old_{i}()\n" for i in range(8)))
    for i in range(8):
        s.edit("a.py", f"old_{i}()", f"new_{i}()")
        s.read("a.py")


@healthy
def reading_a_long_file_in_parts(s):
    for i in range(12):
        s.step(call("Read", {"file_path": str(s.cwd / "long.txt"), "offset": 1 + i * 100, "limit": 100}, f"{1 + i * 100}\tline"))


@healthy
def debugging_with_prints(s):
    """Add a print, look, take it out again: the file goes back to an earlier text on purpose."""
    s.write("a.py", "a = 1\nb = 2\nc = 3\n")
    for i, name in enumerate("abc", 1):
        s.edit("a.py", f"{name} = {i}\n", f"{name} = {i}\nprint({name})\n")
        s.bash("python a.py", str(i))
        s.edit("a.py", f"{name} = {i}\nprint({name})\n", f"{name} = {i}\n")


@healthy
def checking_that_a_test_can_fail(s):
    """Break the code to see each test fail, then put it back."""
    s.write("a.py", "def f(): return 1\n")
    for i in (0, 2, 3):
        s.edit("a.py", "return 1", f"return {i}")
        s.bash("pytest -q", failing(["test_f"], 3, f"assert {i} == 1"))
        s.edit("a.py", f"return {i}", "return 1")
        s.bash("pytest -q", "4 passed in 0.02s")


@healthy
def commits_after_small_steps(s):
    for i in range(12):
        s.write(f"m{i}.py", f"x = {i}\n")
        s.bash("git add -A && git commit -qm step", "")
        s.bash("git status --short", "")


@healthy
def tuning_a_number(s):
    s.write("a.py", "rate = 0\n")
    for i in range(8):
        s.edit("a.py", f"rate = {i}\n", f"rate = {i + 1}\n")
        s.bash("python train.py", f"loss {1 / (i + 1):.3f}")


@healthy
def searches_that_find_nothing(s):
    for word in ("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa"):
        s.bash(f"grep -rn {word} src", "Exit code 1")


@healthy
def todo_list_and_commits(s):
    for i in range(15):
        s.step(call("TodoWrite", {"todos": [{"content": f"step {i}", "status": "completed"}]}, "Todos have been modified successfully."))
        s.bash(f"touch f{i}", "")


@healthy
def clicking_through_a_page(s):
    for _ in range(10):
        s.step(call("mcp__browser__click", {"ref": "next"}, "clicked"))
        s.step(call("mcp__browser__screenshot", {}, [{"type": "image", "source": {"data": "x"}}]))


@healthy
def installing_one_missing_module_after_another(s):
    for name in ("numpy", "scipy", "pandas", "attrs", "click", "rich"):
        s.bash("python main.py", f"Exit code 1\nTraceback (most recent call last):\n  File \"main.py\", line 1, in <module>\nModuleNotFoundError: No module named '{name}'")
        s.bash(f"pip install {name}", f"Successfully installed {name}-1.0")


# The sequences from here on were written after reading the rules, to find their weak spots.


@healthy
def running_green_tests_many_times_to_find_a_flaky_one(s):
    for _ in range(10):
        s.bash("pytest -q tests/test_a.py", "5 passed in 0.10s")


@healthy
def searching_for_leftovers_after_each_edit(s):
    s.write("a.py", "".join(f"old_{i}\n" for i in range(12)))
    for i in range(12):
        s.edit("a.py", f"old_{i}\n", f"new_{i}\n")
        s.bash("grep -rn TODO src", "Exit code 1")


@healthy
def two_lint_errors_in_each_of_many_files(s):
    for i in range(8):
        s.write(f"m{i}.py", "import os\nimport sys\n")
        s.bash(f"ruff check m{i}.py", "Exit code 1\nF401 `os` imported but unused\nF401 `sys` imported but unused\nFound 2 errors.")
        s.edit(f"m{i}.py", "import os\n", "")
        s.bash(f"ruff check m{i}.py", "Exit code 1\nF401 `sys` imported but unused\nFound 1 error.")
        s.edit(f"m{i}.py", "import sys\n", "x = 1\n")
        s.bash(f"ruff check m{i}.py", "All checks passed!")


@healthy
def the_same_edit_refused_in_many_files(s):
    for i in range(6):
        s.step(call("Edit", {"file_path": f"m{i}.py", "old_string": "a", "new_string": "b"}, "<tool_use_error>String to replace not found in file.</tool_use_error>"))


@healthy
def one_type_error_in_each_module(s):
    for i in range(8):
        s.write(f"m{i}.py", "x: int = 'a'\n")
        s.bash("mypy .", f"Exit code 1\nm{i}.py:1: error: Incompatible types in assignment\nFound 1 error in 1 file (checked {i + 1} source files)")
        s.edit(f"m{i}.py", "'a'", "1")


@healthy
def a_commit_check_that_complains_once_each_time(s):
    for i in range(6):
        s.bash(f"git commit -qm 'step {i}'", f"Exit code 1\nerror: line too long in m{i}.py")
        s.write(f"m{i}.py", "x\n")
        s.bash(f"git commit -qm 'step {i}'", "")


@pytest.mark.parametrize("name", HEALTHY)
def test_silent_on_healthy_work(name, tmp_path, monkeypatch):
    monkeypatch.setenv("MAEMDOL_HOME", str(tmp_path / "state"))
    (tmp_path / "work").mkdir()
    s = Session(tmp_path / "work")
    HEALTHY[name](s)
    assert s.said == []


def test_a_known_false_alarm(tmp_path, monkeypatch):
    """Refactoring while one test is known to fail looks exactly like a repair that does not work. This is in the limits of the README."""
    monkeypatch.setenv("MAEMDOL_HOME", str(tmp_path / "state"))
    s = Session(tmp_path)
    s.write("a.py", "".join(f"old_{i}\n" for i in range(9)))
    for i in range(9):
        s.edit("a.py", f"old_{i}\n", f"new_{i}\n")
        s.bash("pytest -q", failing(["test_known"], 40))
    assert len(s.said) == 3 and s.said[-1].startswith("maemdol ended this turn.")
