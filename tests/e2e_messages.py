"""One real Claude session asks another, which sits idle, a question.

Run by hand (it uses the Claude account; about a minute) with tmux, and with
``ccteam`` and ``ccteam-mcp`` on PATH:

    python3 tests/e2e_messages.py

The interactive session is given nothing to do. The message alone must wake
it, and its answer must reach the session that asked. Also checks that a
headless run with the plugin still ends by itself.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.e2e_two_sessions import PLUGIN, tool_results  # noqa: E402

TOOLS = "mcp__plugin_ccteam_ccteam__"
ASK = f"""Do these steps in order, one tool call each, nothing else:
1. Bash: sleep 14
2. {TOOLS}publish with text "What does word.txt in our project directory say?" and wants_reply true
3. Bash: sleep 20
4. {TOOLS}inbox
Then stop."""


def tmux(*args: str) -> str:
    return subprocess.run(["tmux", *args], check=True, capture_output=True, text=True).stdout


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="ccteam-e2e-"))
    (root / "word.txt").write_text("PELICAN\n")
    name = root.name.replace("_", "")
    tmux("new-session", "-d", "-s", name, "-x", "160", "-y", "50", "-c", str(root),
         f"env PATH={subprocess.os.environ['PATH']} claude --model haiku --plugin-dir {PLUGIN} "
         f"--allowedTools Read,{TOOLS}publish")
    try:
        time.sleep(5)
        tmux("send-keys", "-t", name, "Enter")  # trust the folder
        asking = subprocess.Popen(
            ["claude", "-p", ASK, "--model", "haiku", "--plugin-dir", str(PLUGIN),
             "--output-format", "stream-json", "--verbose",
             "--allowedTools", f"Bash,{TOOLS}publish,{TOOLS}inbox"],
            cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
        )
        started = time.monotonic()
        subprocess.run(["claude", "-p", "Say OK", "--model", "haiku", "--plugin-dir", str(PLUGIN)],
                       cwd=root, stdin=subprocess.DEVNULL, check=True, timeout=45)
        print(f"headless run ended by itself after {time.monotonic() - started:.0f}s")
        output = asking.communicate(timeout=90)[0]
        screen = tmux("capture-pane", "-p", "-t", name)
    finally:
        tmux("kill-session", "-t", name)
    print("--- the idle session's screen")
    print("\n".join(line for line in screen.splitlines() if line.strip()))
    print("--- the asking session")
    results = tool_results(output)
    for tool, failed, text in results:
        print(f"[{tool}{' ERROR' if failed else ''}] {text[:900]}")
    passed = any(tool.endswith("inbox") and "PELICAN" in text for tool, _, text in results)
    print("PASS" if passed else "FAIL", root)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
