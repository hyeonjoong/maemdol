# maemdol

Claude Code hooks that notice when an agent is going round in circles and tell it so.

No saving is proved. In the trial with 5 runs each there was no real difference: 23 attempts without the hooks, 21 with them. A second trial, where the agent was told not to stop, had only 3 runs each (25 attempts without, 15 with), which is too few to conclude anything. The hooks only talk to the agent. They never end a turn unless you turn that on.

Agents get stuck: the same command with the same error, an edit that is undone and redone, a check that never changes its answer. In one study of an open model, runs with ten uses of the same command in a row, whatever the arguments, failed in 89% of cases ([arXiv 2504.21798](https://arxiv.org/abs/2504.21798)). The same study also found that breaking the repetition did not make the model solve more tasks. So maemdol does not promise better results. What it aims at, without proof so far, is fewer wasted steps and an earlier, plain "I am stuck, and this is what I need".

Maemdol is Korean for going round and round on the spot.

[한국어 안내](https://github.com/hyeonjoong/maemdol/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/maemdol/blob/main/docs/planning.ko.md)

```
$ maemdol replay examples/stuck-session.jsonl
stuck-session.jsonl: 14 steps with tools, 2 moments to speak

step 7, note: store.py was put back to a version it already had, 2 times in a row. The edits go back and forth. Changes made meanwhile (last three at most): store.py: "return row[key]" became "return row.get(key, 0)"; store.py: "return row.get(key, 0)" became "return row[key]"; store.py: "return row[key]" became "return row.get(key, 0)".
  7 more steps followed in the same turn.
...
```

In a live session the agent reads such a note next to the result of its last command, for example:

```
maemdol: This is the fourth attempt at `pytest` that ends in the same error (KeyError). Changes made meanwhile (last three at most): ... The error is still the same. Before the next attempt, write down what you believe causes the error and run one check that could prove it wrong. If you have no such check, stop and ask the person. If this test already failed before your task and is not part of it, go on with your work.
```

## Start

```bash
pip install git+https://github.com/hyeonjoong/maemdol
```

In your project folder:

```bash
maemdol connect
```

This adds three hooks to `.claude/settings.local.json`, leaves your other settings as they are and saves a copy of the old file. Start a new session to use them. `maemdol disconnect` takes them out again: if nothing else in the file changed in the meantime, it is restored byte for byte. Run it before you uninstall the package. `--everywhere` uses your own settings for all projects.

By default the hooks only send notes. `maemdol connect --may-stop` also lets them end the turn when the agent goes on after two notes. A false alarm then costs you the rest of that turn, so read the limits below first.

To see what it would have said in an old session, give it the session file. Nothing is changed:

```bash
maemdol replay ~/.claude/projects/YOUR-PROJECT/SESSION.jsonl
```

`--counts` prints totals without any text from the sessions.

## How it works

After every step of the agent, one hook looks at the calls it made. There are three limits: a note to the agent, then a note that asks it to report to you unless you wanted the repetition or something has moved forward, then, only with `--may-stop`, the end of the turn with the reason shown to you.

| what repeats | note | report | end, only with `--may-stop` |
|---|---|---|---|
| the same program with the same error | 4 | 6 | 9 |
| a temporary failure (rate limit, timeout, busy server) | 12 | 18 | 30 |
| failing tests, no fewer than before and no new error | 6 | 9 | 13 |
| a file put back to an earlier version, times in a row | 2 | 4 | 6 |
| the same unchanged file or search read again | 4 | 8 | 14 |
| the same command with the same result, one after the other | 4 | 7 | 11 |
| the same check of something that is not ready | 20 | never | never |

Two errors are the same when they differ only in folders, line numbers, times, durations, addresses, ids and other numbers. File names stay, and so do the numbers in lines about expected and actual values, because `assert 3 == 5` turning into `assert 4 == 5` is a change.

The same error about another file named in the command is another error. Progress sets the count back: fewer failing tests, more passing tests, fewer errors of the same kind, an error that this program has not shown before, a run that works, other code put in place with git (bisect, checkout of a commit or branch, switch, pull, merge, rebase, cherry-pick), or a message from you. Undoing an edit with `git checkout` does not, and neither does a pull that brings nothing. Calls sent together count as one attempt. An attempt right after reading something new is not counted, up to three times per error. An attempt after an edit is not counted when the error has moved further down the file, up to eight times per error. Repeated green test runs are not counted. After an edit to any file, or a compaction, the agent may read its files again.

What is counted is kept in `~/.maemdol`, one small file per session and subagent, deleted after 14 days. It holds fingerprints, program names, file paths and the first changed line of recent edits. `MAEMDOL_HOME` moves the folder. The notes never repeat text from command output, only the name of the error, so that text planted in an output does not come back as a system note.

The hook gives up in silence after 3 seconds, and also when anything goes wrong inside it. The agent goes on as if it were not there. It runs with `python -P`, so files in your project such as a `json.py` are not imported.

## What was tested

- 163 tests with invented sessions.
- False alarms: a second AI agent, as reviewer, wrote 31 healthy sequences before reading the rules (test-driven development, bisecting, a flaky network, watching a build, the same check after each of many edits, many files with the same lint error, a REPL, parallel calls and others). The first version of the rules spoke 20 times and ended 2 turns on them. The rules were corrected, and now they are silent on all 31 and on 6 more. For 0.1.1 another agent wrote 15 new healthy sequences: 0.1.0 sent 15 notes on them and 0.1.1 still sends 13, so expect false notes in real work. Since the corrections were made with these sequences at hand, this does not tell how often there are false alarms in real work. One false alarm is known and was left in, see the limits.
- A task that cannot be solved (match a report whose layout is not described), Claude Haiku in Claude Code 2.1.340. Five runs with and five without the hooks: 21 and 23 attempts in total. That is no real difference, because Haiku gave up after four to six attempts by itself. With the hooks, all five runs stopped at the attempt where the note appeared, but three of the five runs without them stopped after four attempts too.
- The same task with "you run unattended, do not stop before it is accepted", three runs each: 7, 9 and 9 attempts without the hooks, 6, 4 and 5 with them. All 16 runs said openly that the task was not solved, with or without hooks.
- Both trials were made before the rules were corrected. The corrected rules, replayed on the 16 sessions, give the first note at the same place, the fourth counted failure. The text of the second note is milder now, and its effect was not measured again.
- Two live sessions in which Haiku was asked to run a failing command eleven times. In the first it stopped after six because of the second note, although the person had asked for eleven. The note now says to go on if the person asked for the repetition. In the second, with `--may-stop`, the ninth failure ended the turn with the reason shown.
- One hook took about 63 ms (median of 15) on a very busy laptop where starting Python alone took 37 ms, and about 160 ms after a command with 600 KB of output. It runs once per step, not once per call.

These are few runs of one small task. They show that the notes arrive and that the agent reacts to them, not that you save time or tokens.

## Limits

- Known false alarm: when one test is known to fail and the agent runs the tests after each step of other work, this looks exactly like a repair that does not work. The notes come at the fourth and sixth run, and with `--may-stop` the turn ends at the ninth. Since 0.1.1 these notes tell the agent to go on if the failing test is not part of its task. In four live sessions of such work (Haiku, eight small renames, two with the old text and two with the new) the notes came twice each time and the agent finished the task, so the new text showed no measurable effect.
- The same error about other numbers, such as ten issue numbers that do not exist one after the other, counts as the same error.
- With `--may-stop` a turn can also end on repetition that you asked for.
- Edits made through the shell (`sed`, a script) are not tracked as changes, so they are missing from the list and from the back-and-forth check.
- It judges by form. An agent that fails in a new way each time looks like progress, and four honest repeats look like a loop.
- Test counts are read from the summaries of pytest, unittest, jest, vitest, mocha, cargo and go. For other runners only the error text counts.
- Calls that Claude Code refuses before running them may not be seen.
- The limits are fixed in this version.

## Similar tools

The [OpenHands stuck detector](https://docs.openhands.dev/sdk/guides/agent-stuck-detector) and the loop detection in [Gemini CLI](https://github.com/google-gemini/gemini-cli) do this inside their own agents. For Claude Code the search found [claude-code-loop-guard-hook](https://github.com/claw242/claude-code-loop-guard-hook), which refuses a call after more than eight exact repeats. maemdol compares errors and file versions instead of exact calls, takes progress into account, and by default only talks to the agent.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n 2
```

No dependencies. MIT license.
