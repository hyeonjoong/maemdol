import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from maemdol import hooks
from maemdol.cli import main

FAIL = {"tool_name": "Bash", "tool_input": {"command": "make"}, "tool_use_id": "t", "tool_response": "Exit code 2\nfatal: no rule"}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("MAEMDOL_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


def step(*calls, session="s1", event="PostToolBatch", cwd=".", **more):
    return {"hook_event_name": event, "session_id": session, "cwd": str(cwd), "tool_calls": list(calls), **more}


def test_note_then_report_then_end_of_turn():
    out = [hooks.handle(step(FAIL), may_stop=True) for _ in range(10)]
    assert [i + 1 for i, o in enumerate(out) if o] == [4, 6, 9]
    assert out[3]["hookSpecificOutput"]["hookEventName"] == "PostToolBatch"
    assert "fourth attempt at `make`" in out[3]["hookSpecificOutput"]["additionalContext"]
    assert out[8] == {
        "continue": False,
        "stopReason": "maemdol ended this turn. This is the ninth attempt at `make` that ends in the same error (exit code 2). "
        "No file was edited with the edit tools in between. The agent was told twice and went on. Tell it something new, or change the task.",
    }


def test_without_leave_it_only_talks():
    out = [hooks.handle(step(FAIL)) for _ in range(12)]
    assert [i + 1 for i, o in enumerate(out) if o] == [4, 6]


def test_a_message_from_the_person_starts_from_zero_but_a_background_notice_does_not():
    for _ in range(3):
        hooks.handle(step(FAIL))
    hooks.handle(step(event="UserPromptSubmit", prompt="<task-notification>done</task-notification>"))
    assert hooks.handle(step(FAIL))
    for _ in range(3):
        hooks.handle(step(event="UserPromptSubmit", prompt="try again"))
        assert not hooks.handle(step(FAIL))


def test_sessions_and_subagents_are_counted_apart(home):
    for _ in range(3):
        for more in ({"session": "s1"}, {"session": "s2"}, {"session": "s1", "agent_id": "a1"}):
            assert not hooks.handle(step(FAIL, **more))
    assert sorted(f.name for f in home.glob("*.json")) == ["s1_.maemdol.json", "s1_a1.maemdol.json", "s2_.maemdol.json"]


def test_reading_again_after_a_compaction_is_fine():
    look = {"tool_name": "Read", "tool_input": {"file_path": "a.py"}, "tool_response": "1\tx"}
    for _ in range(3):
        assert not hooks.handle(step(look))
    hooks.handle(step(event="PostCompact"))
    assert not hooks.handle(step(look))


def test_edits_undone_on_disk_are_seen(tmp_path):
    f = tmp_path / "app.py"
    f.write_text("x = 1\n", encoding="utf-8")
    out = []
    for old, new in (("x = 1", "x = 2"), ("x = 2", "x = 1"), ("x = 1", "x = 2")):
        f.write_text(new + "\n", encoding="utf-8")
        out.append(hooks.handle(step({"tool_name": "Edit", "tool_input": {"file_path": str(f), "old_string": old, "new_string": new}, "tool_response": "ok"}, cwd=tmp_path)))
    assert out[:2] == [{}, {}]
    assert "app.py was put back to a version it already had, 2 times in a row." in out[2]["hookSpecificOutput"]["additionalContext"]


def test_many_at_once_lose_no_count():
    def one(_):
        return hooks.handle(step(FAIL))

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(one, range(30)))
    state = json.loads(hooks.state_file("s1", "").read_text(encoding="utf-8"))
    assert state["step"] == 30
    assert [row[0] for row in state["errors"].values()] == [30]


