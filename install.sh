#!/bin/bash
# Install or upgrade ccteam for the current user: the Python package, the
# Claude Code plugin (MCP server + hooks), and ccteam's own section in
# ~/.claude/CLAUDE.md. Install ccenv first; ccteam uses its ccenvmcp package.
#
# There is nothing to configure: sessions on the same files find each other.
#
#   ./install.sh                  install or upgrade
#   ./install.sh -h               show this help

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

info() { echo "  $*"; }
warn() { echo "  WARNING: $*" >&2; }
fail() { echo "ERROR: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help)  sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 0 ;;
        *)          fail "unknown option: $1 (see --help)" ;;
    esac
done

command -v python3 >/dev/null || fail "python3 is required"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || fail "Python 3.9 or newer is required"
python3 -m pip --version >/dev/null 2>&1 || fail "pip is required (python3 -m pip)"
command -v claude >/dev/null || fail "the claude command is required"

# What Claude Code will see, before this script changes its own environment.
USER_PATH="$PATH"
USER_BASE_SET="${PYTHONUSERBASE:-}"

# Same location on Linux and macOS, and the same one ccenv installs to.
export PYTHONUSERBASE="$HOME/.local"
USER_BIN="$PYTHONUSERBASE/bin"
PLUGIN_HOME="$HOME/.local/share/ccteam/marketplace"

# Distributions that mark their Python externally managed refuse --user
# installs too. These go to ~/.local, which the distribution does not manage.
MARKER="$(python3 -c 'import os, sysconfig; print(os.path.join(sysconfig.get_path("stdlib"), "EXTERNALLY-MANAGED"))')"
if [ -f "$MARKER" ] && python3 -m pip install --help | grep -q -- --break-system-packages; then
    export PIP_BREAK_SYSTEM_PACKAGES=1
fi

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

# Build from a copy without build/: setuptools packages what is in there when
# it looks newer than the source. The copy also leaves behind the "._*" files
# macOS writes on network volumes, which make pip reject the wheel.
install_package() {
    local copy="$STAGE/ccteam-source"
    mkdir "$copy"
    (cd "$SCRIPT_DIR" && tar -cf - --exclude='._*' --exclude=./build --exclude=./dist \
        --exclude='*.egg-info' --exclude=__pycache__ --exclude=./.git \
        --exclude=./.ccmemory .) | tar -xf - -C "$copy"
    python3 -m pip install --user --quiet --disable-pip-version-check "$copy" || fail "could not install ccteam"
}

(cd "$STAGE" && python3 -c 'import ccenvmcp') 2>/dev/null \
    || fail "ccenv is not installed (no ccenvmcp package); run ccenv's install.sh first"

echo "== Python package"
install_package
WANT="$(cat "$SCRIPT_DIR/VERSION")"
HAVE="$(cd "$STAGE" && python3 -c 'import ccteam, ccteam.mcp_server; print(ccteam.__version__)')" \
    || fail "ccteam was installed but does not import"
[ "$HAVE" = "$WANT" ] || fail "python3 imports ccteam $HAVE, not the $WANT just installed; another copy comes first"
info "ccteam $HAVE installed"

echo "== Claude Code plugin"
# Every installed copy fires its own hooks, so replace whatever is there.
claude plugin list --json | python3 -c '
import json, sys
for p in json.load(sys.stdin):
    if p["id"].split("@")[0] == "ccteam":
        print(p["id"], p.get("scope", "user"))' > "$STAGE/installed"
while read -r id scope; do
    if [ "$scope" = user ]; then
        claude plugin uninstall --keep-data "$id" </dev/null >/dev/null || fail "could not remove the old plugin $id"
        info "removed old copy $id"
    else
        warn "$id is also installed at $scope scope; remove it, or its hooks run twice"
    fi
done < "$STAGE/installed"
if claude plugin marketplace list --json | grep -q '"name": *"ccteam"'; then
    claude plugin marketplace remove ccteam >/dev/null || fail "could not remove the old plugin marketplace"
fi
# Claude Code reads a plugin from a local marketplace's own folder, live. That
# must never be the source: every edit there would at once run in all
# sessions, on every machine that shares it, against whatever is installed.
rm -rf "$PLUGIN_HOME"
mkdir -p "$PLUGIN_HOME"
(cd "$STAGE/ccteam-source" && tar -cf - .claude-plugin plugin) | tar -xf - -C "$PLUGIN_HOME"
python3 - "$PLUGIN_HOME/plugin/.claude-plugin/plugin.json" "$WANT" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
path.write_text(json.dumps({**json.loads(path.read_text()), "version": sys.argv[2]}, indent=2) + "\n")
PY
claude plugin marketplace add "$PLUGIN_HOME" >/dev/null || fail "could not add the plugin marketplace"
claude plugin install ccteam@ccteam >/dev/null || fail "could not install the plugin"
claude plugin list --json | python3 -c '
import json, os, sys
for p in json.load(sys.stdin):
    if p["id"] == "ccteam@ccteam":
        used = [os.path.realpath(p[k]) for k in ("installPath", "readFromFolder") if p.get(k)]
        source = os.path.realpath(sys.argv[1])
        sys.exit(any(u == source or u.startswith(source + os.sep) for u in used))
sys.exit(1)' "$SCRIPT_DIR" || fail "Claude Code does not run the plugin from its installed copy"
info "ccteam@ccteam installed in $PLUGIN_HOME"

echo "== CLAUDE.md"
python3 "$STAGE/ccteam-source/scripts/update_claude_md.py" || fail "could not update CLAUDE.md"

echo "== Check"
# With the environment the user's shell has, not the one set up above.
if ! (
    export PATH="$USER_PATH"
    if [ -n "$USER_BASE_SET" ]; then export PYTHONUSERBASE="$USER_BASE_SET"; else unset PYTHONUSERBASE; fi
    [ "$(command -v ccteam)" = "$USER_BIN/ccteam" ] && command -v ccteam-mcp >/dev/null && ccteam --help >/dev/null 2>&1
); then
    warn "installed, but your shell does not run it yet. Add to your shell startup file:"
    echo "    export PATH=\"\$HOME/.local/bin:\$PATH\""
    [ "$(uname)" = Darwin ] && echo "    export PYTHONUSERBASE=\"\$HOME/.local\""
    echo "  Until then the hooks fail and nothing is locked."
    exit 1
fi
info "ccteam and ccteam-mcp run from $USER_BIN"
echo "Done. Restart open Claude Code sessions to load it."
