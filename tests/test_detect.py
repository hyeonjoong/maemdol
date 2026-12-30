import time

import pytest
from helpers import bash, edit, pytest_out, read, run

from maemdol.detect import fact, new_state, note, observe


def test_same_error_with_changes_in_between():
    steps = []
    for i in range(9):
        steps += [bash("pytest -q", pytest_out(1, 4, seconds=f"0.{i}1")), edit("app.py", f"x = {i}", f"x = {i + 1}")]
    # attempts are steps 1, 3, 5, 7 (fourth), 9, 11 (sixth), 13, 15, 17 (ninth)
    assert run(steps) == [(7, "error", 1, 4), (11, "error", 2, 6), (17, "error", 3, 9)]


def test_the_note_names_the_last_three_changes():
    state = new_state()
    found = None
    for i in range(4):
        found = observe(state, [bash("pytest -q", pytest_out(1, 4))])
        if i < 3:
            observe(state, [edit("src/app.py", f"rate = {i}\nkeep = 1", f"rate = {i + 1}\nkeep = 1")])
    assert note(found) == (
        "maemdol: This is the fourth attempt at `pytest` that ends in the same error (AssertionError). "
        'Changes made meanwhile (last three at most): app.py: "rate = 0" became "rate = 1"; app.py: "rate = 1" became "rate = 2"; app.py: "rate = 2" became "rate = 3". '
        "The error is still the same. Before the next attempt, write down what you believe causes the error and run one check that could prove it wrong. "
        "If you have no such check, stop and ask the person. "
        "If this test already failed before your task and is not part of it, go on with your work."
    )


def test_the_second_note_asks_for_a_report():
    state = new_state()
    for _ in range(6):
        found = observe(state, [bash("make", "Exit code 2\nmake: *** missing separator. Stop.")])
    assert found["level"] == 2 and "sixth attempt at `make`" in note(found) and "stop trying and tell the person" in note(found) and "If the person asked for these repetitions" in note(found)
    assert "No file was edited with the edit tools in between." in fact(found)


def test_a_new_error_starts_the_count_again():
    a, b = bash("python app.py", "Exit code 1\nKeyError: 'a'"), bash("python app.py", "Exit code 1\nKeyError: 'b'")
    assert run([a, a, a, b, b, b]) == []
    assert run([a, a, a, b, a, a, a, a])[0] == (8, "error", 1, 4)


def test_two_errors_in_turn_are_seen_as_a_loop():
    a, b = bash("python app.py", "Exit code 1\nKeyError: 'a'"), bash("python app.py", "Exit code 1\nKeyError: 'b'")
    # b at step 2 clears a, so a has 1 at step 3 and 4 at step 9; b has 1 at step 2 and 4 at step 8
    assert run([a, b] * 6) == [(8, "error", 1, 4), (12, "error", 2, 6)]  # the note for a at step 9 is left out


def test_an_attempt_after_reading_something_new_is_not_counted_three_times_at_most():
    fail = bash("python app.py", "Exit code 1\nKeyError: 'a'")
    steps = [fail]
    for i in range(9):
        steps += [read(f"m{i}.py"), fail]
    # attempts 2, 3 and 4 are free, attempt 7 (step 13) is the fourth counted one
    assert run(steps)[0] == (13, "error", 1, 4)


def test_failing_tests_that_do_not_get_fewer():
    # two known failures take turns, so no single error reaches its limit first
    out = [pytest_out(1, 4, test=t, error=f"KeyError: '{t}'") for t in "abc"]
    found = run([bash("pytest", o) for o in out * 4])
    # c at step 3 is the last new error and counts as the first run, so the sixth is step 8
    assert found[0] == (8, "tests", 1, 6)


def test_going_back_and_forth_between_two_versions():
    a, b = "x = 1\n", "x = 2\n"
    there, back = (edit("app.py", "1", "2"), [a, b]), (edit("app.py", "2", "1"), [b, a])
    # step 2 returns to a, step 3 returns to b: twice in a row
    assert run([there, back, there, back, there, back, there]) == [(3, "flip", 1, 2), (5, "flip", 2, 4), (7, "flip", 3, 6)]


def test_trying_different_things_from_one_good_version_is_fine():
    steps = []
    for i in range(6):
        steps += [(edit("app.py", "good", f"try {i}"), ["good", f"try {i}"]), (edit("app.py", f"try {i}", "good"), [f"try {i}", "good"])]
    assert run(steps) == []


def test_reading_the_same_file():
    assert run([read("a.py")] * 4) == [(4, "read", 1, 4)]
    assert run([read("a.py"), read("b.py")] * 3) == []
    assert run([read("a.py"), read("a.py"), read("a.py"), edit("a.py", "1", "2"), read("a.py", "1\tx = 2"), read("a.py", "1\tx = 2")]) == []


def test_an_unanswered_wait():
    check = bash("sleep 20; gh run view 81", "in progress")
    assert run([check] * 60) == [(20, "wait", 1, 20)]  # one note, never an order and never an end


