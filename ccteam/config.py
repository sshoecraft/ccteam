"""Configuration loading for ccteam.

Precedence, highest first:

1. Values passed explicitly to `load()`.
2. Environment variables (``CCTEAM_*``).
3. Project-level ``{project_root}/.ccteam/config.json``.
4. User-level ``~/.ccteam/config.json``.
5. Built-in defaults below.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


log = logging.getLogger(__name__)


DEFAULT_NATS_URL = "nats://localhost:4222"
DEFAULT_DISCOVERY_PORT = 7500
DEFAULT_CLAIM_TIMEOUT_MS = 30_000
DEFAULT_MAX_DIFF_SIZE = 1_048_576  # 1 MB
DEFAULT_DLM_BACKEND = "auto"  # auto | nats | p2p
DEFAULT_DLM_PORT = 0  # 0 = ephemeral; OS picks a free port


@dataclass
class Config:
    nats_url: str = ""  # empty = NATS not in use
    discovery_port: int = DEFAULT_DISCOVERY_PORT
    claim_timeout_ms: int = DEFAULT_CLAIM_TIMEOUT_MS
    max_diff_size: int = DEFAULT_MAX_DIFF_SIZE
    cluster_name_override: str | None = None
    dlm_backend: str = DEFAULT_DLM_BACKEND
    dlm_port: int = DEFAULT_DLM_PORT
    log_level: str = "INFO"
    # Hosts on other networks whose sessions work on the same files.
    peers: list[str] = field(default_factory=list)

    def effective_dlm_backend(self) -> str:
        """Resolve ``auto`` to a concrete backend.

        Sessions coordinate directly with each other unless someone has
        named a NATS server. NATS is only for replicating between separate
        copies of a project, and that needs a server the user runs, so
        naming one is the request for it.
        """
        backend = self.dlm_backend.lower()
        if backend == "auto":
            return "nats" if self.nats_url else "p2p"
        return backend


_INT_FIELDS = {"discovery_port", "claim_timeout_ms", "max_diff_size", "dlm_port"}
_ENV_MAP = {
    "CCTEAM_NATS_URL": "nats_url",
    "CCTEAM_DISCOVERY_PORT": "discovery_port",
    "CCTEAM_CLAIM_TIMEOUT_MS": "claim_timeout_ms",
    "CCTEAM_MAX_DIFF_SIZE": "max_diff_size",
    "CCTEAM_CLUSTER": "cluster_name_override",
    "CCTEAM_DLM_BACKEND": "dlm_backend",
    "CCTEAM_DLM_PORT": "dlm_port",
    "CCTEAM_LOG_LEVEL": "log_level",
    "CCTEAM_PEERS": "peers",
}


def _coerce(field_name: str, raw: Any) -> Any:
    if field_name in _INT_FIELDS:
        return int(raw)
    if field_name == "peers":
        hosts = raw.split(",") if isinstance(raw, str) else raw
        return [str(h).strip() for h in hosts if str(h).strip()]
    return raw


def _load_file(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        log.warning("Config file %s is not valid JSON: %s", path, exc)
        return {}
    except OSError as exc:
        log.warning("Could not read config file %s: %s", path, exc)
        return {}


def load(project_root: Path | None = None, **overrides: Any) -> Config:
    """Assemble a `Config` from files, environment, and explicit overrides."""
    known = {f.name for f in fields(Config)}
    data: dict[str, Any] = {}

    user_file = Path.home() / ".ccteam" / "config.json"
    for key, value in _load_file(user_file).items():
        if key in known:
            data[key] = _coerce(key, value)

    if project_root is not None:
        project_file = project_root / ".ccteam" / "config.json"
        for key, value in _load_file(project_file).items():
            if key in known:
                data[key] = _coerce(key, value)

    for env_key, field_name in _ENV_MAP.items():
        if env_key in os.environ:
            data[field_name] = _coerce(field_name, os.environ[env_key])

    for key, value in overrides.items():
        if key in known:
            data[key] = _coerce(key, value)

    cfg = Config(**data)
    if cfg.effective_dlm_backend() == "nats" and not cfg.nats_url:
        cfg.nats_url = DEFAULT_NATS_URL
    return cfg
