"""Server configuration loaded from the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(Exception):
    """The server environment is incomplete or insecure."""


def _default_data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / "komponist" / "server"


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be positive")
    return value


def _load_token() -> str:
    token = os.environ.get("KOMPONIST_SERVER_TOKEN")
    if token is None:
        token_file = os.environ.get("KOMPONIST_SERVER_TOKEN_FILE")
        if token_file:
            path = Path(token_file).expanduser()
            try:
                token = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise ConfigError(f"cannot read KOMPONIST_SERVER_TOKEN_FILE: {exc}") from exc
    if not token:
        raise ConfigError(
            "set KOMPONIST_SERVER_TOKEN or KOMPONIST_SERVER_TOKEN_FILE; "
            "every /v1 request requires this bearer token"
        )
    token = token.strip()
    if len(token) < 16:
        raise ConfigError("the server token must be at least 16 characters")
    return token


@dataclass(frozen=True)
class ServerSettings:
    token: str = field(repr=False)
    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = field(default_factory=_default_data_dir)
    workers: int = 2
    max_active_jobs: int = 4
    max_upload_bytes: int = 20 * 1024 * 1024
    max_uncompressed_bytes: int = 50 * 1024 * 1024
    max_files: int = 500
    render_timeout: int = 180
    keep_jobs: int = 200

    @classmethod
    def from_env(cls) -> ServerSettings:
        host = os.environ.get("KOMPONIST_SERVER_HOST") or "127.0.0.1"
        port = _positive_int("KOMPONIST_SERVER_PORT", 8765)
        if port > 65535:
            raise ConfigError("KOMPONIST_SERVER_PORT is out of range")
        data_raw = os.environ.get("KOMPONIST_SERVER_DATA")
        data_dir = Path(data_raw).expanduser() if data_raw else _default_data_dir()
        workers = _positive_int("KOMPONIST_SERVER_WORKERS", 2)
        max_active = _positive_int("KOMPONIST_SERVER_MAX_ACTIVE", max(workers * 2, 4))
        return cls(
            token=_load_token(),
            host=host,
            port=port,
            data_dir=data_dir,
            workers=workers,
            max_active_jobs=max_active,
            max_upload_bytes=_positive_int(
                "KOMPONIST_SERVER_MAX_UPLOAD_MB", 20
            ) * 1024 * 1024,
            max_uncompressed_bytes=_positive_int(
                "KOMPONIST_SERVER_MAX_UNCOMPRESSED_MB", 50
            ) * 1024 * 1024,
            max_files=_positive_int("KOMPONIST_SERVER_MAX_FILES", 500),
            render_timeout=_positive_int("KOMPONIST_SERVER_RENDER_TIMEOUT", 180),
            keep_jobs=_positive_int("KOMPONIST_SERVER_KEEP_JOBS", 200),
        )