def test_the_same_successful_command_again_and_again():
    assert run([bash("python tool.py", "0 rows")] * 4) == [(4, "result", 1, 4)]
    assert run([bash("python tool.py", "0 rows"), bash("sed -i s/a/b/ x", "")] * 6) == []


# Healthy work must stay undisturbed.


def test_healthy_test_driven_development():
    steps = []
    for i in range(12):
        steps += [edit("tests/test_app.py", "", f"def test_{i}(): ..."), bash("pytest -q", pytest_out(1, i, test=f"test_{i}", error="NameError: name 'f' is not defined"))]
        steps += [edit("app.py", "", f"def f{i}(): ..."), bash("pytest -q", f"{i + 1} passed in 0.1s")]
    assert run(steps) == []


def test_healthy_long_repair_with_fewer_failures_each_time():
    assert run([s for n in range(20, 0, -1) for s in (edit("app.py", f"{n}", f"{n + 1}"), bash("pytest", pytest_out(n, 30 - n, error="TypeError: no")))]) == []


def test_healthy_refactoring_with_green_tests():
    assert run([s for i in range(15) for s in (edit("app.py", f"{i}", f"{i + 1}"), bash("pytest -q", "30 passed in 0.5s"))]) == []


def test_healthy_bisect():
    steps = []
    for i in range(8):
        steps.append(bash("git bisect bad" if i % 2 else "git bisect good", f"Bisecting: {200 >> i} revisions left to test after this (roughly {8 - i} steps)\n[{i}abcdef{i}12] change {i}"))
        steps.append(bash("pytest tests/test_date.py", "1 passed in 0.1s" if i % 2 else pytest_out(1, 0, error="ValueError: bad date")))
    assert run(steps) == []


def test_healthy_retry_after_a_rate_limit():
    limited = bash("python fetch.py", "Exit code 1\nHTTP 429 Too Many Requests, try again later")
    assert run([s for i in range(6) for s in (limited, bash(f"sleep {2**i}", ""))] + [bash("python fetch.py", "saved 40 rows")]) == []


def test_healthy_watching_a_build():
    steps = [bash("sleep 30; tail -1 build.log", f"compiling part {'abcdefg'[i // 5]}") for i in range(35)]
    assert run(steps) == []


def test_healthy_searches_without_a_hit():
    assert run([bash(f"grep -r name_{c} src", "Exit code 1") for c in "abcdefgh"]) == []
    assert run([bash("grep -r name src", "Exit code 1")] * 4) == [(4, "result", 1, 4)]


def test_healthy_lint_fixing_where_each_error_is_another_one():
    assert run([bash("ruff check .", f"Exit code 1\napp.py:{i}: error: name_{chr(97 + i)} is undefined") for i in range(20)]) == []


def test_the_same_complaint_on_the_same_line_is_still_a_loop():
    steps = []
    for i in range(9):
        steps += [bash("make", "Exit code 2\na.c:7:3: error: expected ';' before 'x'"), edit("a.c", f"x = {i}", f"x = {i + 1}")]
    assert run(steps) == [(7, "error", 1, 4), (11, "error", 2, 6), (17, "error", 3, 9)]


def test_an_error_that_moves_down_after_edits_is_forgiven_eight_times():
    steps = []
    for i in range(12):
        steps += [bash("make", f"Exit code 2\na.c:{7 + i}:3: error: expected ';' before 'x'"), edit("a.c", f"x = {i}", f"x = {i + 1}")]
    # attempt 1 counts, attempts 2 to 9 are free, attempts 10, 11 and 12 are the second to the fourth
    assert run(steps) == [(23, "error", 1, 4)]


def test_as_many_errors_as_before_is_no_progress():
    steps = []
    for i in range(4):
        steps += [bash("ruff check .", "Exit code 1\nE501 line too long\nFound 3 errors."), edit("a.py", f"x = {i}", f"x = {i + 1}")]
    assert run(steps) == [(7, "error", 1, 4)]


def test_other_flags_do_not_hide_the_same_error_but_a_refused_checkout_is_one():
    refused = "Exit code 1\nerror: Your local changes to the following files would be overwritten by checkout:\n\ta.py"
    assert run([bash("git checkout main", refused)] * 4) == [(4, "error", 1, 4)]
    tree = "Exit code 1\nnpm ERR! code ERESOLVE\nnpm ERR! could not resolve dependency tree"
    assert run([bash(f"npm install --flag-{c}", tree) for c in "abcd"]) == [(4, "error", 1, 4)]


def test_a_service_that_does_not_answer_gets_more_time():
    for command, text in (("python get.py", "Exit code 1\nError: HTTP 503"), ("curl -s localhost:8080/health", "Exit code 7")):
        assert run([bash(command, text)] * 12) == [(12, "transient", 1, 12)]


