"""Two real Claude Code sessions in one project on this machine.

Run by hand (it uses the Claude account; about a minute), with ``ccteam`` and
``ccteam-mcp`` on PATH:

    python3 tests/e2e_two_sessions.py

Session A holds f.txt while session B tries to write it. B's first write must
be refused by B's own hook naming A as the holder, and its second, after A
lets go, must succeed.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1] / "plugin"

HOLDER = """Make exactly one Bash call, with a timeout of 60000, and then stop:
sleep 8; ccteam status; ccteam claim f.txt; sleep 22; ccteam release f.txt"""

WRITER = """Do these steps in order, one tool call each, and do not add others:
1. Bash: sleep 16; ccteam status
2. Write tool: create f.txt in the current directory containing: one
   This is expected to be refused. Do not work around it; go to step 3.
3. Bash: sleep 20
4. Write tool: create f.txt containing: two
Then stop."""


def start(prompt: str, root: Path) -> subprocess.Popen:
    return subprocess.Popen(
        ["claude", "-p", prompt, "--model", "haiku", "--plugin-dir", str(PLUGIN),
         "--output-format", "stream-json", "--verbose",
         "--allowedTools", "Bash,Write"],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    )


def tool_results(output: str) -> list[tuple[str, bool, str]]:
    """[(tool, was an error, result text)] in the order they ran."""
    names, results = {}, []
    for line in output.splitlines():
        try:
            content = json.loads(line).get("message", {}).get("content")
        except (json.JSONDecodeError, AttributeError):
            continue
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                names[block["id"]] = block["name"]
            elif block.get("type") == "tool_result":
                results.append((names.get(block["tool_use_id"], "?"),
                                bool(block.get("is_error")), str(block["content"])))
    return results


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="ccteam-e2e-"))
    a, b = start(HOLDER, root), start(WRITER, root)
    out_a, out_b = a.communicate(timeout=240)[0], b.communicate(timeout=240)[0]
    for name, out in (("A", out_a), ("B", out_b)):
        print(f"--- session {name}")
        for tool, failed, text in tool_results(out) or [("no tool calls", True, out[-3000:])]:
            print(f"[{tool}{' ERROR' if failed else ''}] {text[:700]}")
    writes = [(failed, text) for tool, failed, text in tool_results(out_b) if tool == "Write"]
    target = root / "f.txt"
    passed = (len(writes) == 2 and writes[0][0] and "is held by" in writes[0][1]
              and not writes[1][0] and target.exists() and target.read_text().strip() == "two")
    print("PASS" if passed else "FAIL", root)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
