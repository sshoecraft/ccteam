"""Peer discovery over UDP multicast.

Each node periodically publishes an ``ANNOUNCE`` packet to a well-known
multicast group and port. Receivers in the same cluster (matching
``cluster_id``) pick it up, track the peer, and age it out on missed
announces.

Multicast is used instead of broadcast because:

- It works on loopback (two Claude Code sessions on the same host find
  each other), whereas ``255.255.255.255`` does not reliably deliver to
  loopback on macOS.
- It crosses LAN boundaries with TTL 1 set, and LANs rarely block
  ``239.0.0.0/8`` organization-local traffic.

Some networks deliver multicast in one direction only: switches and access
points filter it. A session therefore also announces directly to every other
machine it has heard a session on, so hearing one way is enough for both sides
to know each other. Hosts multicast does not reach at all, such as those
behind a router, can be named in the ``peers`` setting.

Only one of the sessions on the receiving machine gets a direct packet, so
it repeats it on its own network with the sender's address filled in
(``addr``).

Wire format is JSON for readability and ease of debugging; packets are
tiny and this is not a hot path.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import struct
import time
from dataclasses import dataclass, replace
from typing import Awaitable, Callable


log = logging.getLogger(__name__)


MAGIC = "CLTM"
VERSION = 2  # 2: signed
MULTICAST_GROUP = "239.66.83.2"
ANNOUNCE_INTERVAL_S = 2.0
PEER_TIMEOUT_S = 6.0


@dataclass(frozen=True)
class Announce:
    cluster_id: str
    node_id: str
    hostname: str
    pid: int
    nats_url: str
    sent_at: float
    dlm_port: int = 0  # peer's p2p DLM TCP listener port (0 = none)
    project: str = ""  # name of the project directory
    tree: str = ""  # cluster.tree_id of the project directory
    direct: bool = False  # sent to this host, not to the multicast group
    addr: str = ""  # original sender, when repeated for another network
    key: str = ""  # fingerprint of the sender's machine key
    signature: str = ""

    def signed_bytes(self) -> bytes:
        """Everything but what changes when the packet is repeated."""
        return json.dumps([
            self.cluster_id, self.node_id, self.hostname, self.pid, self.nats_url,
            self.sent_at, self.dlm_port, self.project, self.tree, self.key,
        ]).encode("utf-8")

    def to_bytes(self) -> bytes:
        return json.dumps({
            "magic": MAGIC,
            "version": VERSION,
            "cluster_id": self.cluster_id,
            "node_id": self.node_id,
            "hostname": self.hostname,
            "pid": self.pid,
            "nats_url": self.nats_url,
            "sent_at": self.sent_at,
            "dlm_port": self.dlm_port,
            "project": self.project,
            "tree": self.tree,
            "direct": self.direct,
            "addr": self.addr,
            "key": self.key,
            "signature": self.signature,
        }).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> "Announce | None":
        try:
            obj = json.loads(data.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        if obj.get("magic") != MAGIC or obj.get("version") != VERSION:
            return None
        try:
            return cls(
                cluster_id=str(obj["cluster_id"]),
                node_id=str(obj["node_id"]),
                hostname=str(obj["hostname"]),
                pid=int(obj["pid"]),
                nats_url=str(obj["nats_url"]),
                sent_at=float(obj["sent_at"]),
                dlm_port=int(obj.get("dlm_port", 0)),
                project=str(obj.get("project", "")),
                tree=str(obj.get("tree", "")),
                direct=bool(obj.get("direct", False)),
                addr=str(obj.get("addr", "")),
                key=str(obj.get("key", "")),
                signature=str(obj.get("signature", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class Peer:
    announce: Announce
    addr: tuple[str, int]
    last_seen: float
    first_seen: float


# Event strings: "join", "update", "leave".
PeerEventHandler = Callable[[Peer, str], Awaitable[None]]


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, on_announce: Callable[[Announce, tuple[str, int]], None]) -> None:
        self.on_announce = on_announce

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        ann = Announce.from_bytes(data)
        if ann is not None:
            self.on_announce(ann, addr)

    def error_received(self, exc: Exception) -> None:
        log.debug("discovery recv error: %s", exc)


def is_own_address(addr: str) -> bool:
    """Whether ``addr`` is this machine's. Hostnames are not unique enough."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            # Sends nothing: it only makes the kernel pick a source address,
            # which for one of our own is that address.
            probe.connect((addr, 9))
        except OSError:
            return False
        return probe.getsockname()[0] == addr


