"""Invented sessions. Each step is one call to observe(), as one PostToolBatch hook would make it."""

from maemdol.detect import new_state, observe
from maemdol.same import digest


def bash(command, output):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "tool_response": output}


def edit(file, old, new):
    return {"tool_name": "Edit", "tool_input": {"file_path": file, "old_string": old, "new_string": new}, "tool_response": "The file has been updated."}


def read(file, content="1\tx = 1"):
    return {"tool_name": "Read", "tool_input": {"file_path": file}, "tool_response": content}


def run(steps):
    """steps: a call, or (edit call, [text before, text after]). Returns the findings with the number of their step."""
    state, out = new_state(), []
    for step in steps:
        call, texts = step if isinstance(step, tuple) else (step, None)
        found = observe(state, [call], {0: [digest(t) for t in texts]} if texts else None)
        if found:
            out.append((found["step"], found["kind"], found["level"], found["count"]))
    return out


def pytest_out(failing, passing, test="test_total", error="AssertionError: assert 3 == 5", seconds="0.12"):
    return f"Exit code 1\nE       {error}\nFAILED tests/test_app.py::{test} - {error}\n{failing} failed, {passing} passed in {seconds}s"
