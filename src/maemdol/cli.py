from __future__ import annotations

import sys
from pathlib import Path


def _connect(args) -> int:
    from .hooks import connect, disconnect, home

    file = Path.home() / ".claude" / "settings.json" if args.everywhere else Path(".claude") / "settings.local.json"
    if args.what == "connect":
        changed, copy = connect(file, args.may_stop)
        print(f"Added the hooks to {file}. Start a new session to use them." if changed else f"The hooks are already in {file}.")
        print(f"What they count is kept in {home()}, one small file per session, for 14 days.")
        print("They may also end a turn, as you asked." if args.may_stop else "They only talk to the agent. They never end a turn unless you add --may-stop.")
    else:
        changed, copy = disconnect(file)
        print(f"Removed the hooks from {file}." if changed else f"There were no maemdol hooks in {file}.")
    if copy:
        print(f"The file as it was before: {copy}")
    return 0


LEVELS = {1: "note", 2: "asked to report", 3: "would end the turn with --may-stop"}


def _replay(args) -> int:
    from collections import Counter

    from .detect import fact
    from .replay import replay

    total, steps, with_any = Counter(), 0, 0
    for name in args.session:
        file = Path(name)
        if not file.is_file():
            print(f"There is no file {file}. Give the .jsonl file of a session, found under .claude/projects in your home folder.", file=sys.stderr)
            return 2
        r = replay(file)
        steps += r["steps"]
        with_any += bool(r["spoken"])
        total.update((f["kind"], f["level"]) for f in r["spoken"])
        if args.counts:
            continue
        if not r["steps"]:
            print(f"{file.name}: no tool calls found. Is this a Claude Code session file?")
            continue
        print(f"{file.name}: {r['steps']} steps with tools, {len(r['spoken'])} moments to speak")
        for f in r["spoken"]:
            after = f["followed"]
            print(f"\nstep {f['at']}, {LEVELS[f['level']]}: {fact(f)}")
            print(f"  {after} more {'step' if after == 1 else 'steps'} followed in the same turn.")
    if args.counts:
        print(f"{len(args.session)} sessions, {steps} steps with tools, {with_any} sessions with at least one moment to speak")
        for (kind, level), n in sorted(total.items()):
            print(f"{kind:10} {LEVELS[level]:34} {n}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hook"]:  # the hot path: nothing else is loaded
        from .hooks import hook

        return hook("--may-stop" in argv)
    import argparse

    from . import __version__

    p = argparse.ArgumentParser(prog="maemdol", description="Notices when an agent in Claude Code goes round in circles, and says so.")
    p.add_argument("--version", action="version", version=f"maemdol {__version__}")
    sub = p.add_subparsers(dest="what", required=True)
    for name, text in (("connect", "add the hooks to this project"), ("disconnect", "take the hooks out again")):
        c = sub.add_parser(name, help=text)
        c.add_argument("--everywhere", action="store_true", help="use your own settings for all projects")
        if name == "connect":
            c.add_argument("--may-stop", action="store_true", help="also end the turn when the agent goes on after two notes (off by default)")
    r = sub.add_parser("replay", help="show where the hooks would have spoken in an old session")
    r.add_argument("session", nargs="+", help="session file (.jsonl)")
    r.add_argument("--counts", action="store_true", help="print totals only, no text from the sessions")
    sub.add_parser("hook", help="called by Claude Code, not by you")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    from .hooks import SettingsError

    try:
        return _replay(args) if args.what == "replay" else _connect(args)
    except SettingsError as e:
        print(e, file=sys.stderr)
        return 1