def test_broken_state_and_old_lock_do_not_get_in_the_way(home):
    home.mkdir()
    file = hooks.state_file("s1", "")
    file.write_text('{"step": "many"}', encoding="utf-8")
    lock = file.with_suffix(".lock")
    lock.write_text("", encoding="utf-8")
    os.utime(lock, (time.time() - 60, time.time() - 60))
    assert hooks.handle(step(FAIL)) == {}
    assert json.loads(file.read_text(encoding="utf-8"))["step"] == 1 and not lock.exists()


def test_old_counts_are_thrown_away(home):
    home.mkdir()
    old, foreign = home / "gone_.maemdol.json", home / "taxes.json"
    for f in (old, foreign):
        f.write_text("{}", encoding="utf-8")
        os.utime(f, (time.time() - 15 * 86400,) * 2)
    hooks.handle(step(FAIL))
    assert sorted(f.name for f in home.glob("*.json")) == ["s1_.maemdol.json", "taxes.json"]


def test_a_session_name_cannot_leave_the_folder(home):
    assert hooks.state_file("../../x", "/etc").parent == home


def test_the_real_command_ignores_files_planted_in_the_project(tmp_path, home):
    for name in ("json.py", "maemdol.py", "zlib.py", "re.py"):
        (tmp_path / name).write_text("raise SystemExit('planted')\n", encoding="utf-8")
    env = os.environ | {"MAEMDOL_HOME": str(home)}
    for i in range(1, 5):
        r = subprocess.run([sys.executable, "-P", "-m", "maemdol", "hook"], input=json.dumps(step(FAIL)).encode(), capture_output=True, cwd=tmp_path, env=env)
        assert (r.returncode, r.stderr) == (0, b"")
        assert bool(r.stdout) == (i == 4)


def run_hook(data, home, *more, **env):
    return subprocess.run([sys.executable, "-P", "-m", "maemdol", "hook", *more], input=data, capture_output=True, env=os.environ | {"MAEMDOL_HOME": str(home)} | env, timeout=30)


@pytest.mark.parametrize(
    "data",
    [b"", b"{", b"[]", b"\xff\xfe", b'{"hook_event_name": "PostToolBatch", "tool_calls": 7}', b"[" * 100_000],
    ids=["empty", "cut off", "a list", "not utf-8", "wrong type", "very deep"],
)
def test_garbage_on_stdin_is_met_with_silence(data, home):
    r = run_hook(data, home)
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")


def test_a_folder_that_cannot_be_used_is_met_with_silence(tmp_path):
    (tmp_path / "file").write_text("x", encoding="utf-8")
    r = run_hook(json.dumps(step(FAIL)).encode(), tmp_path / "file" / "below")
    assert (r.returncode, r.stdout, r.stderr) == (0, b"", b"")


