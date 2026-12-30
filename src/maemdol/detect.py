"""Follow one agent step by step and find the moments when it repeats itself without progress.

The state is a plain dict, so that it can be kept in a small file between two hook calls.
The live hooks and the replay of an old session use this same code.
"""

from __future__ import annotations

import json
import re

from . import same

TYPE_CHECKING = False  # importing the real one costs 3 ms in every hook
if TYPE_CHECKING:
    from typing import Any

# How often the same thing may happen before (a note, a request to report, the end of the turn if the person allowed that).
LIMITS = {
    "error": (4, 6, 9),  # the same failure again
    "transient": (12, 18, 30),  # a failure that usually goes away: rate limit, timeout, busy server
    "tests": (6, 9, 13),  # failing tests, no fewer than before and with no new error
    "flip": (2, 4, 6),  # a file put back to a version it already had, several times in a row
    "read": (4, 8, 14),  # the same unchanged thing read or searched again
    "result": (4, 7, 11),  # the same command with the same result, one after the other
    "wait": (20,),  # the same check of something that is not ready. Waiting is no mistake, so there is only a note
}
FREE_PASSES = 3  # attempts per error that are not counted because something new was read first
FURTHER_DOWN = 8  # attempts per error that are not counted because the error moved further down the file after an edit
QUIET = 2  # steps without another note of the same weight, since one loop often shows in two ways
KEEP = 200
EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
READS = {"Read", "Grep", "Glob", "NotebookRead"}
SHELLS = {"Bash", "PowerShell"}
SILENT_ONE = re.compile(r"\s*Exit code 1\s*")
WAITING = {"TaskOutput", "BashOutput", "TaskGet", "TaskList", "Monitor", "ListAgents"}


def new_state() -> dict[str, Any]:
    return {"step": 0, "errors": {}, "known": {}, "left": {}, "tests": {}, "files": {}, "flips": {}, "reads": {}, "seen": [], "fresh": False, "last": {}, "changes": [], "spoke": [0, 0]}


def text_of(response: Any) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, list):
        return "\n".join(str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in response)
    return "" if response is None else json.dumps(response, ensure_ascii=False, sort_keys=True)


def base(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def short(text: str, n: int = 60) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 3] + "..."


def describe(name: str, given: dict) -> str:
    """One change in a few words. Uses only what the agent wrote itself."""
    file = base(str(given.get("file_path") or given.get("notebook_path") or "a file"))
    if name == "Edit":
        old, new = str(given.get("old_string", "")).splitlines(), str(given.get("new_string", "")).splitlines()
        gone = next((x for x in old if x.strip() and x not in new), "")
        come = next((x for x in new if x.strip() and x not in old), "")
        if gone and come:
            return f'{file}: "{short(gone)}" became "{short(come)}"'
        return f'{file}: added "{short(come)}"' if come else f'{file}: removed "{short(gone)}"' if gone else f"{file}: edited"
    return f"{file}: written anew" if name == "Write" else f"{file}: edited"


def _trim(d: dict) -> None:
    while len(d) > KEEP:
        d.pop(next(iter(d)))


def _level(kind: str, count: int) -> int:
    """1, 2 or 3 when the count has just reached a limit, 0 otherwise. Past the last limit it stays 3."""
    limits = LIMITS[kind]
    return limits.index(count) + 1 if count in limits else 3 if len(limits) == 3 and count > limits[2] else 0


