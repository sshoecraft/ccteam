"""Several sessions in one project on one machine.

Runs the real ``ccteam-mcp`` and ``ccteam hook`` as processes. Each session
is a small parent process standing where Claude Code stands: it starts the
MCP server, then runs hooks through a shell, on request.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from ccteam import cli, local_ipc, p2p_transport
from ccteam.dlm import LockMode
from ccteam.p2p_dlm import P2PDlm

REPO = Path(__file__).resolve().parents[1]
# Per test run, so that runs side by side do not hear each other.
PORT = 20000 + os.getpid() % 10000

PARENT = """
import json, os, subprocess, sys
server = subprocess.Popen([sys.executable, "-m", "ccteam.mcp_server"],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                          stderr=open(sys.argv[1], "w"))
for line in sys.stdin:
    req = json.loads(line)
    r = subprocess.run(["sh", "-c", f"{sys.executable} -m ccteam.cli {req['args']}; exit $?"],
                       input=req["stdin"], capture_output=True, text=True, cwd=req["cwd"],
                       env={**os.environ, **req["env"]})
    print(json.dumps([r.returncode, r.stdout, r.stderr]), flush=True)
server.stdin.close()
server.wait(10)
"""


class Session:
    def __init__(self, base: Path, name: str, env: dict, root: Path,
                 prefix: tuple = ()) -> None:
        self.root = root
        # As Claude Code sets it: its own for every session.
        self.env = env = {"CLAUDE_CODE_SESSION_ID": str(uuid.uuid4()), **env}
        self.log = base / f"{name}.log"
        self.proc = subprocess.Popen(
            [*prefix, sys.executable, "-c", PARENT, str(self.log)], cwd=self.root, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )
        # Until its own server is up, a command would find another session's.
        deadline = time.monotonic() + 15
        while not list((base / ".ccteam" / "runtime").glob(f"*-{self.proc.pid}.sock")):
            assert time.monotonic() < deadline, self.log.read_text()
            time.sleep(0.05)

    def run(self, args: str, stdin: str = "", cwd: Path | None = None,
            env: dict | None = None) -> tuple[int, str, str]:
        self.proc.stdin.write(json.dumps(
            {"args": args, "stdin": stdin, "cwd": str(cwd or self.root), "env": env or {}}) + "\n")
        self.proc.stdin.flush()
        return tuple(json.loads(self.proc.stdout.readline()))

    def hook(self, phase: str, path: Path, cwd: Path | None = None) -> tuple[int, str, str]:
        notebook = path.suffix == ".ipynb"
        payload = {
            "tool_name": "NotebookEdit" if notebook else "Edit",
            "tool_input": {"notebook_path" if notebook else "file_path": str(path)},
        }
        return self.run(f"hook {phase}", json.dumps(payload), cwd)

    def wait_for_peers(self, count: int) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            code, out, err = self.run("status")
            if code == 0 and json.loads(out)["peers"] == count:
                return json.loads(out)
            time.sleep(0.2)
        raise AssertionError(f"never saw {count} peers: {out}{err}\n{self.log.read_text()}")

    def close(self) -> None:
        self.proc.stdin.close()
        self.proc.wait(15)


@pytest.fixture
def make_session():
    # Short path: AF_UNIX paths are limited to about 104 characters.
    base = Path(tempfile.mkdtemp(prefix="ct-", dir="/tmp"))
    for root in (base / "proj", base / "copy" / "proj", base / "elsewhere"):
        (root / "sub").mkdir(parents=True)
        (root / "sub" / "Makefile").touch()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CCTEAM_") and k != "CLAUDE_CODE_SESSION_ID"}
    env["HOME"] = str(base)
    env["CLAUDE_CODE_ENTRYPOINT"] = "cli"
    # Off the real port, away from real sessions; and a fixed dlm_port, as
    # a machine behind a firewall sets it. Neither says who shares files.
    env["CCTEAM_DISCOVERY_PORT"], env["CCTEAM_DLM_PORT"] = str(PORT), "17613"
    paths = [str(REPO)] + [p for p in sys.path if p]
    env["PYTHONPATH"] = os.pathsep.join(paths)
    sessions: list[Session] = []

    def make(root: str = "proj", continues: Session | None = None) -> Session:
        same = {} if continues is None else {
            "CLAUDE_CODE_SESSION_ID": continues.env["CLAUDE_CODE_SESSION_ID"]}
        sessions.append(Session(base, f"s{len(sessions)}", {**env, **same}, base / root))
        return sessions[-1]

    yield make
    for s in sessions:
        if s.proc.poll() is None:
            s.close()
    shutil.rmtree(base)


def test_two_sessions_exclude_each_other(make_session) -> None:
    a, b = make_session(), make_session()
    state_a, state_b = a.wait_for_peers(1), b.wait_for_peers(1)
    assert state_a["node_id"] != state_b["node_id"]

    target = a.root / "f.py"
    assert a.hook("pre", target)[0] == 0
    code, out, err = b.hook("pre", target)
    assert code == 2
    assert state_a["node_id"] in err and "pid 0" not in err

    assert a.hook("post", target)[0] == 0
    assert b.hook("pre", target)[0] == 0
    code, out, err = a.hook("pre", target)
    assert code == 2
    # Whichever session is master, the refusal says which process holds it.
    assert state_b["node_id"] in err and "pid 0" not in err
    assert b.hook("post", target)[0] == 0

    notebook = a.root / "n.ipynb"
    assert a.hook("pre", notebook)[0] == 0
    assert b.hook("pre", notebook)[0] == 2


def test_separate_copy_of_the_project_is_shown_but_not_locked(make_session) -> None:
    a, b = make_session(), make_session("copy/proj")
    deadline = time.monotonic() + 20
    copies: list = []
    while not copies and time.monotonic() < deadline:
        time.sleep(0.2)
        code, out, _ = a.run("peers")
        copies = json.loads(out)["other_copies"] if code == 0 else []
    assert len(copies) == 1 and json.loads(out)["peers"] == []
    assert a.hook("pre", a.root / "f.py")[0] == 0
    assert b.hook("pre", b.root / "f.py")[0] == 0


def test_file_in_another_sessions_project(make_session) -> None:
    owner, visitor = make_session(), make_session("elsewhere")
    owner.wait_for_peers(0), visitor.wait_for_peers(0)
    time.sleep(3)  # until each has heard the other announce
    target = owner.root / "sub" / "f.py"
    assert owner.hook("pre", target)[0] == 0
    code, _, err = visitor.hook("pre", target)
    assert code == 2 and "is held by" in err
    assert owner.hook("post", target)[0] == 0

    assert visitor.hook("pre", target)[0] == 0
    assert owner.hook("pre", target)[0] == 2
    assert visitor.hook("post", target)[0] == 0
    assert owner.hook("pre", target)[0] == 0


def test_nested_projects_exclude_each_other(make_session) -> None:
    outer, inner = make_session(), make_session("proj/sub")
    outer.wait_for_peers(0), inner.wait_for_peers(0)
    time.sleep(3)
    target = inner.root / "f.py"
    for first, second in ((outer, inner), (inner, outer)):
        assert first.hook("pre", target)[0] == 0
        code, _, err = second.hook("pre", target)
        assert code == 2 and "is held by" in err
        assert first.hook("post", target)[0] == 0


def test_lock_holds_from_a_subdirectory_with_its_own_marker(make_session) -> None:
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    target = a.root / "f.py"
    assert a.hook("pre", target, cwd=a.root / "sub")[0] == 0
    assert b.hook("pre", target)[0] == 2


def test_first_session_survives_the_second_leaving(make_session) -> None:
    a, b = make_session(), make_session()
    before = a.wait_for_peers(1)
    b.wait_for_peers(1)
    b.close()
    assert a.wait_for_peers(0)["node_id"] == before["node_id"]


def test_killed_session_releases_its_lock_and_socket(make_session) -> None:
    a, b = make_session(), make_session()
    a.wait_for_peers(1), b.wait_for_peers(1)
    target = a.root / "f.py"
    assert b.hook("pre", target)[0] == 0
    # Closing stdin ends the server; the lock was never released by a hook.
    b.proc.kill()
    b.proc.wait()
    a.wait_for_peers(0)
    assert a.hook("pre", target)[0] == 0


def test_command_outside_a_session_does_not_guess(make_session) -> None:
    a = make_session()
    state = a.wait_for_peers(0)

    def outside(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", "ccteam.cli", *args], cwd=a.root,
                              env=a.env, capture_output=True, text=True)

    assert json.loads(outside("status").stdout)["node_id"] == state["node_id"]
    b = make_session()
    b.wait_for_peers(1)
    refused = outside("status")
    assert refused.returncode == 1 and str(b.proc.pid) in refused.stderr
    chosen = outside("--session", str(a.proc.pid), "status")
    assert json.loads(chosen.stdout)["node_id"] == state["node_id"]


async def test_fixed_port_moves_up_when_taken() -> None:
    first, second = p2p_transport.Transport(port=17713), p2p_transport.Transport(port=17713)
    await first.start()
    await second.start()
    try:
        assert first.port != second.port
    finally:
        await first.stop()
        await second.stop()


async def test_unreachable_lock_master_does_not_stop_edits(tmp_path, capsys) -> None:
    transport = p2p_transport.Transport(bind_host="127.0.0.1")
    await transport.start()
    # Port 1 refuses: a master that announces itself but cannot be reached.
    dlm = P2PDlm("b", 1, "h", transport, lambda: {"a": ("127.0.0.1", 1, "h", 1)})

    async def handler(req: local_ipc.Request) -> local_ipc.Response:
        result = await dlm.claim(req.args["path"], LockMode.EXCLUSIVE, 300)
        return local_ipc.Response(ok=result.granted, data={"holders": result.current_holders})

    path = Path(tempfile.mkdtemp(prefix="ct-ipc-", dir="/tmp")) / "t.sock"
    server = local_ipc.Server(path, handler)
    await server.start()
    try:
        payload = {"tool_name": "Edit", "tool_input": {"file_path": "/x/f.py"}}
        assert await cli.hook_pretooluse(payload, path) == 0
        assert "WITHOUT a lock" in json.loads(capsys.readouterr().out)["systemMessage"]
    finally:
        await server.stop()
        await transport.stop()
        path.parent.rmdir()


@pytest.mark.parametrize("args", [["hook", "from-a-newer-plugin"], ["nonsense"], ["hook"]])
def test_command_it_does_not_know_never_exits_2(args, capsys) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.build_parser().parse_args(args)
    assert stopped.value.code == 64
