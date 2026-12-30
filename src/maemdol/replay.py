"""Run the detector over a finished Claude Code session, without changing anything."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .detect import EDITS, new_state, observe
from .hooks import before_and_after


def steps(file: Path) -> Iterator[tuple[str, list[dict]]]:
    """("person", []) for a typed message, ("compact", []) for a compaction, ("tools", calls) for one step of the agent."""
    asked: dict[str, tuple[str, Any]] = {}
    done: set[str] = set()
    batch: list[dict] = []
    message = side = None
    with file.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            m = d.get("message") if isinstance(d, dict) else None
            if not isinstance(d, dict):
                continue
            if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                if batch:
                    yield "tools", batch
                    batch = []
                yield "compact", []
                continue
            if not isinstance(m, dict) or d.get("type") not in ("user", "assistant"):
                continue
            if side is None:
                side = bool(d.get("isSidechain"))
            if bool(d.get("isSidechain")) != side:  # another agent's steps written into the same file
                continue
            content = m.get("content")
            blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            if d["type"] == "assistant":
                for b in blocks:
                    if b.get("type") == "tool_use":
                        if batch and m.get("id") != message:
                            yield "tools", batch
                            batch = []
                        message = m.get("id")
                        asked[str(b.get("id"))] = (str(b.get("name")), b.get("input"))
                continue
            results = [b for b in blocks if b.get("type") == "tool_result"]
            for b in results:
                key = str(b.get("tool_use_id"))
                if key in asked and key not in done:
                    done.add(key)
                    name, given = asked[key]
                    call = {"tool_name": name, "tool_input": given, "tool_response": b.get("content")}
                    if b.get("is_error"):
                        call["failed"] = True
                    more = d.get("toolUseResult")
                    batch.append(call | ({"result": more} if isinstance(more, dict) else {}))
            if results or d.get("isMeta") or d.get("isCompactSummary"):
                continue
            text = content if isinstance(content, str) else "\n".join(str(b.get("text", "")) for b in blocks)
            if text.strip() and not text.lstrip().startswith("<task-notification>"):
                if batch:
                    yield "tools", batch
                    batch = []
                yield "person", []
    if batch:
        yield "tools", batch


def _versions(calls: list[dict]) -> dict[int, list[str]]:
    """What the live hook reads from disk is worked out here from the file text kept in the session."""
    out = {}
    for i, c in enumerate(calls):
        given, result = c.get("tool_input"), c.get("result")
        if c["tool_name"] not in EDITS or not isinstance(given, dict) or not isinstance(result, dict):
            continue
        after = given.get("content") if c["tool_name"] == "Write" else None
        original, old, new = result.get("originalFile"), result.get("oldString"), result.get("newString")
        if isinstance(original, str) and isinstance(old, str) and isinstance(new, str) and old:
            after = original.replace(old, new) if result.get("replaceAll") else original.replace(old, new, 1)
        if isinstance(after, str):
            out[i] = before_and_after(given, after)
    return out


def replay(file: Path) -> dict[str, Any]:
    """Every moment at which the hooks would have spoken, and how much came after it in the same turn."""
    state, spoken, step, turn = new_state(), [], 0, 0
    open_ones: list[dict] = []
    for what, calls in steps(file):
        if what == "person":
            state, open_ones, turn = new_state(), [], turn + 1
        elif what == "compact":
            state["reads"] = {}
        else:
            step += 1
            for f in open_ones:
                f["followed"] += 1
            found = observe(state, calls, _versions(calls))
            if found and found["level"] == 3 and any(f["level"] == 3 and f["kind"] == found["kind"] and f["name"] == found["name"] for f in open_ones):
                continue  # live, the turn would already be over
            if found:
                found |= {"at": step, "turn": turn, "followed": 0}
                spoken.append(found)
                open_ones.append(found)
    return {"steps": step, "turns": turn, "spoken": spoken}
