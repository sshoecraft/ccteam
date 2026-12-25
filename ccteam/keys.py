"""Machine keys: who may take part, and how sessions talk privately.

Every machine has a private key in ``~/.ccteam/machine.key`` that never
leaves it. Its public half goes in the project, in
``.ccteam/nodes/<fingerprint>.json``, where the other machines working on the
same files find it. A public key gives nothing away when the project is
copied or published. What admits a machine is being able to write to the
project, and whoever can do that could change the code anyway.

Announces and messages are signed. Everything sent between two sessions is
encrypted with a key only their two machines can derive, which also proves
the sender's machine to the receiver.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import socket
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey, Ed25519PublicKey,
)
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import p2p_transport


log = logging.getLogger(__name__)

# How long a public key is used before its file is read again, so that a
# machine whose file was removed is shut out without restarting anything.
KEY_CACHE_S = 30.0

# Sealed frames may arrive out of order, but not by more than this many.
REPLAY_WINDOW = 1024


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def raw_public(key) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def raw_private(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )


def write_once(path: Path, text: str, mode: int) -> None:
    """Create ``path`` complete or not at all; an existing file wins."""
    fresh = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        try:
            os.link(fresh, path)
        except FileExistsError:
            pass
        except OSError:
            # No hard links here (SMB). Both writers' content is equivalent
            # for a public key, and the private one is on a local disk.
            if not path.exists():
                os.replace(fresh, path)
    finally:
        fresh.unlink(missing_ok=True)


@dataclass(frozen=True)
class PublicKey:
    host: str
    sign: bytes
    box: bytes

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.sign + self.box).hexdigest()[:32]

    def to_json(self) -> str:
        return json.dumps(
            {"host": self.host, "sign": b64(self.sign), "box": b64(self.box)}, indent=2,
        ) + "\n"

    @classmethod
    def from_json(cls, text: str) -> "PublicKey":
        obj = json.loads(text)
        return cls(host=str(obj["host"]), sign=unb64(obj["sign"]), box=unb64(obj["box"]))


class MachineKey:
    def __init__(self, sign: bytes, box: bytes) -> None:
        self.sign_key = Ed25519PrivateKey.from_private_bytes(sign)
        self.box_key = X25519PrivateKey.from_private_bytes(box)
        self.public = PublicKey(
            host=socket.gethostname(),
            sign=raw_public(self.sign_key.public_key()),
            box=raw_public(self.box_key.public_key()),
        )
        self.pair_keys: dict[str, bytes] = {}

    @classmethod
    def load(cls) -> "MachineKey":
        """This machine's key, created on first use."""
        path = Path.home() / ".ccteam" / "machine.key"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            write_once(path, json.dumps({
                "sign": b64(raw_private(Ed25519PrivateKey.generate())),
                "box": b64(raw_private(X25519PrivateKey.generate())),
            }) + "\n", 0o600)
        if path.stat().st_mode & 0o077:
            log.warning("%s was readable by others; restricting it", path)
            path.chmod(0o600)
        obj = json.loads(path.read_text())
        return cls(unb64(obj["sign"]), unb64(obj["box"]))

    def sign(self, data: bytes) -> str:
        return b64(self.sign_key.sign(data))

    def cipher_with(self, other: PublicKey) -> ChaCha20Poly1305:
        key = self.pair_keys.get(other.fingerprint)
        if key is None:
            shared = self.box_key.exchange(X25519PublicKey.from_public_bytes(other.box))
            pair = sorted([self.public.fingerprint, other.fingerprint])
            key = HKDF(
                algorithm=hashes.SHA256(), length=32, salt=None,
                info=("ccteam pair " + " ".join(pair)).encode("ascii"),
            ).derive(shared)
            self.pair_keys[other.fingerprint] = key
        return ChaCha20Poly1305(key)