class Discovery:
    """Runs the announce sender and peer tracker.

    Self-echoes (packets with our own ``node_id``) are ignored, which is
    necessary because ``IP_MULTICAST_LOOP`` is enabled so we can reach
    peers on loopback.
    """

    def __init__(
        self,
        cluster_id: str,
        node_id: str,
        hostname: str,
        pid: int,
        nats_url: str,
        port: int = 7500,
        multicast_group: str = MULTICAST_GROUP,
        announce_interval_s: float = ANNOUNCE_INTERVAL_S,
        peer_timeout_s: float = PEER_TIMEOUT_S,
        dlm_port: int = 0,
        project: str = "",
        tree: str = "",
        remote_hosts: list[str] | None = None,
        sign: Callable[[Announce], Announce] | None = None,
        verify: Callable[[Announce], bool] | None = None,
    ) -> None:
        self.cluster_id = cluster_id
        self.node_id = node_id
        self.hostname = hostname
        self.pid = pid
        self.nats_url = nats_url
        self.port = port
        self.dlm_port = dlm_port
        self.project = project
        self.tree = tree
        self.remote_hosts = list(remote_hosts or [])
        self.sign = sign
        self.verify = verify
        self.multicast_group = multicast_group
        self.announce_interval_s = announce_interval_s
        self.peer_timeout_s = peer_timeout_s

        self.peers: dict[str, Peer] = {}
        # Sessions in every other cluster: who to join when we edit a file
        # in their project.
        self.others: dict[str, Peer] = {}
        # Sessions that claim to be in our cluster from a machine whose key
        # is not in the project. Shown, otherwise ignored.
        self.untrusted: dict[str, Peer] = {}
        # When each departed peer last announced; a recording of it does not
        # bring it back.
        self.departed: dict[str, float] = {}
        self.running = False
        # Announce times only move forward, also when the clock is set back.
        self.clock_base = time.time() - time.monotonic()

        self.transport: asyncio.DatagramTransport | None = None
        self.send_sock: socket.socket | None = None
        self.announce_task: asyncio.Task | None = None
        self.direct_task: asyncio.Task | None = None
        self.reap_task: asyncio.Task | None = None
        self.peer_handlers: list[PeerEventHandler] = []

    def on_peer_event(self, handler: PeerEventHandler) -> None:
        self.peer_handlers.append(handler)

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        recv_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            recv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        recv_sock.bind(("", self.port))
        mreq = struct.pack(
            "=4s4s",
            socket.inet_aton(self.multicast_group),
            socket.inet_aton("0.0.0.0"),
        )
        recv_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        recv_sock.setblocking(False)

        self.transport, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self.handle_announce),
            sock=recv_sock,
        )

        self.send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.send_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
        self.send_sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, struct.pack("b", 1))
        self.send_sock.setblocking(False)

        self.running = True
        self.announce_task = asyncio.create_task(self.announce_loop())
        self.direct_task = asyncio.create_task(self.direct_loop())
        self.reap_task = asyncio.create_task(self.reap_loop())
        log.info(
            "discovery started on %s:%d (cluster=%s node=%s)",
            self.multicast_group, self.port, self.cluster_id, self.node_id,
        )

    async def stop(self) -> None:
        self.running = False
        for task in (self.announce_task, self.direct_task, self.reap_task):
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self.transport is not None:
            self.transport.close()
            self.transport = None
        if self.send_sock is not None:
            self.send_sock.close()
            self.send_sock = None
        log.info("discovery stopped")

    def handle_announce(self, ann: Announce, addr: tuple[str, int]) -> None:
        if ann.direct:
            # Our multicast loops back, so we get the repeated copy too.
            self.repeat(replace(ann, direct=False, addr=addr[0]))
            return
        if ann.node_id == self.node_id:
            return
        if ann.addr:
            addr = (ann.addr, addr[1])
        now = time.monotonic()
        if ann.cluster_id != self.cluster_id:
            known = self.others.get(ann.node_id)
            self.others[ann.node_id] = Peer(
                announce=ann, addr=addr, last_seen=now,
                first_seen=known.first_seen if known else now,
            )
            return
        if self.verify is not None and not self.verify(ann):
            if ann.node_id not in self.untrusted:
                log.warning(
                    "ignoring %s on %s: its machine's key is not in the project (yet)",
                    ann.node_id, ann.hostname,
                )
            self.untrusted[ann.node_id] = Peer(
                announce=ann, addr=addr, last_seen=now, first_seen=now,
            )
            return
        self.untrusted.pop(ann.node_id, None)
        existing = self.peers.get(ann.node_id)
        last = existing.announce.sent_at if existing else self.departed.get(ann.node_id, 0.0)
        if ann.sent_at <= last:
            return
        if existing is None:
            peer = Peer(announce=ann, addr=addr, last_seen=now, first_seen=now)
            self.peers[ann.node_id] = peer
            log.info(
                "peer joined: %s (%s) at %s via %s",
                ann.node_id, ann.hostname, addr[0], ann.nats_url,
            )
            asyncio.create_task(self.fire(peer, "join"))
        else:
            existing.announce = ann
            existing.addr = addr
            existing.last_seen = now

    async def fire(self, peer: Peer, event: str) -> None:
        for handler in self.peer_handlers:
            try:
                await handler(peer, event)
            except Exception:
                log.exception("peer handler failed for event=%s", event)

    def build_announce(self) -> Announce:
        ann = Announce(
            cluster_id=self.cluster_id,
            node_id=self.node_id,
            hostname=self.hostname,
            pid=self.pid,
            nats_url=self.nats_url,
            sent_at=self.clock_base + time.monotonic(),
            dlm_port=self.dlm_port,
            project=self.project,
            tree=self.tree,
        )
        return self.sign(ann) if self.sign is not None else ann

    async def announce_loop(self) -> None:
        loop = asyncio.get_running_loop()
        assert self.send_sock is not None
        while self.running:
            data = self.build_announce().to_bytes()
            try:
                await loop.sock_sendto(
                    self.send_sock, data, (self.multicast_group, self.port),
                )
            except OSError as exc:
                log.warning("discovery send failed: %s", exc)
            await asyncio.sleep(self.announce_interval_s)

    def repeat(self, ann: Announce) -> None:
        if self.send_sock is None:
            return
        try:
            self.send_sock.sendto(ann.to_bytes(), (self.multicast_group, self.port))
        except OSError as exc:
            log.warning("discovery repeat failed: %s", exc)

    async def direct_loop(self) -> None:
        """Announce to other machines without relying on multicast.

        Apart from the multicast loop, so that a slow name lookup cannot
        delay those announces until local peers think we have left.
        """
        loop = asyncio.get_running_loop()
        assert self.send_sock is not None
        resolved: dict[str, str] = {}
        while self.running:
            for host in self.remote_hosts:
                if host in resolved:
                    continue
                try:
                    found = await loop.getaddrinfo(
                        host, self.port, family=socket.AF_INET, type=socket.SOCK_DGRAM,
                    )
                    resolved[host] = found[0][4][0]
                except OSError as exc:
                    log.warning("peer host %s: %s", host, exc)
            targets = set(resolved.values())
            targets.update(
                addr for addr in
                {p.addr[0] for p in [*self.peers.values(), *self.others.values()]}
                if not is_own_address(addr)
            )
            data = replace(self.build_announce(), direct=True).to_bytes()
            for target in targets:
                try:
                    await loop.sock_sendto(self.send_sock, data, (target, self.port))
                except OSError as exc:
                    log.warning("discovery send to %s failed: %s", target, exc)
            await asyncio.sleep(self.announce_interval_s)

    async def reap_loop(self) -> None:
        while self.running:
            await asyncio.sleep(self.announce_interval_s)
            now = time.monotonic()
            stale = [
                node_id for node_id, peer in self.peers.items()
                if now - peer.last_seen > self.peer_timeout_s
            ]
            for node_id in stale:
                peer = self.peers.pop(node_id)
                self.departed[node_id] = peer.announce.sent_at
                log.info("peer left (timeout): %s", node_id)
                asyncio.create_task(self.fire(peer, "leave"))
            for table in (self.others, self.untrusted):
                for node_id in [
                    n for n, p in table.items() if now - p.last_seen > self.peer_timeout_s
                ]:
                    del table[node_id]
