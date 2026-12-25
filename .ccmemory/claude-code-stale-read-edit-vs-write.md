---
name: claude-code-stale-read-edit-vs-write
description: Claude Code, file changed by another session after Read: Edit applies on top with a note, Write is refused. Measured by tests/probe_stale_edit.py.
metadata:
  type: reference
tags: [claude-code, concurrency, director, workers]
---

What Claude Code (2.1.319) does when a session has Read a file and another session or process changes it before the session writes:

- **Edit** applies cleanly on top of the other change (exact-string replace) and appends: "the file had been modified on disk since you last read it — the edit applied cleanly, but the file contains other changes not in your context. Read it before edits that depend on surrounding content."
- **Write** (whole file) is refused: "File has been modified since read, either by the user or by a linter. Read it again before attempting to write it."
- Same result whether the change landed while the session was blocked in a Bash command or between two of its tool calls.

So sequential cross-session edits to one file never lose an update. Not covered: two writes at the same instant (check-then-write is not atomic across processes; ccteam's per-edit lock covers that), and any edit made through Bash (sed -i, redirects), which bypasses both the check and the hook.

Re-measure with `python3 tests/probe_stale_edit.py --keep` (real claude -p calls, haiku by default) after a Claude Code upgrade before relying on it.