def test_the_hook_gives_up_by_itself(home):
    """Input that never ends: the pipe stays open."""
    start = time.monotonic()
    p = subprocess.Popen([sys.executable, "-P", "-m", "maemdol", "hook"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=os.environ | {"MAEMDOL_HOME": str(home)})
    try:
        assert p.wait(timeout=30) == 0
        assert time.monotonic() - start >= hooks.TIME_LIMIT - 0.5
        assert (p.stdout.read(), p.stderr.read()) == (b"", b"")
    finally:
        p.kill()
        for pipe in (p.stdin, p.stdout, p.stderr):
            pipe.close()


def test_the_command_ends_a_turn_only_when_asked_to(home):
    data = json.dumps(step(FAIL)).encode()
    for _ in range(8):
        hooks.handle(step(FAIL))
    assert run_hook(data, home).stdout == b""  # the ninth, without the option
    assert json.loads(run_hook(data, home, "--may-stop").stdout)["continue"] is False


OTHER = {"model": "haiku", "hooks": {"PostToolBatch": [{"hooks": [{"type": "command", "command": "my-own hook"}]}], "Stop": []}}
SETTINGS = Path(".claude/settings.local.json")


def settings(tmp_path, monkeypatch, content):
    monkeypatch.chdir(tmp_path)
    SETTINGS.parent.mkdir()
    if content is not None:
        SETTINGS.write_bytes(content)


def test_connect_leaves_the_rest_alone(tmp_path, monkeypatch, capsys):
    before = json.dumps(OTHER).encode()
    settings(tmp_path, monkeypatch, before)
    assert main(["connect"]) == 0
    assert "They never end a turn unless you add --may-stop." in capsys.readouterr().out
    now = json.loads(SETTINGS.read_text(encoding="utf-8"))
    assert now["model"] == "haiku" and set(now["hooks"]) == {"PostToolBatch", "UserPromptSubmit", "PostCompact", "Stop"}
    assert [e["hooks"][0]["command"] for e in now["hooks"]["PostToolBatch"]] == ["my-own hook", hooks.command()]
    assert "--may-stop" not in SETTINGS.read_text(encoding="utf-8") and " -P -m maemdol hook" in hooks.command()
    assert (SETTINGS.parent / "settings.local.json.before-maemdol-1").read_bytes() == before
    assert main(["connect"]) == 0
    assert "already" in capsys.readouterr().out
    assert main(["connect", "--may-stop"]) == 0
    assert SETTINGS.read_text(encoding="utf-8").count("hook --may-stop") == 3
    assert main(["disconnect"]) == 0
    assert SETTINGS.read_bytes() == before


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"{}",
        b'{\r\n\t"model":"haiku",   "a": [1,2]\r\n}',
        '{"note": "\\ud55c \ud55c\uae00", "hooks": {}}\n\n'.encode(),
        json.dumps(OTHER, indent=7).encode(),
        b'{"n": 1.0e3, "n2": 1E400}',
    ],
)
def test_disconnect_restores_every_byte(tmp_path, monkeypatch, content):
    settings(tmp_path, monkeypatch, content)
    for _ in range(2):
        assert main(["connect"]) == 0 and SETTINGS.read_bytes() != content
        assert main(["disconnect"]) == 0 and SETTINGS.read_bytes() == content


def test_disconnect_leaves_no_file_where_there_was_none(tmp_path, monkeypatch):
    settings(tmp_path, monkeypatch, None)
    assert main(["connect"]) == 0 and SETTINGS.exists()
    assert main(["disconnect"]) == 0 and list(SETTINGS.parent.iterdir()) == []


def test_disconnect_keeps_what_was_changed_since(tmp_path, monkeypatch):
    settings(tmp_path, monkeypatch, json.dumps(OTHER).encode())
    main(["connect"])
    now = json.loads(SETTINGS.read_text(encoding="utf-8"))
    SETTINGS.write_text(json.dumps(now | {"added": "later"}), encoding="utf-8")
    assert main(["disconnect"]) == 0
    assert json.loads(SETTINGS.read_text(encoding="utf-8")) == OTHER | {"added": "later"}


@pytest.mark.skipif(os.name == "nt", reason="links need special rights on Windows")
def test_a_link_stays_a_link_and_permissions_stay(tmp_path, monkeypatch):
    settings(tmp_path, monkeypatch, None)
    real = tmp_path / "dotfiles.json"
    real.write_bytes(b"{ }")
    real.chmod(0o600)
    SETTINGS.symlink_to(real)
    main(["connect"])
    assert SETTINGS.is_symlink() and b"maemdol" in real.read_bytes() and real.stat().st_mode & 0o777 == 0o600
    main(["disconnect"])
    assert SETTINGS.is_symlink() and real.read_bytes() == b"{ }"


@pytest.mark.parametrize("content", [b"{ // comment\n}", b"[]", b'{"hooks": []}', b"\xff"])
def test_unreadable_settings_are_not_touched(tmp_path, monkeypatch, capsys, content):
    settings(tmp_path, monkeypatch, content)
    assert main(["connect"]) == 1
    assert "was not changed" in capsys.readouterr().err
    assert SETTINGS.read_bytes() == content
