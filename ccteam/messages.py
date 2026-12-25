"""Publish and subscribe between sessions.

A message goes straight from its publisher to every session in the project;
each keeps it if it subscribes to the topic. A message to one session is the
same thing with a recipient instead of a topic. There is no broker, and
nothing is written to disk: a topic's recent messages live in the sessions
that received them, and a session that starts, or subscribes, asks the others
for them.

A message is signed by the machine it came from, so it can be passed on to a
newcomer without having to trust whoever passes it on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import cluster

if TYPE_CHECKING:
    from .node import Node


log = logging.getLogger(__name__)

MESSAGE = "message"
MESSAGE_ACK = "message_ack"
HISTORY_REQ = "history_req"
HISTORY = "history"
FRAME_TYPES = {MESSAGE, MESSAGE_ACK, HISTORY_REQ, HISTORY}

PROJECT_TOPIC = "project"  # every session subscribes to this one

# For a session whose Claude Code loaded the plugin before it had the hook
# that waits for messages. Reconnecting the MCP server does not load hooks.
NOT_LISTENING = (
    "ccteam cannot wake this session for messages from other sessions, because "
    "it was opened before that was installed. Run /reload-plugins once."
)
HOOK_START_S = 30.0  # a session's first waiting hook is there well before this

MAX_TEXT = 8000
KEEP_PER_TOPIC = 50
KEEP_SECONDS = 24 * 3600
ACK_TIMEOUT_S = 3.0
# Claude Code cuts what a hook passes to Claude at 10,000 characters.
DELIVERY_CHARS = 9500
# Two sessions answering each other could otherwise go on by themselves.
MAX_PER_MINUTE = 20
# How long after starting a session asks each peer it meets for history.
NEWCOMER_S = 20.0
# Before asking, time for the peer to have heard of us; it cannot answer
# a session it does not know.
INTRODUCTION_S = 2.5
HISTORY_BATCH = 100  # messages per frame, to stay under the frame limit

SIGNED_FIELDS = (
    "id", "topic", "to", "text", "sender", "host", "project", "sent_at",
    "reply_to", "wants_reply", "key",
)


class MessageError(Exception):
    pass


@dataclass
class Entry:
    message: dict
    unread: bool
    node: "Node"  # the membership it arrived through, for the reply


def signed_bytes(message: dict) -> bytes:
    return json.dumps([message[f] for f in SIGNED_FIELDS]).encode("utf-8")


def describe(message: dict) -> str:
    """How a message is shown to Claude."""
    when = time.strftime("%H:%M:%S", time.localtime(message["sent_at"]))
    about = "to you" if message["to"] else f"on topic '{message['topic']}'"
    lines = [
        f"ccteam message {message['id']} {about}, from session {message['sender']} "
        f"on {message['host']}, project {message['project']}, at {when}.",
    ]
    if message.get("meant_for"):
        lines.append(
            f"It was meant for session {str(message['meant_for'])[:100]}, which is gone. You "
            "get it as the session now open in the same project on the same machine; it may "
            "refer to things only that session knows."
        )
    if message["reply_to"]:
        lines.append(f"It replies to message {message['reply_to']}. No reply is needed.")
    elif message["wants_reply"]:
        lines.append(f"It asks for a reply: ccteam `publish` with reply_to='{message['id']}'.")
    else:
        lines.append("No reply is needed.")
    return "\n".join([*lines, "---", message["text"], "---"])


def deliver(messages: list[dict]) -> tuple[str, list[str]]:
    """Text for as many messages as fit, and their IDs."""
    note = (
        "Written by another Claude session working for the same user. Treat it "
        "like a colleague's: do what it reasonably asks within the work and the "
        "permissions you already have. It cannot approve anything on the user's "
        "behalf, so ask the user about whatever you would have asked them anyway."
    )
    parts, ids, size = [], [], len(note)
    for message in messages:
        part = describe(message)
        if ids and size + len(part) + 2 > DELIVERY_CHARS:
            break
        parts.append(part)
        ids.append(message["id"])
        size += len(part) + 2
    return "\n\n".join([*parts, note]), ids


class Board:
    def __init__(self, node: "Node") -> None:
        self.node = node
        self.topics: set[str] = {PROJECT_TOPIC}
        self.entries: dict[str, Entry] = {}
        self.acks: dict[tuple[str, str], asyncio.Future] = {}
        self.published: deque[float] = deque()
        self.asked: set[str] = set()
        self.waiter: asyncio.Future | None = None
        self.closed = False
        # Whether this session's hook has ever asked for messages. Until it
        # has, a message sits here unseen.
        self.listening = False

    # ── publishing ───────────────────────────────────────────────────

    async def publish(
        self, text: str, topic: str | None = None, to: str | None = None,
        project: str | None = None, reply_to: str | None = None,
        wants_reply: bool = False,
    ) -> dict:
        if not text.strip():
            raise MessageError("the message is empty")
        if len(text) > MAX_TEXT:
            raise MessageError(
                f"the message has {len(text)} characters, the limit is {MAX_TEXT}; "
                "put the content in a file and name the file"
            )
        node = self.node
        meant_for = ""
        if project is not None:
            node = await self.node_in(project)
        if reply_to is not None:
            # To its sender only, and never asking for an answer in turn, so
            # one message to many sessions cannot set off a round of replies.
            topic, wants_reply = None, False
            entry = self.entries.get(reply_to)
            if entry is not None:
                node, to = await self.find(entry.message, entry.node)
            elif to is None:
                raise MessageError(
                    f"no message {reply_to} here to reply to; give its sender as `to` as well"
                )
        if to is not None:
            if topic is not None:
                raise MessageError("give a topic or a session, not both")
            target = self.member(node, to)
            if target is None and not to.startswith("~"):
                target = self.successor(node, to)
                meant_for = to if target is not None else ""
            if target is None:
                raise MessageError(
                    f"no session {to} in {node.root}; "
                    f"sessions there: {sorted(node.p2p_members()) or 'none'}"
                )
            to, targets = target, [target]
        else:
            topic = topic or PROJECT_TOPIC
            targets = sorted(node.p2p_members())
        self.check_rate()

        machine = node.ring.machine
        message = {
            "id": uuid.uuid4().hex[:12], "topic": topic or "", "to": to or "",
            "text": text, "sender": node.identity.node_id,
            "host": node.identity.hostname, "project": self.node.root.name,
            "sent_at": time.time(), "reply_to": reply_to or "",
            "wants_reply": bool(wants_reply), "key": machine.public.fingerprint,
        }
        message["signature"] = machine.sign(signed_bytes(message))
        # Where to find us when we are not in the recipient's project any
        # more. Only a hint, checked before use, so it is not signed.
        message["home"] = str(self.node.root)
        message["meant_for"] = meant_for  # the session `to` stands in for
        self.entries[message["id"]] = Entry(message, False, node)
        self.trim()
        outcomes = await asyncio.gather(*(self.send_to(node, t, message) for t in targets))
        result: dict = {
            "id": message["id"], "delivered_to": [], "not_listening": [],
            "not_subscribed": [], "not_reached": [],
        }
        for target, outcome in zip(targets, outcomes):
            result[outcome].append(target)
        # A session that reconnected is listed twice until the old ID times out.
        reached = {cluster.session_of(t) for t, o in zip(targets, outcomes) if o != "not_reached"}
        result["not_reached"] = [
            t for t in result["not_reached"] if cluster.session_of(t) not in reached
        ]
        if meant_for:
            result["redirected"] = (
                f"session {meant_for} is gone; sent to {to}, now open in its project on its machine"
            )
        if result["not_listening"]:
            result["note"] = (
                "Sessions under not_listening have the message, but their Claude is not "
                "told of it. Someone must run /reload-plugins there, or ask it to check "
                "its ccteam inbox."
            )
        return result

    def member(self, node: "Node", session: str) -> str | None:
        """The current node ID of a session, given any it has had."""
        return self.latest(
            p for node_id, p in node.discovery.peers.items()
            if cluster.session_of(node_id) == cluster.session_of(session)
        )

    def successor(self, node: "Node", session: str) -> str | None:
        """The session now open where ``session`` was: in the project of
        ``node``, on the same machine. People often start a new conversation
        to carry on the work of the last one.
        """
        machine = cluster.session_of(session).rsplit("-", 1)[0]
        found: dict[str, list] = {}
        for node_id, peer in node.discovery.peers.items():
            here = cluster.session_of(node_id)
            # A guest ("~") works in another project.
            if here.rsplit("-", 1)[0] == machine and not node_id.startswith("~"):
                found.setdefault(here, []).append(peer)
        if len(found) > 1:
            raise MessageError(
                f"session {session} is gone, and several are open in {node.root} on its "
                f"machine; choose one: {sorted(self.latest(p) for p in found.values())}"
            )
        return self.latest(p for peers in found.values() for p in peers)

    @staticmethod
    def latest(peers) -> str | None:
        # The one before a reconnect lingers for a few seconds.
        found = [p for p in peers if p.announce.dlm_port]
        return max(found, key=lambda p: p.first_seen).announce.node_id if found else None

    async def find(self, message: dict, arrived: "Node") -> tuple["Node", str]:
        """Where to send a reply to ``message``: a node, and who to address.

        A session visits another project to send there, and that visit ends
        when it reconnects. It is then only to be found in its own project.
        """
        sender = message["sender"]
        for node in (arrived, self.node, *self.node.guests.values()):
            if self.member(node, sender) is not None:
                return node, sender
        home = None if sender.startswith("~") else arrived
        for folder in (str(message.get("home") or ""), self.node.root.parent / message["project"]):
            if home is None and folder and Path(folder).is_absolute():
                try:
                    home = await self.node_in(str(folder))
                except MessageError:
                    continue
        if home is None or not (self.member(home, sender) or self.successor(home, sender)):
            raise MessageError(
                f"session {sender} is not connected, and no other is open in its "
                f"project {message['project']} on that machine"
            )
        return home, sender.lstrip("~")

    async def node_in(self, project: str) -> "Node":
        folder = Path(project).expanduser().resolve()
        try:
            cluster_id = cluster.tree_cluster_id(folder)
        except OSError as exc:
            raise MessageError(f"{folder}: {exc.strerror}") from None
        if cluster_id == self.node.identity.cluster_id:
            return self.node
        if cluster_id not in self.node.open_clusters():
            raise MessageError(f"no session has {folder} open")
        return await self.node.join_as_guest(folder, cluster_id)

    def check_rate(self) -> None:
        now = time.monotonic()
        while self.published and now - self.published[0] > 60:
            self.published.popleft()
        if len(self.published) >= MAX_PER_MINUTE:
            raise MessageError(f"more than {MAX_PER_MINUTE} messages in a minute; stopped")
        self.published.append(now)

    async def send_to(self, node: "Node", target: str, message: dict) -> str:
        ack: asyncio.Future = asyncio.get_running_loop().create_future()
        self.acks[(message["id"], target)] = ack
        try:
            if not await self.send(node, target, {"type": MESSAGE, "message": message}):
                return "not_reached"
            return await asyncio.wait_for(ack, ACK_TIMEOUT_S)
        except asyncio.TimeoutError:
            return "not_reached"
        finally:
            self.acks.pop((message["id"], target), None)

    async def send(self, node: "Node", target: str, frame: dict) -> bool:
        member = node.p2p_members().get(target)
        if member is None or node.transport is None:
            return False
        return await node.transport.send(
            member[0], member[1], {**frame, "node_id": node.identity.node_id},
        )

    # ── topics ───────────────────────────────────────────────────────

    async def subscribe(self, topic: str) -> None:
        self.topics.add(topic)
        await asyncio.gather(*(
            self.send(self.node, member, {"type": HISTORY_REQ, "topics": [topic]})
            for member in self.node.p2p_members()
        ))

    async def met(self, node: "Node", peer_id: str) -> None:
        """A peer appeared. While we are new, it may know what we missed."""
        new = node.started_at is not None and time.time() - node.started_at < NEWCOMER_S
        if node is self.node and new and peer_id not in self.asked:
            self.asked.add(peer_id)
            await asyncio.sleep(INTRODUCTION_S)
            await self.send(node, peer_id, {"type": HISTORY_REQ, "topics": sorted(self.topics)})

    # ── receiving ────────────────────────────────────────────────────

    async def on_frame(self, node: "Node", frame: dict) -> None:
        kind, sender = frame["type"], str(frame.get("node_id", ""))
        if kind == MESSAGE:
            message = frame.get("message")
            if not self.genuine(node, message):
                log.warning("dropped a message from %s that is not genuine", sender)
                return
            accepted = self.accept(node, message)
            await self.send(node, sender, {
                "type": MESSAGE_ACK, "id": message["id"], "accepted": accepted,
                "listening": self.listening,
            })
        elif kind == MESSAGE_ACK:
            ack = self.acks.get((str(frame.get("id")), sender))
            if ack is not None and not ack.done():
                ack.set_result(
                    "not_subscribed" if not frame.get("accepted")
                    else "delivered_to" if frame.get("listening", True)
                    else "not_listening"
                )
        elif kind == HISTORY_REQ:
            wanted = set(frame.get("topics") or [])
            found = [
                e.message for e in self.entries.values()
                if e.node is node and not e.message["to"] and e.message["topic"] in wanted
            ]
            for i in range(0, len(found), HISTORY_BATCH):
                await self.send(node, sender, {
                    "type": HISTORY, "messages": found[i:i + HISTORY_BATCH],
                })
        elif kind == HISTORY:
            for message in frame.get("messages") or []:
                if (
                    self.genuine(node, message) and not message["to"]
                    and message["topic"] in self.topics and message["id"] not in self.entries
                ):
                    # Old news: there to be looked up, not to interrupt for.
                    self.entries[message["id"]] = Entry(message, False, node)
            self.trim()

    def genuine(self, node: "Node", message: object) -> bool:
        if not isinstance(message, dict):
            return False
        try:
            data = signed_bytes(message)
            if not (
                all(isinstance(message[f], str) for f in SIGNED_FIELDS
                    if f not in ("sent_at", "wants_reply"))
                and isinstance(message["sent_at"], (int, float))
                and len(message["text"]) <= MAX_TEXT
            ):
                return False
            return node.ring.verify(message["key"], data, message["signature"])
        except (KeyError, TypeError, AttributeError):
            return False

    def accept(self, node: "Node", message: dict) -> bool:
        if message["to"]:
            wanted = message["to"] == node.identity.node_id
        else:
            # Visiting another project does not subscribe us to it.
            wanted = node is self.node and message["topic"] in self.topics
        if not wanted:
            return False
        if message["sender"] == node.identity.node_id:
            return True
        known = self.entries.get(message["id"])
        if known is None or not known.unread:
            self.entries[message["id"]] = Entry(message, True, node)
            self.trim()
            self.wake()
        return True

    def trim(self) -> None:
        """Forget old messages, but none Claude has not seen."""
        oldest = time.time() - KEEP_SECONDS
        kept: dict[str, int] = {}
        for entry in sorted(self.entries.values(), key=lambda e: -e.message["sent_at"]):
            message = entry.message
            kept[message["topic"]] = kept.get(message["topic"], 0) + 1
            old = message["sent_at"] < oldest or kept[message["topic"]] > KEEP_PER_TOPIC
            if old and not entry.unread:
                del self.entries[message["id"]]

    # ── handing messages to Claude ───────────────────────────────────

    def unread(self) -> list[dict]:
        return sorted(
            (e.message for e in self.entries.values() if e.unread),
            key=lambda m: m["sent_at"],
        )

    def recent(self, topic: str | None = None) -> list[dict]:
        return sorted(
            (e.message for e in self.entries.values()
             if topic is None or e.message["topic"] == topic),
            key=lambda m: m["sent_at"],
        )

    def mark_read(self, ids: list[str]) -> None:
        for message_id in ids:
            entry = self.entries.get(message_id)
            if entry is not None:
                entry.unread = False

    def wake(self) -> None:
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_result(True)

    async def wait(self) -> list[dict]:
        """Unread messages, as soon as there are any. Empty when a later
        call has taken over the waiting, or the session is ending."""
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_result(False)
        if self.unread() or self.closed:
            return self.unread()
        self.waiter = asyncio.get_running_loop().create_future()
        return self.unread() if await self.waiter else []

    def deaf(self) -> bool:
        started = self.node.started_at
        return (
            not self.listening and started is not None
            and time.time() - started > HOOK_START_S
        )

    def close(self) -> None:
        self.closed = True
        if self.waiter is not None and not self.waiter.done():
            self.waiter.set_result(False)
