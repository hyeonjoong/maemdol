import json
from pathlib import Path

from maemdol.cli import main
from maemdol.replay import replay, steps

EXAMPLE = Path(__file__).parent.parent / "examples" / "stuck-session.jsonl"


def test_replay_of_the_example(capsys):
    assert main(["replay", str(EXAMPLE)]) == 0
    swaps = (
        'Changes made meanwhile (last three at most): store.py: "return row[key]" became "return row.get(key, 0)"; '
        'store.py: "return row.get(key, 0)" became "return row[key]"; store.py: "return row[key]" became "return row.get(key, 0)".'
    )
    assert capsys.readouterr().out == (
        "stuck-session.jsonl: 14 steps with tools, 2 moments to speak\n\n"
        f"step 7, note: store.py was put back to a version it already had, 2 times in a row. The edits go back and forth. {swaps}\n"
        "  7 more steps followed in the same turn.\n\n"
        f"step 11, asked to report: store.py was put back to a version it already had, 4 times in a row. The edits go back and forth. {swaps}\n"
        "  3 more steps followed in the same turn.\n"
    )


def record(kind, content, **more):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content, **more.pop("m", {})}, **more})


def session(tmp_path, *lines):
    f = tmp_path / "s.jsonl"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def call(i, command="make", message=None):
    use = [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": command}}]
    return record("assistant", use, m={"id": message or f"m{i}"}), record("user", [{"type": "tool_result", "tool_use_id": f"t{i}", "content": "Exit code 2\nfatal: no rule", "is_error": True}])


def test_a_message_from_the_person_resets_and_ends_the_count_of_what_followed(tmp_path):
    lines = [record("user", "build it")]
    for i in range(5):
        lines += call(i)
    lines.append(record("user", "try once more"))
    for i in range(5, 8):
        lines += call(i)
    r = replay(session(tmp_path, *lines))
    assert (r["steps"], r["turns"]) == (8, 2)
    assert [(f["at"], f["level"], f["followed"]) for f in r["spoken"]] == [(4, 1, 1)]


def test_parallel_calls_are_one_step_and_repeated_records_count_once(tmp_path):
    lines = [record("user", "go")]
    for i in range(4):
        lines += call(i, message="same")
    lines += [*call(3, message="same"), "not json", "[]", '"text"', '{"type": "user", "message": null}']
    file = session(tmp_path, *lines)
    assert [(what, len(calls)) for what, calls in steps(file)] == [("person", 0), ("tools", 4)]
    r = replay(file)
    assert r["steps"] == 1 and r["spoken"] == []  # the agent has not seen the first failure yet


def test_the_end_of_a_turn_is_shown_once(tmp_path):
    lines = [record("user", "go")]
    for i in range(12):
        lines += call(i)
    assert [(f["at"], f["level"], f["followed"]) for f in replay(session(tmp_path, *lines))["spoken"]] == [(4, 1, 8), (6, 2, 6), (9, 3, 3)]


def test_counts_only_prints_no_text(tmp_path, capsys):
    lines = [record("user", "go")]
    for i in range(6):
        lines += call(i, command="make secret-target")
    assert main(["replay", "--counts", str(session(tmp_path, *lines))]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "1 sessions, 6 steps with tools, 1 sessions with at least one moment to speak"
    assert [x.split() for x in out.splitlines()[1:]] == [["error", "note", "1"], ["error", "asked", "to", "report", "1"]]
    assert "secret" not in out


def test_a_missing_file_is_named(capsys):
    assert main(["replay", "nowhere.jsonl"]) == 2
    assert "There is no file nowhere.jsonl" in capsys.readouterr().err