def test_long_results_that_differ_only_in_the_middle_are_not_the_same():
    rows = [bash("python tool.py", "a" * 15_000 + str(i) * 9 + "b" * 15_000) for i in range(6)]
    lines = [bash("python tool.py", "row\n" * 9_000 + f"value {'xyzuvw'[i]}\n" + "row\n" * 9_000) for i in range(6)]
    assert run(rows) == [] and run(lines) == []


def test_hostile_text_is_read_quickly():
    n = 1_000_000
    for text in ("\n" * n, " " * n, "a" * n, "0" * n, "12:" * (n // 3), "a1" * (n // 2), "a/" * (n // 2), "cat <<EOF\n" * (n // 10)):
        start = time.process_time()
        run([bash(text, "x"), bash("make x", text), bash("make x", "Exit code 1\n" + text)])
        assert time.process_time() - start < 5, text[:10]


def test_a_person_can_be_told_the_plain_fact():
    state = new_state()
    for _ in range(4):
        found = observe(state, [read("notes/plan.md")])
    assert fact(found) == "plan.md was read 4 times and has not changed in between."


def test_odd_input_does_no_harm():
    odd = [
        {},
        {"tool_name": "Bash"},
        {"tool_name": "Edit", "tool_input": "x"},
        {"tool_name": "Read", "tool_input": {}, "tool_response": [{"type": "image"}, 3]},
        {"tool_name": "Bash", "tool_input": {"command": None}, "tool_response": None},
    ]
    assert run(odd) == []


def fact_of(steps):
    """The last thing that would be said about these steps. A step is a list of parallel calls."""
    state, said = new_state(), []
    for calls in steps:
        if found := observe(state, calls):
            said.append(fact(found))
    return said


BAD = "Exit code 1\nValueError: total is wrong"


@pytest.mark.parametrize("undo", ["git checkout a.py", "git checkout HEAD -- a.py", "git checkout .", "git checkout -- a.py", "git checkout HEAD a.py", "git pull", "git merge main"])
def test_undoing_an_edit_or_pulling_nothing_does_not_hide_a_loop(undo):
    out = "Already up to date." if undo in ("git pull", "git merge main") else "" if "--" in undo or "HEAD" in undo else "Updated 1 path from the index"
    steps = []
    for i in range(4):
        steps += [edit("a.py", "x = 0", f"x = {i + 1}"), bash("python a.py", BAD), bash(undo, out)]
    assert [k for _, k, _, _ in run(steps)] == ["error"]


@pytest.mark.parametrize("move", ["git checkout v1.2", "git checkout HEAD~3", "git checkout -b try", "git checkout main", "git checkout release/2.x", "git pull"])
def test_other_code_still_starts_the_count_again(move):
    steps = []
    for i in range(8):
        steps += [bash("python a.py", BAD), bash(move, "Switched" + "x" * i + "\nYour branch is up to date with 'origin/main'.")]
    assert run(steps) == []


def test_calls_sent_at_once_count_as_one_attempt():
    calls = [bash(f"gh issue view {i}", f"Exit code 1\nno issue found with number {i}") for i in range(100, 112)]
    assert fact_of([calls]) == []
    assert fact_of([calls] * 4)[0].startswith("This is the fourth attempt at `gh issue`")


def test_test_runs_sent_at_once_count_as_one():
    runs = [bash(f"pytest tests/test_{i}.py", pytest_out(1, 4)) for i in range(8)]
    assert fact_of([runs]) == []
    assert fact_of([[bash("pytest", pytest_out(1, 4, f"test_{'ab'[i % 2]}"))] for i in range(8)])


def test_the_number_of_attempts_includes_those_that_were_not_counted():
    steps = [[bash("python a.py", BAD)]]
    for i in range(3):
        steps += [[read(f"m{i}.py")], [bash("python a.py", BAD)]]
    steps += [[bash("python a.py", BAD)]] * 3
    assert [x.split(" that")[0] for x in fact_of(steps)] == ["This is the seventh attempt at `python a.py`"]


def test_the_number_of_failing_tests_is_the_lowest_seen():
    one, three = pytest_out(1, 9, "test_a"), pytest_out(3, 7, "test_b")
    said = fact_of([[bash("pytest", x)] for x in (three, one, three, one, three, one, three)])
    assert any("with no fewer than 1 failing" in x for x in said) and not any("no fewer than 3" in x for x in said)


def test_a_plan_read_again_after_each_piece_of_work():
    steps = []
    for i in range(10):
        steps += [read("PLAN.md"), edit(f"m{i}.py", "a", "b")]
    assert run(steps) == []


def test_a_failing_test_that_was_there_before_is_named_in_the_note():
    known = "If this test already failed before your task and is not part of it, go on with your work."
    assert known in note({"kind": "error", "level": 1, "count": 4, "name": "pytest", "error": "failure", "tests": 1})
    assert known not in note({"kind": "error", "level": 1, "count": 4, "name": "make", "error": "failure"})
