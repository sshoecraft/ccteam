import json
import os
from pathlib import Path
from unittest import mock

from ccteam import config


def test_defaults() -> None:
    with mock.patch.dict(os.environ, {}, clear=True):
        cfg = config.load(project_root=None)
    assert cfg.effective_dlm_backend() == "p2p"
    assert cfg.discovery_port == config.DEFAULT_DISCOVERY_PORT


def test_env_overrides(tmp_path: Path) -> None:
    with mock.patch.dict(
        os.environ,
        {
            "CCTEAM_NATS_URL": "nats://other:4222",
            "CCTEAM_DISCOVERY_PORT": "9999",
        },
        clear=True,
    ):
        cfg = config.load(project_root=tmp_path)
    assert cfg.nats_url == "nats://other:4222"
    assert cfg.discovery_port == 9999
    assert cfg.effective_dlm_backend() == "nats"


def test_project_file_overrides_user_file(tmp_path: Path) -> None:
    project_cfg = tmp_path / ".ccteam"
    project_cfg.mkdir()
    (project_cfg / "config.json").write_text(json.dumps({"nats_url": "nats://project:4222"}))

    # Point user-home at an empty dir for isolation.
    with mock.patch.dict(os.environ, {"HOME": str(tmp_path / "fake-home")}, clear=True):
        (tmp_path / "fake-home").mkdir(exist_ok=True)
        cfg = config.load(project_root=tmp_path)
    assert cfg.nats_url == "nats://project:4222"


def test_explicit_overrides_win(tmp_path: Path) -> None:
    with mock.patch.dict(
        os.environ, {"CCTEAM_NATS_URL": "nats://env:4222"}, clear=True,
    ):
        cfg = config.load(project_root=tmp_path, nats_url="nats://explicit:4222")
    assert cfg.nats_url == "nats://explicit:4222"


def test_nats_backend_without_a_url_uses_the_local_server() -> None:
    with mock.patch.dict(os.environ, {"CCTEAM_DLM_BACKEND": "nats"}, clear=True):
        assert config.load().nats_url == config.DEFAULT_NATS_URL


def test_peers_from_file_and_environment(tmp_path: Path) -> None:
    (tmp_path / ".ccteam").mkdir()
    (tmp_path / ".ccteam" / "config.json").write_text(json.dumps({"peers": ["mac", "10.0.0.5"]}))
    with mock.patch.dict(os.environ, {"HOME": str(tmp_path / "none")}, clear=True):
        assert config.load(tmp_path).peers == ["mac", "10.0.0.5"]
        assert config.load(tmp_path).effective_dlm_backend() == "p2p"
    with mock.patch.dict(os.environ, {"CCTEAM_PEERS": "a, b"}, clear=True):
        assert config.load().peers == ["a", "b"]
