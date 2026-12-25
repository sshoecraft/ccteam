"""Unix-socket IPC between the CLI shim (hook) and the running MCP server.

Each Claude Code session runs its own MCP server, and each server listens
on its own Unix socket. A hook must reach the server of the session that
fired it: locks belong to a session, so asking another session's server
would take the lock in that session's name and exclude nobody.

Socket path: ``~/.ccteam/runtime/<sha256(hostname)[:8]>-<pid>.sock``, where
pid is the Claude Code process. The server is its direct child; a hook is a
descendant, and finds the socket by walking up its own ancestors. The
hostname keeps machines that share a home directory apart.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import socket
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable


log = logging.getLogger(__name__)

EMPTY_RESPONSE = "empty response"

# Longest line either side accepts; an inbox can run to hundreds of kilobytes.
MAX_LINE = 16 * 1024 * 1024


def runtime_dir() -> Path:
    base = Path.home() / ".ccteam" / "runtime"
    base.mkdir(parents=True, exist_ok=True)
    return base


def host_tag() -> str:
    return hashlib.sha256(socket.gethostname().encode("utf-8")).hexdigest()[:8]


def socket_path_for(session_pid: int) -> Path:
    return runtime_dir() / f"{host_tag()}-{session_pid}.sock"


def session_pid_of(socket_path: Path) -> int:
    return int(socket_path.stem.rsplit("-", 1)[1])


def host_sockets() -> list[Path]:
    """Sockets of every session on this machine, dead ones included."""
    return sorted(runtime_dir().glob(f"{host_tag()}-*.sock"))


def parent_pids() -> dict[int, int]:
    """{pid: parent pid} for every process, on systems without /proc."""
    out = subprocess.run(
        ["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, check=True,
    ).stdout
    return {int(pid): int(ppid) for pid, ppid in (ln.split() for ln in out.splitlines())}


def ancestors() -> list[int]:
    """This process's ancestors, nearest first."""
    table = None if Path("/proc/self/stat").exists() else parent_pids()
    chain: list[int] = []
    pid = os.getppid()
    while pid > 1 and pid not in chain:
        chain.append(pid)
        if table is not None:
            pid = table.get(pid, 0)
            continue
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            break
        # The command name (field 2) may itself contain spaces and parens.
        pid = int(stat.rpartition(")")[2].split()[1])
    return chain


def own_session_socket() -> Path | None:
    """Socket of the session this process runs under, or None.

    Nearest ancestor first, so a session started from inside another one
    finds its own server and not the outer session's.
    """
    for pid in ancestors():
        path = socket_path_for(pid)
        if path.exists():
            return path
    return None


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # another user's
    return True


def remove_dead_sockets() -> None:
    """Delete sockets left behind by sessions that were killed."""
    for path in host_sockets():
        if not is_alive(session_pid_of(path)):
            path.unlink(missing_ok=True)


@dataclass
class Request:
    command: str
    args: dict[str, Any]


@dataclass
class Response:
    ok: bool
    data: dict[str, Any]
    error: str | None = None

    def to_json(self) -> str:
        return json.dumps({"ok": self.ok, "data": self.data, "error": self.error})


Handler = Callable[[Request], Awaitable[Response]]


class Server:
    """Accepts line-delimited JSON requests on a Unix socket."""

    def __init__(self, socket_path: Path, handler: Handler) -> None:
        self.socket_path = socket_path
        self.handler = handler
        self.server: asyncio.base_events.Server | None = None
        self.inode: int | None = None

    async def start(self) -> None:
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError as exc:
                raise RuntimeError(
                    f"Could not remove stale socket {self.socket_path}: {exc}"
                ) from exc
        self.server = await asyncio.start_unix_server(
            self.handle_client, path=str(self.socket_path), limit=MAX_LINE,
        )
        os.chmod(self.socket_path, 0o600)
        self.inode = self.socket_path.stat().st_ino
        log.info("IPC socket listening at %s", self.socket_path)

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
            self.server = None
        # Reconnecting the MCP server starts a replacement on this same path,
        # possibly before this one has finished stopping. Leave its socket be.
        try:
            if self.socket_path.stat().st_ino == self.inode:
                self.socket_path.unlink()
        except FileNotFoundError:
            pass
        log.info("IPC socket stopped")

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            line = await reader.readline()
            if not line:
                return
            try:
                obj = json.loads(line.decode("utf-8"))
                req = Request(command=obj["command"], args=obj.get("args", {}))
            except (json.JSONDecodeError, KeyError, UnicodeDecodeError) as exc:
                resp = Response(ok=False, data={}, error=f"bad request: {exc}")
            else:
                try:
                    resp = await self.handler(req)
                except Exception as exc:
                    log.exception("handler error for %s", req.command)
                    resp = Response(ok=False, data={}, error=str(exc))
            writer.write((resp.to_json() + "\n").encode("utf-8"))
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


async def call(socket_path: Path, command: str, **args: Any) -> Response:
    """Client helper: send one request, read one response, return it."""
    reader, writer = await asyncio.open_unix_connection(str(socket_path), limit=MAX_LINE)
    try:
        payload = json.dumps({"command": command, "args": args}) + "\n"
        writer.write(payload.encode("utf-8"))
        await writer.drain()
        line = await reader.readline()
        if not line:
            return Response(ok=False, data={}, error=EMPTY_RESPONSE)
        obj = json.loads(line.decode("utf-8"))
        return Response(
            ok=bool(obj.get("ok")),
            data=obj.get("data") or {},
            error=obj.get("error"),
        )
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
