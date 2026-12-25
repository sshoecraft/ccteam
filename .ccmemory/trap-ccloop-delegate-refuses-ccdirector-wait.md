---
name: trap-ccloop-delegate-refuses-ccdirector-wait
description: ccloop's delegate hook refuses every 8th consecutive Bash call in a run; a steering director looping on `ccdirector wait` trips it
metadata:
  type: project
tags: [ccloop, director, hooks]
---

ccenv's ccloop installs a PreToolUse hook (`ccloop/delegate.py`) that, inside a ccloop run, refuses the 8th consecutive Bash call with no Read/Edit/Agent between them ("Refused: 8 consecutive Bash calls…"), then resets the count.

The steering director's loop is nothing but `ccdirector wait` (and workers loop on `ccdirector item next --wait`), so it trips this: observed in tests/e2e_director.py, where `ccdirector goal-done` was refused once and went through on retry. Harmless (one wasted turn per 8 calls) but noisy.

The hook exempts blocking waits by regex (`WAIT_PATTERNS`: `until …`, `while …; do … sleep`, `sleep N … done`, `/tasks/*.output`). The fix belongs there, in ccenv — add `ccdirector wait` and `ccdirector item next --wait` — not a `CCLOOP_DELEGATE=off` in ccdirector's session environments, which would also remove the brake from workers' real Bash grinding.
