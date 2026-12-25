"""Command-line shim used by Claude Code hooks and for manual operation.

Hook mode: invoked by PreToolUse/PostToolUse with a JSON payload on
stdin describing the tool call. The shim extracts the path, talks to
the running MCP server over its Unix socket, and exits with an
appropriate code (0 = proceed, 2 = block the tool call).

Manual mode: subcommands like ``ccteam claim foo.py``,
``ccteam status``, ``ccteam peers`` — useful for debugging
and direct operation without a hook.

If the hook's own session has no MCP server (no socket), the hook mode
exits 0 silently so that missing-coordinator never blocks
edits. Manual mode prints a clear error.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from . import local_ipc
from . import messages
from . import project_root as project_root_mod


def load_hook_payload() -> dict | None:
    """Parse a hook JSON payload from stdin. Returns None if stdin is a TTY."""
    if sys.stdin.isatty():
        return None
    data = sys.stdin.read()
    if not data.strip():
        return None
    try:
        return json.loads(data)
    except json.JSONDecodeError:
        return None


def extract_paths_from_tool_input(tool_name: str, tool_input: dict) -> list[str]:
    """Map Claude Code tool_input shapes to the files they would modify."""
    if tool_name in {"Edit", "Write", "MultiEdit"}:
        p = tool_input.get("file_path")
    elif tool_name == "NotebookEdit":
        p = tool_input.get("notebook_path")
    else:
        p = None
    return [p] if p else []


HOOK_CLAIM_TIMEOUT_MS = 5_000
# How long the waiting hook looks for its session's MCP server.
SERVER_START_S = 120


def format_block_message(path: str, data: dict) -> str:
    holders = data.get("holders") or []
    if holders:
        h = holders[0]
        holder_desc = f"{h.get('node')} on {h.get('hostname')} (pid {h.get('pid')}, mode {h.get('mode')})"
    else:
        holder_desc = "another peer"
    return (
        f"ccteam: {path} is held by {holder_desc}. "
        f"Their edit is still in progress after a {HOOK_CLAIM_TIMEOUT_MS // 1000}s grace.\n"
        "Surface this to the user. Options:\n"
        f"  - Wait longer: call the ccteam `claim` tool with paths=['{path}'] and timeout_ms=30000\n"
        "  - Check peers: call the ccteam `peers` tool to see who is connected\n"
        f"  - Preempt: call the ccteam `force_claim` tool with paths=['{path}'] and a reason\n"
        "  - Skip: don't edit this file for now\n"
    )


async def hook_pretooluse(payload: dict, socket_path: Path) -> int:
    paths = extract_paths_from_tool_input(
        payload.get("tool_name", ""), payload.get("tool_input") or {},
    )
    for path in paths:
        try:
            resp = await local_ipc.call(
                socket_path, "claim",
                path=absolute(path), mode="exclusive", timeout_ms=HOOK_CLAIM_TIMEOUT_MS,
            )
        except (FileNotFoundError, ConnectionRefusedError):
            return 0  # No coordinator; don't block edits.
        if not resp.ok and not resp.data.get("holders"):
            # Nobody is known to hold it: the session keeping the lock table
            # did not answer. That must not stop all work here.
            print(json.dumps({"systemMessage": (
                f"ccteam: editing {resp.data.get('path', path)} WITHOUT a lock; "
                f"{resp.error or 'no answer'}, and no session is known to hold it. "
                "Another session may be unreachable (firewall?). See `ccteam peers`."
            )}))
            continue
        if not resp.ok:
            sys.stderr.write(format_block_message(resp.data.get("path", path), resp.data))
            return 2
    return 0


async def hook_posttooluse(payload: dict, socket_path: Path) -> int:
    paths = extract_paths_from_tool_input(
        payload.get("tool_name", ""), payload.get("tool_input") or {},
    )
    for path in paths:
        try:
            await local_ipc.call(socket_path, "release", path=absolute(path))
        except (FileNotFoundError, ConnectionRefusedError):
            pass
    if paths:
        await deliver_to_deaf_session(socket_path)
    return 0


async def deliver_to_deaf_session(socket_path: Path) -> None:
    """Edits are the one occasion where a session opened before the waiting
    hook existed runs us, so messages are handed over then."""
    try:
        resp = await local_ipc.call(socket_path, "wait_messages", fallback=True)
        if not resp.ok or not resp.data.get("ids"):
            return
        print(json.dumps({
            "systemMessage": messages.NOT_LISTENING,
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse", "additionalContext": resp.data["text"],
            },
        }))
        sys.stdout.flush()
        await local_ipc.call(socket_path, "messages_read", ids=resp.data["ids"])
    except (OSError, ValueError):
        pass


def absolute(path: str) -> str:
    """Resolve against our cwd; the server makes it relative to its root."""
    return str(Path(path).resolve())


async def project_sessions(root: Path) -> list[Path]:
    """Sockets of the live sessions on this machine working in ``root``."""
    found = []
    for path in local_ipc.host_sockets():
        try:
            resp = await local_ipc.call(path, "status")
        except OSError:
            continue
        if resp.data.get("root") == str(root):
            found.append(path)
    return found


async def choose_socket(session: int | None) -> Path | None:
    """Pick the session a manual command talks to; explain when it can't.

    In order: the one named with --session, the one we run inside, the only
    one in this project. Several candidates are never guessed between, since
    a claim or release acts in the chosen session's name.
    """
    if session is not None:
        path = local_ipc.socket_path_for(session)
        if path.exists():
            return path
        print(f"No ccteam server for session {session}", file=sys.stderr)
        return None
    own = local_ipc.own_session_socket()
    if own is not None:
        return own
    root = project_root_mod.find().path
    found = await project_sessions(root)
    if len(found) == 1:
        return found[0]
    if not found:
        print(f"No ccteam server running for {root}", file=sys.stderr)
        return None
    pids = ", ".join(str(local_ipc.session_pid_of(p)) for p in found)
    print(
        f"{len(found)} sessions are running in {root}; "
        f"pick one with --session PID (one of: {pids})",
        file=sys.stderr,
    )
    return None


async def run_command(args: argparse.Namespace, command: str, **params: object) -> int:
    socket_path = await choose_socket(args.session)
    if socket_path is None:
        return 1
    try:
        resp = await local_ipc.call(socket_path, command, **params)
    except (FileNotFoundError, ConnectionRefusedError):
        print(f"ccteam server at {socket_path} is not running", file=sys.stderr)
        return 1
    if resp.error and not resp.data:
        print(resp.error, file=sys.stderr)
    else:
        print(json.dumps(resp.data, indent=2))
    return 0 if resp.ok else 1


async def cmd_claim(args: argparse.Namespace) -> int:
    return await run_command(
        args, "claim",
        path=absolute(args.path), mode=args.mode, timeout_ms=args.timeout_ms,
    )


async def cmd_release(args: argparse.Namespace) -> int:
    return await run_command(args, "release", path=absolute(args.path))


async def cmd_status(args: argparse.Namespace) -> int:
    return await run_command(args, "status")


async def cmd_peers(args: argparse.Namespace) -> int:
    return await run_command(args, "peers")


async def cmd_force_claim(args: argparse.Namespace) -> int:
    return await run_command(
        args, "force_claim", path=absolute(args.path), reason=args.reason,
    )


async def cmd_verify(args: argparse.Namespace) -> int:
    return await run_command(args, "verify")


async def cmd_resync(args: argparse.Namespace) -> int:
    return await run_command(args, "resync", path=absolute(args.path))


async def cmd_publish(args: argparse.Namespace) -> int:
    return await run_command(
        args, "publish", text=args.text, topic=args.topic, to=args.to,
        project=args.project, reply_to=args.reply_to, wants_reply=args.wants_reply,
    )


async def cmd_inbox(args: argparse.Namespace) -> int:
    return await run_command(args, "inbox", topic=args.topic)


async def hook_wait() -> int:
    """Pass messages from other sessions to Claude.

    Claude Code runs this in the background when a turn ends and when a
    session starts. Exit code 2 hands our stderr to Claude, waking the
    session if it is idle. In a headless run Claude Code waits for this
    before it exits, so there it only looks and never waits.
    """
    block = not os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")
    session: int | None = None
    give_up = time.monotonic() + SERVER_START_S
    while True:
        socket_path = local_ipc.own_session_socket()
        if socket_path is not None:
            session = local_ipc.session_pid_of(socket_path)
            give_up = time.monotonic() + SERVER_START_S
            try:
                resp = await local_ipc.call(socket_path, "wait_messages", block=block)
                if resp.ok and resp.data.get("ids"):
                    sys.stderr.write(resp.data["text"])
                    sys.stderr.flush()
                    await local_ipc.call(socket_path, "messages_read", ids=resp.data["ids"])
                    return 2
                closing = resp.data.get("closing") or resp.error == local_ipc.EMPTY_RESPONSE
                if not closing:
                    return 0
            except (OSError, ValueError):
                pass
        # The server is not up yet, or is being replaced by a reconnect.
        if not block or time.monotonic() > give_up:
            return 0
        if session is not None and not local_ipc.is_alive(session):
            return 0
        await asyncio.sleep(1)


async def cmd_hook(args: argparse.Namespace) -> int:
    if args.phase == "wait":
        return await hook_wait()
    payload = load_hook_payload()
    if payload is None:
        print("hook mode requires a JSON payload on stdin", file=sys.stderr)
        return 1
    # Only ever our own session's server. Falling back to another session's
    # would take the lock in its name.
    socket_path = local_ipc.own_session_socket()
    if socket_path is None:
        return 0  # No coordinator; don't block edits.
    if args.phase == "pre":
        return await hook_pretooluse(payload, socket_path)
    return await hook_posttooluse(payload, socket_path)


async def cmd_session_start(args: argparse.Namespace) -> int:
    """SessionStart hook: surface a one-line notice to the user when NATS
    is unreachable in a ccteam-aware project. Stays silent in projects that
    don't use ccteam, and silent when NATS is healthy.
    """
    # Only speak up in projects that have actually bootstrapped ccteam.
    pr = project_root_mod.find()
    if pr.marker != ".ccteam":
        return 0

    from . import config as config_mod
    import contextlib
    import io
    import logging as _logging
    import nats

    cfg = config_mod.load(pr.path)

    # Without a configured NATS server there is nothing to probe.
    if cfg.effective_dlm_backend() == "p2p":
        return 0

    # Suppress nats-py's chatty connect-failure noise. SessionStart hooks
    # must only emit our JSON on stdout; stderr goes to Claude Code's log.
    _logging.getLogger("nats").setLevel(_logging.CRITICAL)

    # Short-timeout liveness probe — session start must not stall.
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            nc = await asyncio.wait_for(
                nats.connect(
                    cfg.nats_url,
                    name="ccteam-session-check",
                    connect_timeout=1,
                    max_reconnect_attempts=0,
                    allow_reconnect=False,
                ),
                timeout=1.5,
            )
        await nc.close()
        return 0  # NATS healthy — no notice
    except Exception:
        pass

    notice = (
        f"ccteam: NATS unreachable at {cfg.nats_url}. Running in STANDALONE mode — "
        "nothing is locked or replicated. Start that server, or remove the "
        "nats_url setting if all sessions work on the same files: they need no server."
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": notice,
        }
    }))
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        """Exit with 64, not argparse's 2. From a hook, 2 tells Claude Code to
        refuse the edit or wake the session, so a hook that does not match the
        installed command would do that each time it ran."""
        self.print_usage(sys.stderr)
        self.exit(64, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(prog="ccteam")
    parser.add_argument(
        "--session", type=int, metavar="PID", default=None,
        help="Claude Code process to act for, when several share this project",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_claim = sub.add_parser("claim", help="claim a path")
    p_claim.add_argument("path")
    p_claim.add_argument("--mode", default="exclusive", choices=["exclusive", "shared"])
    p_claim.add_argument("--timeout-ms", type=int, default=120_000)

    p_release = sub.add_parser("release", help="release a path")
    p_release.add_argument("path")

    sub.add_parser("status", help="show cluster/checkpoint status")
    sub.add_parser("peers", help="list active peers")

    p_force = sub.add_parser("force-claim", help="preempt a held lock")
    p_force.add_argument("path")
    p_force.add_argument("--reason", default="manual override")

    sub.add_parser("verify", help="rehash local files and report drift")

    p_resync = sub.add_parser("resync", help="overwrite a local file with cluster's authoritative content")
    p_resync.add_argument("path")

    p_publish = sub.add_parser("publish", help="send a message to other sessions")
    p_publish.add_argument("text")
    p_publish.add_argument("--topic", help="default: project, which every session receives")
    p_publish.add_argument("--to", metavar="NODE", help="one session, by its node ID")
    p_publish.add_argument("--project", metavar="DIR", help="send in another open project")
    p_publish.add_argument("--reply-to", metavar="ID")
    p_publish.add_argument("--wants-reply", action="store_true")

    p_inbox = sub.add_parser("inbox", help="show recent messages")
    p_inbox.add_argument("--topic")

    p_hook = sub.add_parser("hook", help="invoked by Claude Code hooks (reads stdin JSON)")
    p_hook.add_argument("phase", choices=["pre", "post", "wait"])

    sub.add_parser(
        "session-start",
        help="SessionStart hook: warn user if NATS is unreachable in a ccteam project",
    )

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    handlers = {
        "claim": cmd_claim,
        "release": cmd_release,
        "status": cmd_status,
        "peers": cmd_peers,
        "force-claim": cmd_force_claim,
        "verify": cmd_verify,
        "resync": cmd_resync,
        "publish": cmd_publish,
        "inbox": cmd_inbox,
        "hook": cmd_hook,
        "session-start": cmd_session_start,
    }
    handler = handlers[args.command]
    sys.exit(asyncio.run(handler(args)))


if __name__ == "__main__":
    main()
