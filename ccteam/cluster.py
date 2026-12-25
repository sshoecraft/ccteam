"""Cluster and node identity.

Cluster ID: sha1 of the project root basename (first 16 hex chars = 64
bits of entropy, plenty for collision avoidance across developer
machines). May be overridden via config. Sessions that coordinate without
NATS also hash in the root directory's inode number: see ``tree_id``.

Node ID: {hostname}-{session}-{rand4}. The last part is new each time the MCP
server starts. What precedes it names the Claude Code session, and stays the
same when the server is reconnected or the session is closed and continued.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import socket
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Identity:
    cluster_id: str
    node_id: str
    hostname: str
    pid: int
    project_root: Path


def cluster_id_from_root(root: Path, override: str | None = None) -> str:
    """Return the cluster ID for a project root.

    Source is either the override (if supplied) or the basename of the
    resolved path. Result is sha1(source)[:16] — 16 hex chars, case-
    insensitive, stable across hosts when the basename matches.
    """
    source = override if override is not None else root.resolve().name
    return hashlib.sha1(source.encode("utf-8")).hexdigest()[:16]


def tree_id(root: Path) -> str:
    """Identify the files themselves, whichever machine looks at them.

    A network filesystem reports the server's inode number to every client,
    so the same directory has the same number on all of them, wherever it is
    mounted. A separate copy of the project has its own.
    """
    return str(root.stat().st_ino)


def tree_name(root: Path) -> str:
    return f"{root.name}:{tree_id(root)}"


def tree_cluster_id(root: Path) -> str:
    """Cluster ID of the sessions that have ``root`` open, without NATS."""
    return cluster_id_from_root(root, tree_name(root))


def make_node_id() -> str:
    """Generate a unique node ID for this process.

    The random part keeps a restarted server apart from the one before it:
    peers must drop that one's locks, and not take it for a replay.
    """
    shorthost = socket.gethostname().split(".", 1)[0]
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "").split("-", 1)[0]
    return f"{shorthost}-{session or os.getpid()}-{secrets.token_hex(2)}"


def session_of(node_id: str) -> str:
    """The part of a node ID that names the session, also for a guest's."""
    return node_id.lstrip("~").rsplit("-", 1)[0]


def make_identity(root: Path, cluster_override: str | None = None) -> Identity:
    """Bundle identity for a Claude Code session in one object."""
    return Identity(
        cluster_id=cluster_id_from_root(root, cluster_override),
        node_id=make_node_id(),
        hostname=socket.gethostname(),
        pid=os.getpid(),
        project_root=root.resolve(),
    )
