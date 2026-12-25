"""Put ccteam's section in the user's global CLAUDE.md, or bring it up to date.

    python3 scripts/update_claude_md.py [FILE]

Only the text between ccteam's own markers is ever changed. The rest of the
file belongs to the user and to other tools.
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BEGIN = "# [CCTEAM MANAGED]"
END = "# [/CCTEAM MANAGED]"
NOTE = "# Written by ccteam's install.sh. Changes between these markers are overwritten."


def with_section(text: str, section: str) -> str:
    """``text`` with the section replaced in place, or added at the end."""
    block = f"{BEGIN}\n{NOTE}\n\n{section.strip()}\n{END}\n"
    lines = text.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if not begins and not ends:
        if not text.strip():
            return block
        return text.rstrip("\n") + "\n\n" + block
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        raise ValueError("ccteam's markers are damaged; remove what is left of its section")
    return "".join([*lines[:begins[0]], block, *lines[ends[0] + 1:]])


def update(path: Path, section: str) -> str:
    path = path.resolve()  # keep a symlink a symlink
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    new = with_section(old, section)
    if new == old:
        return "already up to date"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, fresh = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)
        os.chmod(fresh, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(fresh, path)
    except BaseException:
        os.unlink(fresh)
        raise
    return "updated" if BEGIN in old else "added"


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".claude" / "CLAUDE.md"
    section = Path(__file__).with_name("claude_section.md").read_text(encoding="utf-8")
    try:
        print(f"  ccteam section {update(path, section)} in {path}")
    except (OSError, ValueError) as exc:
        print(f"  {path} left alone: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
