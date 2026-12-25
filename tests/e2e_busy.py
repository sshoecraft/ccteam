"""Two messages reach a real Claude session during one long turn.

Run by hand (it uses the Claude account; about a minute) with tmux, and with
``ccteam`` and ``ccteam-mcp`` on PATH:

    python3 tests/e2e_busy.py [PLUGIN_DIR]

The session runs seven shell commands of six seconds. It must learn of both
messages before the last one: the first uses up the hook that was waiting
when the turn began, so the second shows whether another took its place.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PLUGIN = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "plugin")
TASK = (
    "Run seven separate Bash calls one after another, never in parallel or in the background: "
    "'sleep 6; echo step 1', then the same with 2 to 7. No text in between, except: "
    "whenever a message from another session appears, write its text once, at once, and go on."
)


def tmux(*args: str) -> str:
    return subprocess.run(["tmux", *args], check=True, capture_output=True, text=True).stdout


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="ccteam-e2e-"))
    name = root.name.replace("_", "")
    # A new terminal does not get our environment, so it is passed on by hand.
    settings = [f"{k}={os.environ[k]}" for k in ("PATH", "PYTHONUSERBASE") if k in os.environ]
    tmux("new-session", "-d", "-s", name, "-x", "150", "-y", "70", "-c", str(root),
         " ".join(["env", *settings, "claude --model haiku --allowedTools Bash --plugin-dir", str(PLUGIN)]))
    sender = subprocess.Popen(["ccteam-mcp"], cwd=root, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(5)
        tmux("send-keys", "-t", name, "Enter")  # trust the folder
        time.sleep(4)
        tmux("send-keys", "-t", name, TASK)
        time.sleep(0.5)
        tmux("send-keys", "-t", name, "Enter")
        for word, wait in (("PELICAN", 9), ("FLAMINGO", 13)):
            time.sleep(wait)
            sent = subprocess.run(["ccteam", "publish", word], cwd=root, capture_output=True, text=True)
            result = json.loads(sent.stdout)
            print(word, {k: len(v) for k, v in result.items() if isinstance(v, list) and v})
        time.sleep(27)
        screen = tmux("capture-pane", "-p", "-S", "-200", "-t", name)
    finally:
        tmux("kill-session", "-t", name)
        sender.stdin.close()
        sender.wait(10)
    seen = re.findall(r"^\s*⎿\s+(step \d)|^● .*?(PELICAN|FLAMINGO)", screen, re.M)
    order = [a or b for a, b in seen]
    print(order)
    last = order.index("step 7") if "step 7" in order else len(order)
    passed = {"PELICAN", "FLAMINGO"} <= set(order[:last])
    print("PASS" if passed else "FAIL", root)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
