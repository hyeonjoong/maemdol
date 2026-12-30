# Changelog

## 0.1.1 (2026-12-30)

- Undoing an edit with `git checkout file`, or a `git pull` that brought nothing, set the count back to zero, so a loop of edit, failure and undo went unnoticed. Fixed.
- Several calls sent at once that failed in the same way counted as several attempts, and with `--may-stop` could end the turn before the agent had seen the first failure. They count as one now.
- The note said "fourth attempt" even when up to eleven more attempts had been left out of the count. It now gives the real number.
- The note about failing tests gave the last number of failures as the lowest. It now gives the lowest.
- Reading a plan again after each piece of work in other files led to notes. Any edit now starts the count of repeated reading again.
- When one test is known to fail and the agent works on something else, the notes still come, but they now tell it to go on if that test is not part of its task.

## 0.1.0 (2026-12-30)

- Hooks for Claude Code that notice repeated errors, failing tests that do not get fewer, edits that go back and forth, repeated reading, repeated results and long polling.
- Two notes to the agent. The end of the turn as a third step only with `connect --may-stop`.
- `connect`, `disconnect` and `replay`.
