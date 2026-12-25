"""Sessions on the same files, on two networks with a router between them.

Run by hand on Linux; takes about half a minute and needs no root where
unprivileged user namespaces are allowed (otherwise run it with sudo):

    python3 tests/e2e_routed_networks.py

Everything happens in throwaway network namespaces. One session is on the
left network and two on one machine on the right. Without ``peers`` the two
sides must not see each other, which shows the router does stop multicast.
With only the left naming the right, all three must join and lock.

Then two machines on one network, where one never receives the other's
multicast. They must join and lock with nothing configured.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_sessions import REPO, Session  # noqa: E402

NETWORK = """
set -e
mount -t tmpfs none /run
mkdir /run/netns
for ns in left router right; do ip netns add $ns; ip -n $ns link set lo up; done
for side in left:1 right:2; do
    ns=${side%:*}; net=10.71.${side#*:}
    ip link add eth0 netns $ns type veth peer name $ns netns router
    ip -n $ns addr add $net.2/24 dev eth0; ip -n $ns link set eth0 up
    ip -n router addr add $net.1/24 dev $ns; ip -n router link set $ns up
    ip -n $ns route add default via $net.1
done
ip -n router route add 239.0.0.0/8 dev left
ip netns exec router sysctl -qw net.ipv4.ip_forward=1
"""


def main() -> int:
    if "inside" not in sys.argv:
        flags = "-nm" if os.geteuid() == 0 else "-Urnm"
        return subprocess.call(["unshare", flags, sys.executable, __file__, "inside"])
    subprocess.run(["bash", "-c", NETWORK], check=True)
    base = Path(tempfile.mkdtemp(prefix="ct-", dir="/tmp"))
    root = base / "proj"
    root.mkdir()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CCTEAM_") and k != "CLAUDE_CODE_SESSION_ID"}
    env["HOME"] = str(base)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO)] + [p for p in sys.path if p])

    def session(name: str, network: str, **extra: str) -> Session:
        return Session(base, name, {**env, **extra}, root, ("ip", "netns", "exec", network))

    right = [session("r1", "right"), session("r2", "right")]
    alone = session("alone", "left")
    right[0].wait_for_peers(1)
    alone.wait_for_peers(0)
    subprocess.run(["sleep", "5"], check=True)
    alone.wait_for_peers(0)
    alone.close()
    print("without peers: the networks do not see each other")

    left = session("left", "left", CCTEAM_PEERS="10.71.2.2")
    everyone = [left, *right]
    for s in everyone:
        s.wait_for_peers(2)
    print("with peers on one side:", json.loads(right[1].run("peers")[1])["peers"])
    check_locks(everyone, root)
    for s in everyone:
        s.close()

    # The router as an ordinary machine on the left network, deaf to left.
    subprocess.run(["ip", "netns", "exec", "router", "iptables", "-A", "INPUT",
                    "-s", "10.71.1.2", "-d", "239.66.83.2", "-j", "DROP"], check=True)
    deaf = session("deaf", "router")
    pair = [session("hears", "left"), deaf]
    for s in pair:
        s.wait_for_peers(1)
    print("multicast one way only:", json.loads(deaf.run("peers")[1])["peers"])
    check_locks(pair, root)
    for s in pair:
        s.close()
    print("PASS")
    return 0


def check_locks(everyone: list[Session], root: Path) -> None:
    for holder in everyone:
        target = root / f"{holder.log.stem}.py"
        assert holder.hook("pre", target)[0] == 0
        for other in everyone:
            if other is not holder:
                code, _, err = other.hook("pre", target)
                assert code == 2 and "is held by" in err, (code, err)
        assert holder.hook("post", target)[0] == 0


if __name__ == "__main__":
    sys.exit(main())
