"""Runtime settings, read once from the environment.

Every value has a safe default for the container. Development and test overrides
(loopback Hub endpoint, non-mount archive, fault injection) require LLM_ARK_DEV=1.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PORT = 8275
HF_ENDPOINT = "https://huggingface.co"


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(value: str | None, default: int) -> int:
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    config_dir: Path = Path("/config")
    archive_dir: Path = Path("/archive")
    export_dir: Path | None = None
    import_dir: Path | None = None
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    cookie_secure: bool = False
    public_origins: tuple[str, ...] = ()
    trusted_proxies: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = ()
    allowed_hosts: tuple[str, ...] = ()
    hf_endpoint: str = HF_ENDPOINT
    dev: bool = False
    demo: bool = False
    allow_non_mount_archive: bool = False
    enable_faults: bool = False
    token_file_override: Path | None = None
    setup_code_file: Path | None = None
    session_idle_seconds: int = 7 * 24 * 3600
    session_absolute_seconds: int = 30 * 24 * 3600
    job_log_lines: int = 2000
    log_retention_days: int = 60
    catalog_backups_kept: int = 7
    static_dir: Path | None = None
    worker_python: str = field(default_factory=lambda: sys.executable)
    stall_timeout_seconds: int = 600
    hdd_sequential_writes: bool = True

    @property
    def db_path(self) -> Path:
        return self.config_dir / "llm-ark.sqlite3"

    @property
    def secrets_dir(self) -> Path:
        return self.config_dir / "secrets"

    @property
    def saved_token_path(self) -> Path:
        return self.secrets_dir / "hf_token"

    @property
    def logs_dir(self) -> Path:
        return self.config_dir / "logs"

    @property
    def runtime_dir(self) -> Path:
        """Scratch space for HF_HOME/TMPDIR of the API process (tmpfs in the container)."""
        return Path(os.environ.get("LLM_ARK_RUNTIME_DIR", "/tmp/llm-ark"))


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    dev = _bool(env.get("LLM_ARK_DEV"))
    endpoint = HF_ENDPOINT
    dev_endpoint = env.get("LLM_ARK_DEV_HF_ENDPOINT", "")
    if dev and dev_endpoint:
        # Only a loopback http(s) endpoint is accepted, and only in dev mode (tests use a fake Hub).
        from urllib.parse import urlparse

        parsed = urlparse(dev_endpoint)
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("LLM_ARK_DEV_HF_ENDPOINT must point at a loopback address")
        endpoint = dev_endpoint.rstrip("/")
    proxies = []
    for item in filter(None, (p.strip() for p in env.get("LLM_ARK_TRUSTED_PROXIES", "").split(","))):
        proxies.append(ipaddress.ip_network(item, strict=False))
    export = env.get("LLM_ARK_EXPORT_DIR", "")
    static = env.get("LLM_ARK_STATIC_DIR", "")
    token_file = env.get("LLM_ARK_HF_TOKEN_FILE", "")
    setup_file = env.get("LLM_ARK_SETUP_CODE_FILE", "")
    return Settings(
        config_dir=Path(env.get("LLM_ARK_CONFIG_DIR", "/config")),
        archive_dir=Path(env.get("LLM_ARK_ARCHIVE_DIR", "/archive")),
        export_dir=Path(export) if export else None,
        import_dir=Path(env["LLM_ARK_IMPORT_DIR"]) if env.get("LLM_ARK_IMPORT_DIR") else None,
        host=env.get("LLM_ARK_HOST", "0.0.0.0"),
        port=_int(env.get("LLM_ARK_PORT"), DEFAULT_PORT),
        cookie_secure=_bool(env.get("LLM_ARK_COOKIE_SECURE")),
        public_origins=tuple(
            o.strip().rstrip("/") for o in env.get("LLM_ARK_PUBLIC_ORIGINS", "").split(",") if o.strip()
        ),
        trusted_proxies=tuple(proxies),
        allowed_hosts=tuple(h.strip().lower() for h in env.get("LLM_ARK_ALLOWED_HOSTS", "").split(",") if h.strip()),
        hf_endpoint=endpoint,
        dev=dev,
        demo=_bool(env.get("LLM_ARK_DEMO")),
        allow_non_mount_archive=dev and _bool(env.get("LLM_ARK_DEV_ALLOW_NON_MOUNT")),
        enable_faults=dev and _bool(env.get("LLM_ARK_ENABLE_FAULTS")),
        token_file_override=Path(token_file) if token_file else None,
        setup_code_file=Path(setup_file) if setup_file else None,
        static_dir=Path(static) if static else None,
        stall_timeout_seconds=_int(env.get("LLM_ARK_STALL_TIMEOUT"), 600),
        hdd_sequential_writes=_bool(env.get("LLM_ARK_HDD_SEQUENTIAL_WRITES"), True),
    )