def observe(state: dict, calls: list[dict], versions: dict[int, list[str]] | None = None) -> dict | None:
    """Take in the tool calls of one step. Returns the most serious finding, or None.

    versions: for an edit, by its place in calls, the fingerprints of the file before and after it.
    """
    state["step"] += 1
    found: list[dict] = []
    ran: list[tuple[str, str, str]] = []  # what was run, its command line, its output

    def report(kind: str, count: int, **more: Any) -> None:
        if level := _level(kind, count):
            found.append({"kind": kind, "level": level, "count": count, "step": state["step"], **more})

    for place, call in enumerate(calls):
        name, given = str(call.get("tool_name", "")), call.get("tool_input") or {}
        if not isinstance(given, dict):
            continue
        text = text_of(call.get("tool_response"))
        broken = call["failed"] if "failed" in call else same.failed(text) if name in SHELLS else bool(same.FAILED.match(text))
        what = json.dumps({k: v for k, v in given.items() if k not in ("description", "timeout")}, sort_keys=True, ensure_ascii=False)
        command = same.clip(str(given.get("command") or ""))
        group = same.program(command) if name in SHELLS else ""
        if group in same.ANSWERS and SILENT_ONE.fullmatch(text):
            broken = False
        if name in SHELLS and same.MOVES.search(command) and (not broken and not same.UNMOVED.search(text) or "Bisecting:" in text):
            state["errors"], state["tests"], state["left"] = {}, {}, {}  # other code is in place now

        if broken:
            _failure(state, name, given, what, command, text, report)
        elif name in SHELLS and (counts := same.test_counts(text)):
            _all_pass(state, command, counts)
        elif name in SHELLS and not same.ERROR.search(same.clip(text)):
            _forget(state, group)  # it worked this time
        if name in EDITS and not broken:
            file = str(given.get("file_path") or given.get("notebook_path") or "")
            state["changes"] = [*state["changes"], [state["step"], describe(name, given)]][-8:]
            state["reads"] = {}  # looking at a plan again after each piece of work is fine
            _versions(state, file, (versions or {}).get(place, []), report)
        elif name in SHELLS and not broken:
            if not same.test_counts(text):  # running green tests again, to be sure, is fine
                ran.append((name + what, command, text))
        elif name in READS and not broken:
            _read(state, name, given, what, text, report)
        elif name in WAITING and not broken:
            _same_result(state, name + what, text, "wait", name, report)
    if any(str(c.get("tool_name")) in EDITS or str(c.get("tool_name")) in SHELLS and same.test_counts(text_of(c.get("tool_response"))) for c in calls):
        state["last"] = {k: v for k, v in state["last"].items() if v[2] == "wait"}
    for key in [k for k, v in state["last"].items() if v[2] == "result"]:
        if ran and key not in {same.digest(w) for w, _, _ in ran}:
            del state["last"][key]  # another command came in between, so the world may have changed
    for what, command, text in ran:
        _same_result(state, what, text, "wait" if same.WAITS.search(command) else "result", same.program(command), report)
    for part in ("errors", "known", "left", "tests", "files", "flips", "reads", "last"):
        _trim(state[part])
    state["seen"] = state["seen"][-KEEP:]
    if not found:
        return None
    worst = max(found, key=lambda f: (f["level"], f["count"]))
    at, level = state["spoke"]
    if at and worst["level"] <= level < 3 and state["step"] - at <= QUIET:
        return None
    state["spoke"] = [state["step"], worst["level"]]
    return worst


def _failure(state: dict, name: str, given: dict, what: str, command: str, text: str, report: Any) -> None:
    group = same.program(command) if name in SHELLS else f"{name} {given.get('file_path', '')}"
    lines = same.error_lines(text)
    # A failure without a word, or of a command such as "git switch x", is the same only for the very same call.
    key = same.error_key(text) if lines and not same.MOVES.search(command) else same.digest(what)
    known = state["known"].setdefault(group, [])
    counts = same.test_counts(text)
    before = state["tests"].get(group)
    better = bool(counts and before and (counts[0] < before[0] or counts[1] > before[1]))
    new = key not in known
    fresh, state["fresh"] = state["fresh"], False
    if new:
        state["known"][group] = [*known, key][-20:]
    left, least = same.amount(text), state["left"].get(group)
    if not counts and not new and least is not None and left < least:
        better = True  # the same kind of error, but fewer of them
    if new or better:
        _forget(state, group)
    if new or least is None or left < least:
        state["left"][group] = left
    if counts:
        if new or better or not before:
            state["tests"][group] = [min(counts[0], before[0]) if before else counts[0], max(counts[1], before[1]) if before else counts[1], 1, state["step"], state["step"]]
        elif before[-1] != state["step"]:  # calls sent together are one attempt
            before[2] += 1
            before[4:] = [state["step"]]
            report("tests", before[2], name=group, tests=before[0], changes=_since(state, before[3]))
    full = same.digest(group + key + (same.targets(command) if name in SHELLS else what))
    # count, free passes used, first step, group, line of the error, passes used because it moved down, step of the last attempt
    row = state["errors"].setdefault(full, [0, 0, state["step"], group, 0, 0, 0])
    if row[6] == state["step"]:
        return  # sent together with the last one, so the agent has not seen that failure yet
    edited, down = bool(state["changes"]) and state["changes"][-1][0] > row[6], same.place(text)
    lower, row[4], row[6] = 0 < row[4] < down, down, state["step"]
    if fresh and row[0] and row[1] < FREE_PASSES:
        row[1] += 1
        return
    if lower and edited and row[5] < FURTHER_DOWN:
        row[5] += 1
        return
    row[0] += 1
    more = {"tests": counts[0]} if counts else {}
    report("transient" if same.temporary(text, group) else "error", row[0], name=group, times=row[0] + row[1] + row[5], error=same.error_name(text), changes=_since(state, row[2]), **more)


def _forget(state: dict, group: str) -> None:
    state["errors"] = {k: v for k, v in state["errors"].items() if v[3] != group}
    state["left"].pop(group, None)


