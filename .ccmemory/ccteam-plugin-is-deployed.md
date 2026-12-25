---
name: ccteam-plugin-is-deployed
description: ccteam plugin is installed and running on the user's other systems; do not describe it or its hooks as untested
metadata:
  type: feedback
tags: [ccteam, plugin]
---

The ccteam Claude Code plugin (MCP server + PreToolUse/PostToolUse hooks) is installed and in use on the user's other systems. Old session notes claimed it had never been installed against real Claude Code; that was stale.

**Why:** User corrected this directly and asked not to have it raised again.

**How to apply:** Treat the plugin install and hook path as deployed. Do not flag it as unverified or suggest a smoke test unless a concrete failure is in front of you.
