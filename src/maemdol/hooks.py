"""Hooks for Claude Code: after every step of the agent, look at what it did and speak only when it repeats itself."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from .detect import EDITS, fact, new_state, note, observe
from .same import digest

TYPE_CHECKING = False  # the real one costs 3 ms per hook
if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Any

EVENTS = ("PostToolBatch", "UserPromptSubmit", "PostCompact")
BIGGEST_FILE = 2_000_000
KEEP_DAYS = 14
TIME_LIMIT = 3.0  # seconds for one hook, then it gives up in silence
OURS = " -P -m maemdol hook"
MAY_STOP = " --may-stop"


class SettingsError(Exception):
    pass


def home() -> Path:
    return Path(os.environ.get("MAEMDOL_HOME") or Path.home() / ".maemdol")


def state_file(session: str, agent: str) -> Path:
    safe = "".join(c for c in f"{session}_{agent}" if c.isalnum() or c in "-_")[:100]
    return home() / f"{safe or 'unknown'}.maemdol.json"


@contextmanager
def locked(file: Path, wait: float = 2.0) -> Iterator[None]:
    """One hook at a time per session. A lock left behind by a killed process is removed after ten seconds."""
    lock = file.with_suffix(".lock")
    end = time.monotonic() + wait
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except (FileExistsError, PermissionError):  # Windows reports a lock that is just being deleted as PermissionError
            try:
                if time.time() - lock.stat().st_mtime > 10:
                    lock.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.monotonic() > end:
                raise TimeoutError(f"{lock} is held by another process") from None
            time.sleep(0.01)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def load(file: Path) -> dict[str, Any]:
    fresh = new_state()
    try:
        kept = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fresh
    good = isinstance(kept, dict) and all(isinstance(kept.get(k), type(v)) for k, v in fresh.items())
    return kept if good else fresh


def save(file: Path, state: dict) -> None:
    tmp = file.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(file)


def tidy(folder: Path) -> None:
    for f in folder.glob("*.maemdol.*"):  # only files with our own ending, the folder may hold others
        try:
            if time.time() - f.stat().st_mtime > KEEP_DAYS * 86400:
                f.unlink()
        except OSError:
            pass


def before_and_after(given: dict, after: str) -> list[str]:
    """Fingerprints of a file before and after an edit. The text before is worked out by undoing the edit."""
    old, new = given.get("old_string"), given.get("new_string")
    if isinstance(old, str) and isinstance(new, str) and new and not given.get("replace_all") and after.count(new) == 1:
        return [digest(after.replace(new, old)), digest(after)]
    return [digest(after)]


def versions(calls: list[dict], cwd: str) -> dict[int, list[str]]:
    out = {}
    for i, c in enumerate(calls):
        given = c.get("tool_input")
        if c.get("tool_name") not in EDITS or not isinstance(given, dict):
            continue
        file = Path(cwd, str(given.get("file_path") or given.get("notebook_path") or ""))
        try:
            if file.is_file() and file.stat().st_size <= BIGGEST_FILE:
                out[i] = before_and_after(given, file.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n"))
        except OSError:
            pass
    return out


def handle(d: dict, may_stop: bool = False) -> dict:
    event = d.get("hook_event_name")
    if event not in EVENTS:
        return {}
    file = state_file(str(d.get("session_id", "")), str(d.get("agent_id") or ""))
    if event == "UserPromptSubmit":
        # A person spoke, so there is something new to go on. A notice from a background task is not a person.
        if not str(d.get("prompt", "")).lstrip().startswith("<task-notification>") and file.exists():
            with locked(file):
                save(file, new_state())
        return {}
    if event == "PostCompact":
        if file.exists():
            with locked(file):
                state = load(file)
                state["reads"] = {}  # what was read is gone from view, so reading it again is right
                save(file, state)
        return {}
    calls = [c for c in d.get("tool_calls") or [] if isinstance(c, dict)]
    if not file.parent.is_dir():
        file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not file.exists():
        tidy(file.parent)
    with locked(file):
        state = load(file)
        found = observe(state, calls, versions(calls, str(d.get("cwd") or ".")))
        if found and found["level"] == 3 and may_stop:
            state = new_state()  # the turn ends here, the next one starts from zero
        save(file, state)
    if not found or (found["level"] == 3 and not may_stop):
        return {}
    if found["level"] == 3:
        return {"continue": False, "stopReason": f"maemdol ended this turn. {fact(found)} The agent was told twice and went on. Tell it something new, or change the task."}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": note(found)}}


def _give_up(*_: Any) -> None:
    raise TimeoutError


def _start_clock() -> None:
    if hasattr(signal, "setitimer"):
        signal.signal(signal.SIGALRM, _give_up)
        signal.setitimer(signal.ITIMER_REAL, TIME_LIMIT)
    else:  # Windows
        import threading

        clock = threading.Timer(TIME_LIMIT, os._exit, (0,))
        clock.daemon = True
        clock.start()


def hook(may_stop: bool = False) -> int:
    """Whatever goes wrong here, the agent and the person are not bothered with it."""
    try:
        _start_clock()
        d = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        out = handle(d if isinstance(d, dict) else {}, may_stop)
        if hasattr(signal, "setitimer"):
            signal.setitimer(signal.ITIMER_REAL, 0)
        if out:
            sys.stdout.buffer.write((json.dumps(out) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
    except Exception:
        pass
    return 0


def command(may_stop: bool = False) -> str:
    # -P keeps Python from importing files of the project it runs in, such as a planted json.py.
    return f'"{Path(sys.executable).as_posix()}"{OURS}' + (MAY_STOP if may_stop else "")


def _read_settings(file: Path) -> tuple[bytes | None, dict]:
    """The bytes of the file, None if there is none, and what they say."""
    try:
        old = file.read_bytes() if file.exists() else None
        data = json.loads(old.decode("utf-8")) if old and old.strip() else {}
        if not isinstance(data, dict):
            raise ValueError("it does not hold an object")
        hooks = data.get("hooks", {})
        if not isinstance(hooks, dict) or not all(isinstance(v, list) for v in hooks.values()):
            raise ValueError("hooks has an unexpected form")
    except (OSError, ValueError) as e:
        raise SettingsError(f"{file} was not changed because it cannot be read: {e}") from e
    return old, data


def _write(file: Path, new: bytes) -> None:
    """All or nothing. A link stays a link, and the permissions stay as they are."""
    file = file.resolve()
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(f"{file.name}.maemdol-tmp-{os.getpid()}")
    try:
        tmp.write_bytes(new)
        if file.exists():
            tmp.chmod(file.stat().st_mode & 0o777)
        tmp.replace(file)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        raise SettingsError(f"{file} was not changed because it cannot be written: {e}") from e


def _copy_name(file: Path, n: int) -> Path:
    return file.with_name(f"{file.name}.before-maemdol-{n}")


def _keep_copy(file: Path, old: bytes | None) -> Path | None:
    """Keep every earlier version under its own name."""
    if old is None:
        return None
    n = 1
    while _copy_name(file, n).exists():
        n += 1
    try:
        with _copy_name(file, n).open("xb") as f:
            f.write(old)
        _copy_name(file, n).chmod(file.stat().st_mode & 0o777)
    except OSError as e:
        raise SettingsError(f"{file} was not changed because no copy of it could be made: {e}") from e
    return _copy_name(file, n)


def _ours(h: Any) -> bool:
    c = h.get("command") if isinstance(h, dict) else None
    return isinstance(c, str) and c.removesuffix(MAY_STOP).endswith(OURS)


def _without_ours(hooks: dict) -> tuple[dict, bool]:
    out, removed = {}, False
    for event, entries in hooks.items():
        kept = []
        for entry in entries:
            inner = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(inner, list) and any(_ours(h) for h in inner):
                removed = True
                rest = [h for h in inner if not _ours(h)]
                if rest:
                    kept.append({**entry, "hooks": rest})
            else:
                kept.append(entry)
        if kept or not entries:
            out[event] = kept
    return out, removed


def _with_ours(data: dict, what: str) -> bytes:
    """The settings file as connect writes it."""
    hooks, _ = _without_ours(data.get("hooks", {}))
    for event in EVENTS:
        hooks[event] = [*hooks.get(event, []), {"hooks": [{"type": "command", "command": what, "timeout": 10}]}]
    return (json.dumps({**data, "hooks": hooks}, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def connect(file: Path, may_stop: bool = False) -> tuple[bool, Path | None]:
    """Add the hooks. Returns whether anything changed and where the old file was kept."""
    old, data = _read_settings(file)
    new = _with_ours(data, command(may_stop))
    if json.loads(new) == data:
        return False, None
    copy = _keep_copy(file, old)
    _write(file, new)
    return True, copy


def disconnect(file: Path) -> tuple[bool, Path | None]:
    """Take the hooks out. If nothing else changed since connect, the file is again what it was, byte for byte."""
    old, data = _read_settings(file)
    hooks, removed = _without_ours(data.get("hooks", {}))
    if not removed:
        return False, None
    what = next(h["command"] for entries in data["hooks"].values() for e in entries if isinstance(e, dict) for h in e.get("hooks") or [] if _ours(h))
    n = 1
    while _copy_name(file, n).exists():
        n += 1
    for copy in [_copy_name(file, i) for i in range(n - 1, 0, -1)]:
        try:
            before, was = _read_settings(copy)
        except SettingsError:
            continue
        if not _without_ours(was.get("hooks", {}))[1] and _with_ours(was, what) == old:
            _write(file, before)
            return True, None
    if _with_ours({}, what) == old:  # there was no file before connect
        file.resolve().unlink()
        return True, None
    if hooks:
        data["hooks"] = hooks
    else:
        del data["hooks"]
    copy = _keep_copy(file, old)
    _write(file, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return True, copy
