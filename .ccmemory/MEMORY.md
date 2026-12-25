## feedback
- [ccteam-plugin-is-deployed](ccteam-plugin-is-deployed.md) — ccteam plugin is installed and running on the user's other systems; do not describe it or its hooks as untested
- [feedback-no-editable-pip-install](feedback-no-editable-pip-install.md) — Never pip install -e; install packages as a normal (non-editable) install. User rejected editable installs emphatically.

## project
- [trap-ccloop-delegate-refuses-ccdirector-wait](trap-ccloop-delegate-refuses-ccdirector-wait.md) — ccloop's delegate hook refuses every 8th consecutive Bash call in a run; a steering director looping on `ccdirector wait` trips it

## reference
- [claude-code-stale-read-edit-vs-write](claude-code-stale-read-edit-vs-write.md) — Claude Code, file changed by another session after Read: Edit applies on top with a note, Write is refused. Measured by tests/probe_stale_edit.py.
- [trap-asyncrewake-hook-hangs-headless-claude](trap-asyncrewake-hook-hangs-headless-claude.md) — A waiting asyncRewake hook wakes an idle Claude session on exit 2, but makes `claude -p` hang until the hook ends