class KeyRing:
    """The machines admitted to one project."""

    def __init__(self, root: Path, machine: MachineKey) -> None:
        self.folder = root / ".ccteam" / "nodes"
        self.machine = machine
        self.cache: dict[str, tuple[PublicKey, float]] = {}
        # Why this machine's own key is not in the project, if it is not.
        self.problem: str | None = None

    def publish(self) -> None:
        public = self.machine.public
        path = self.folder / f"{public.fingerprint}.json"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.keep_out_of_git()
            if not path.exists():
                write_once(path, public.to_json(), 0o644)
        except OSError as exc:
            self.problem = f"cannot write {path}: {exc.strerror}; other machines will ignore this one"
            log.warning("%s", self.problem)

    def keep_out_of_git(self) -> None:
        # A key added through a commit would admit a machine nobody here
        # admitted. The file also ignores itself, so nothing shows up in git.
        path = self.folder.parent / ".gitignore"
        lines = path.read_text().splitlines() if path.exists() else []
        if "nodes/" in lines:
            return
        added = ["nodes/"] if lines else ["nodes/", ".gitignore"]
        path.write_text("\n".join([*lines, *added]) + "\n")

    def get(self, fingerprint: str) -> PublicKey | None:
        if fingerprint == self.machine.public.fingerprint:
            return self.machine.public
        cached = self.cache.get(fingerprint)
        if cached is not None and time.monotonic() - cached[1] < KEY_CACHE_S:
            return cached[0]
        self.cache.pop(fingerprint, None)
        # It becomes a file name, and it came from the network.
        if len(fingerprint) != 32 or not fingerprint.isalnum():
            return None
        try:
            # Reading the directory makes an NFS client look again for a file
            # it remembers as missing.
            os.listdir(self.folder)
            key = PublicKey.from_json((self.folder / f"{fingerprint}.json").read_text())
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if key.fingerprint != fingerprint:
            return None
        self.cache[fingerprint] = (key, time.monotonic())
        return key

    def verify(self, fingerprint: str, data: bytes, signature: str) -> bool:
        key = self.get(fingerprint)
        if key is None:
            return False
        try:
            Ed25519PublicKey.from_public_bytes(key.sign).verify(unb64(signature), data)
        except (InvalidSignature, ValueError):
            return False
        return True


class SealedTransport(p2p_transport.Transport):
    """Transport whose frames only the addressed session can read, and only
    an admitted machine can write.

    ``peer_at`` maps (host, port) to the (node ID, key fingerprint) announced
    there; ``key_of`` maps a node ID to its announced fingerprint.
    """

    def __init__(self, node_id: str, ring: KeyRing, peer_at, key_of, port: int = 0) -> None:
        super().__init__(port=port)
        self.node_id = node_id
        self.ring = ring
        self.peer_at = peer_at
        self.key_of = key_of
        self.sent = 0
        self.received: dict[str, tuple[int, set[int]]] = {}
        self.plain_handler: p2p_transport.MessageHandler | None = None

    def on_message(self, handler: p2p_transport.MessageHandler) -> None:
        self.plain_handler = handler
        self.handler = self.open_frame

    async def send(self, host: str, port: int, msg: dict, *, retries: int = 2) -> bool:
        peer = self.peer_at(host, port)
        if peer is None:
            return False
        node_id, fingerprint = peer
        key = self.ring.get(fingerprint)
        if key is None:
            return False
        self.sent += 1
        return await super().send(host, port, self.seal(node_id, key, self.sent, msg), retries=retries)

    def seal(self, to: str, key: PublicKey, number: int, msg: dict) -> dict:
        own = self.ring.machine.public.fingerprint
        nonce = secrets.token_bytes(12)
        body = self.ring.machine.cipher_with(key).encrypt(
            nonce, json.dumps(msg).encode("utf-8"), header(self.node_id, own, to, number),
        )
        return {
            "from": self.node_id, "key": own, "to": to, "number": number,
            "nonce": b64(nonce), "body": b64(body),
        }

    async def open_frame(self, frame: dict) -> None:
        msg = self.unseal(frame)
        if msg is not None and self.plain_handler is not None:
            await self.plain_handler(msg)

    def unseal(self, frame: dict) -> dict | None:
        try:
            sender, fingerprint = str(frame["from"]), str(frame["key"])
            to, number = str(frame["to"]), int(frame["number"])
            nonce, body = unb64(frame["nonce"]), unb64(frame["body"])
        except (KeyError, TypeError, ValueError, AttributeError):
            log.warning("dropped a frame that is not sealed")
            return None
        if to != self.node_id:
            return None  # recorded from an earlier session, or misdirected
        # One admitted machine must not pass for a session on another.
        announced = self.key_of(sender)
        if announced is not None and announced != fingerprint:
            log.warning("dropped a frame: %s does not run on that machine", sender)
            return None
        key = self.ring.get(fingerprint)
        if key is None:
            log.warning("dropped a frame from %s: its machine is not admitted", sender)
            return None
        try:
            msg = json.loads(self.ring.machine.cipher_with(key).decrypt(
                nonce, body, header(sender, fingerprint, to, number),
            ))
        except (InvalidTag, ValueError):
            log.warning("dropped a forged or damaged frame naming %s", sender)
            return None
        if not self.first_time(sender, number):
            log.warning("dropped a repeated frame from %s", sender)
            return None
        if not isinstance(msg, dict) or msg.get("node_id", sender) != sender:
            return None
        return msg

    def first_time(self, sender: str, number: int) -> bool:
        highest, seen = self.received.get(sender, (0, set()))
        if number <= highest - REPLAY_WINDOW or number in seen:
            return False
        highest = max(highest, number)
        seen = {n for n in seen if n > highest - REPLAY_WINDOW} | {number}
        self.received[sender] = (highest, seen)
        return True


def header(sender: str, fingerprint: str, to: str, number: int) -> bytes:
    return json.dumps([sender, fingerprint, to, number]).encode("utf-8")
