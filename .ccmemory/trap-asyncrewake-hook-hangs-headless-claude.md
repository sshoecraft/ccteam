---
name: trap-asyncrewake-hook-hangs-headless-claude
description: A waiting asyncRewake hook wakes an idle Claude session on exit 2, but makes `claude -p` hang until the hook ends
metadata:
  type: reference
tags: [hooks, claude-code, ccloop, headless]
---

Measured on Claude Code 2.1.358 with real sessions.

- A `Stop` or `SessionStart` command hook with `"asyncRewake": true` runs in the background. When it exits with code 2, its stderr goes to Claude and starts a turn, also in a session idle at its prompt. No launch flag is needed (channels need `--dangerously-load-development-channels` at every start for a plugin not on Anthropic's list).
- In a headless run (`claude -p`, so also ccloop workers) Claude Code does not exit while such a hook is still running: a 4 s run hung until killed at 60 s.

**How to apply:** a hook that waits must return at once when `CLAUDE_CODE_ENTRYPOINT` starts with `sdk` (it is `sdk-cli` under `-p`, `cli` when interactive). `ccteam hook wait` does this; `tests/e2e_messages.py` checks that a headless run still ends.
