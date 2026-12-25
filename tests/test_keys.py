"""Who is admitted, and what a forged, altered or recorded packet does."""
from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from ccteam import discovery, keys


def machine(home: Path, monkeypatch) -> keys.MachineKey:
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    return keys.MachineKey.load()


class Net:
    """Two admitted machines and one that is not, working on one project."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.root = tmp_path / "project"
        self.root.mkdir()
        self.machines = {n: machine(tmp_path / n, monkeypatch) for n in ("a", "b", "outsider")}
        self.rings = {n: keys.KeyRing(self.root, m) for n, m in self.machines.items()}
        self.rings["a"].publish()
        self.rings["b"].publish()
        self.announced = {n: m.public.fingerprint for n, m in self.machines.items()}
        self.ends = {
            n: keys.SealedTransport(n, ring, lambda h, p: None, self.announced.get)
            for n, ring in self.rings.items()
        }

    def seal(self, sender: str, to: str, number: int = 1, msg: dict | None = None) -> dict:
        return self.ends[sender].seal(
            to, self.machines[to].public, number, msg or {"type": "x", "node_id": sender})


@pytest.fixture
def net(tmp_path, monkeypatch) -> Net:
    return Net(tmp_path, monkeypatch)


def test_private_key_is_kept_private_and_reused(tmp_path, monkeypatch) -> None:
    first = machine(tmp_path / "h", monkeypatch)
    path = tmp_path / "h" / ".ccteam" / "machine.key"
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    assert keys.MachineKey.load().public == first.public
    assert path.stat().st_mode & 0o777 == 0o600


def test_nothing_private_is_put_in_the_project(net) -> None:
    published = "".join(p.read_text() for p in net.rings["a"].folder.iterdir())
    for m in net.machines.values():
        assert keys.b64(keys.raw_private(m.sign_key)) not in published
        assert keys.b64(keys.raw_private(m.box_key)) not in published
    assert len(list(net.rings["a"].folder.iterdir())) == 2


def test_keys_stay_out_of_git(tmp_path, monkeypatch) -> None:
    root = tmp_path / "repo"
    (root / ".ccteam").mkdir(parents=True)
    ring = keys.KeyRing(root, machine(tmp_path / "h", monkeypatch))
    ring.publish()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    status = ["git", "-C", str(root), "status", "--porcelain", "-uall"]
    assert subprocess.run(status, capture_output=True, text=True, check=True).stdout == ""
    (root / ".ccteam" / ".gitignore").write_text("mine\n")
    ring.publish()
    assert (root / ".ccteam" / ".gitignore").read_text() == "mine\nnodes/\n"


def test_sealed_frame_opens_once_for_its_recipient_only(net) -> None:
    frame = net.seal("a", "b", msg={"type": "x", "node_id": "a", "text": "secret"})
    assert "secret" not in str(frame)
    assert net.ends["b"].unseal(frame)["text"] == "secret"
    assert net.ends["b"].unseal(frame) is None  # recorded and sent again
    assert net.ends["a"].unseal(frame) is None


def test_out_of_order_frames_are_accepted_once(net) -> None:
    frames = {n: net.seal("a", "b", n) for n in (1, 2, 3, 2000)}
    opened = [net.ends["b"].unseal(frames[n]) is not None for n in (3, 1, 2, 2, 2000, 1)]
    assert opened == [True, True, True, False, True, False]


@pytest.mark.parametrize("field,value", [
    ("number", 7), ("from", "c"), ("body", "AAAA"), ("nonce", "AAAAAAAAAAAAAAAA"), ("body", 5),
])
def test_altered_frame_is_dropped(net, field, value) -> None:
    assert net.ends["b"].unseal({**net.seal("a", "b"), field: value}) is None


def test_unsealed_frame_is_dropped(net) -> None:
    assert net.ends["b"].unseal({"type": "force_req", "path": "f", "node_id": "a"}) is None


def test_machine_that_is_not_admitted_is_dropped(net) -> None:
    assert net.ends["b"].unseal(net.seal("outsider", "b")) is None


def test_admitted_machine_cannot_pass_for_another(net) -> None:
    # b seals correctly with its own key, but says the session is a's.
    net.ends["b"].node_id = "a"
    frame = net.ends["b"].seal("b", net.machines["b"].public, 1, {"type": "x", "node_id": "a"})
    receiver = keys.SealedTransport("b", net.rings["a"], lambda h, p: None, net.announced.get)
    assert receiver.unseal(frame) is None
    honest = net.seal("a", "b", msg={"type": "x", "node_id": "someone-else"})
    net.ends["b"].node_id = "b"
    assert net.ends["b"].unseal(honest) is None


def test_removed_key_shuts_the_machine_out(net, monkeypatch) -> None:
    assert net.rings["b"].get(net.announced["a"]) is not None
    (net.rings["b"].folder / f"{net.announced['a']}.json").unlink()
    monkeypatch.setattr(keys, "KEY_CACHE_S", 0.0)
    assert net.rings["b"].get(net.announced["a"]) is None


def test_fingerprint_from_the_network_cannot_name_another_file(net) -> None:
    (net.root / "x.json").write_text(net.machines["outsider"].public.to_json())
    assert net.rings["b"].get("../../x") is None
    # Nor can a key file admit a key other than the one it is named for.
    (net.rings["b"].folder / f"{'0' * 32}.json").write_text(
        net.machines["outsider"].public.to_json())
    assert net.rings["b"].get("0" * 32) is None


async def test_announces_must_be_signed_by_an_admitted_machine(net) -> None:
    def sign(ann, name="a"):
        ann = replace(ann, key=net.announced[name])
        return replace(ann, signature=net.machines[name].sign(ann.signed_bytes()))

    d = discovery.Discovery(
        "cl", "me", "h", 1, "",
        verify=lambda ann: net.rings["b"].verify(ann.key, ann.signed_bytes(), ann.signature),
    )
    ann = discovery.Announce("cl", "peer", "h", 2, "", 100.0, dlm_port=5)
    addr = ("10.0.0.1", 1)
    d.handle_announce(ann, addr)
    d.handle_announce(sign(ann, "outsider"), addr)
    d.handle_announce(replace(sign(ann), dlm_port=6), addr)
    assert not d.peers and set(d.untrusted) == {"peer"}
    d.handle_announce(sign(ann), addr)
    assert set(d.peers) == {"peer"} and not d.untrusted

    seen = d.peers["peer"].last_seen
    d.handle_announce(sign(ann), addr)  # a recording does not keep it alive
    assert d.peers["peer"].last_seen == seen
    d.departed["peer"] = d.peers.pop("peer").announce.sent_at
    d.handle_announce(sign(ann), addr)  # nor bring it back
    assert not d.peers
    d.handle_announce(sign(replace(ann, sent_at=101.0)), addr)
    assert set(d.peers) == {"peer"}