def _all_pass(state: dict, command: str, counts: tuple[int, int]) -> None:
    """A green run ends the story of the earlier failures of this program."""
    group = same.program(command)
    state["tests"].pop(group, None)
    state["known"].pop(group, None)
    _forget(state, group)
    state["flips"] = {}


def _since(state: dict, step: int) -> list[str]:
    return [text for at, text in state["changes"] if at > step][-3:]


def _versions(state: dict, file: str, versions: list[str], report: Any) -> None:
    past = state["files"].setdefault(file, [])
    for i, version in enumerate(versions):
        if past and past[-1] == version:
            continue
        if version in past:
            state["flips"][file] = state["flips"].get(file, 0) + 1
            if i == len(versions) - 1:
                report("flip", state["flips"][file], name=base(file), changes=_since(state, 0))
        else:
            state["flips"][file] = 0
        past.append(version)
    state["files"][file] = past[-30:]


def _read(state: dict, name: str, given: dict, what: str, text: str, report: Any) -> None:
    where = str(given.get("file_path") or given.get("path") or "") + "|" + str(given.get("pattern", ""))
    mark = same.digest(name + where)
    if mark not in state["seen"]:
        state["seen"].append(mark)
        state["fresh"] = True
    file = str(given.get("file_path", ""))
    row = state["reads"].setdefault(same.digest(name + what), [0, "", file])
    result = same.digest(text)
    # Claude Code answers an unchanged repeat with a short remark in place of the content.
    row[0] = row[0] + 1 if result == row[1] or text.lstrip().startswith(("<system-reminder>File unchanged", "File unchanged", "Wasted call")) else 1
    row[1] = result
    shown = base(file) if file else f'{name} "{short(str(given.get("pattern", "")), 40)}"'
    report("read", row[0], name=shown)


def _same_result(state: dict, what: str, text: str, kind: str, name: str, report: Any) -> None:
    key, result = same.digest(what), same.digest("\n".join(same.plain(x) for x in same.clip(text).splitlines()))
    row = state["last"].setdefault(key, [0, "", kind])
    row[0] = row[0] + 1 if result == row[1] else 1
    row[1] = result
    report(kind, row[0], name=name)


def ordinal(n: int) -> str:
    small = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]
    if n < len(small):
        return small[n]
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def fact(f: dict) -> str:
    """What was seen, without advice."""
    n, name = f.get("times", f["count"]), f["name"]
    changes = f.get("changes") or []
    listed = " Changes made meanwhile (last three at most): " + "; ".join(changes) + "." if changes else ""
    if f["kind"] == "error":
        tail = f"{listed} The error is still the same." if changes else " No file was edited with the edit tools in between."
        return f"This is the {ordinal(n)} attempt at `{name}` that ends in the same error ({f['error']}).{tail}"
    if f["kind"] == "transient":
        return f"This is the {ordinal(n)} time `{name}` ends in the same temporary failure ({f['error']})."
    if f["kind"] == "tests":
        return f"`{name}` has now run {n} times with no fewer than {f['tests']} failing and no new error.{listed}"
    if f["kind"] == "flip":
        return f"{name} was put back to a version it already had, {n} times in a row. The edits go back and forth.{listed}"
    if f["kind"] == "read":
        return f"{name} was read {n} times and has not changed in between."
    if f["kind"] == "wait":
        return f"`{name}` was checked {n} times and the answer is still the same."
    return f"`{name}` was run {n} times in a row with the same result."


ADVICE = {
    "error": "Before the next attempt, write down what you believe causes the error and run one check that could prove it wrong. If you have no such check, stop and ask the person.",
    "transient": "Wait longer between attempts, or tell the person that the service is not answering.",
    "tests": "Before the next change, write down what you believe is wrong and run one check that could prove it wrong. If the task cannot be done as given, say so.",
    "flip": "Say what each version was meant to fix and why both fail, then look for a third explanation, or ask the person.",
    "read": "Use what you already have. If the answer is not in there, say what is missing and look somewhere else.",
    "result": "Running it again will not tell you more. Change something, look somewhere else, or report what you have.",
    "wait": "Wait longer between checks, run the wait in the background, or tell the person that it is still not ready.",
}


def note(f: dict) -> str:
    known = " If this test already failed before your task and is not part of it, go on with your work." if f.get("tests") else ""
    if f["level"] == 1:
        return f"maemdol: {fact(f)} {ADVICE[f['kind']]}{known}"
    return (
        f"maemdol: {fact(f)} You were told about this before. If the person asked for these repetitions, or something has moved forward that this count cannot see, go on. "
        "If not, stop trying and tell the person what you tried, what stayed the same, what you think the cause is, and what you need from them. Do not present the task as done." + known
    )
