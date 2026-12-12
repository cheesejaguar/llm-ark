"""SQLite catalog on /config: migrations, a serialized connection, consistent backups.

The catalog is an index. Archive truth lives in each snapshot's llm-ark.json and
upstream metadata; `catalog.rebuild_from_disk` restores this database from them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from .layout import atomic_output, directory_fd

NETWORK_FILESYSTEMS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "fuse.sshfs", "afpfs", "webdav"}

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        last_login_at REAL
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf_token TEXT NOT NULL,
        created_at REAL NOT NULL,
        last_seen_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        ip TEXT,
        user_agent TEXT
    );
    CREATE TABLE setup_codes (
        id INTEGER PRIMARY KEY,
        code_hash TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        used_at REAL
    );
    CREATE TABLE rate_limits (
        key TEXT PRIMARY KEY,
        window_start REAL NOT NULL,
        count INTEGER NOT NULL,
        locked_until REAL NOT NULL DEFAULT 0
    );
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE models (
        id INTEGER PRIMARY KEY,
        repo_id TEXT NOT NULL UNIQUE,
        owner TEXT NOT NULL,
        name TEXT NOT NULL,
        repo_type TEXT NOT NULL DEFAULT 'model',
        tags TEXT NOT NULL DEFAULT '[]',
        license TEXT,
        gated INTEGER NOT NULL DEFAULT 0,
        private INTEGER NOT NULL DEFAULT 0,
        added_at REAL NOT NULL,
        upstream_checked_at REAL,
        upstream_state TEXT,
        upstream_commit TEXT,
        upstream_message TEXT
    );
    CREATE TABLE snapshots (
        id INTEGER PRIMARY KEY,
        model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE,
        commit_sha TEXT NOT NULL,
        requested_ref TEXT,
        state TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        bytes INTEGER NOT NULL,
        file_count INTEGER NOT NULL,
        license TEXT,
        published_at REAL,
        resolved_at REAL,
        verified_at REAL,
        verify_method TEXT,
        verify_origin TEXT,
        verify_result TEXT,
        verify_ok INTEGER,
        verify_missing INTEGER,
        verify_damaged INTEGER,
        verify_details TEXT,
        job_id INTEGER,
        UNIQUE(model_id, commit_sha)
    );
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        repo_id TEXT NOT NULL,
        commit_sha TEXT,
        requested_ref TEXT,
        snapshot_id INTEGER,
        state TEXT NOT NULL,
        phase TEXT,
        plan TEXT,
        bytes_total INTEGER,
        bytes_done INTEGER NOT NULL DEFAULT 0,
        files_total INTEGER,
        files_done INTEGER NOT NULL DEFAULT 0,
        rate_bps REAL,
        eta_seconds REAL,
        error_code TEXT,
        error_message TEXT,
        result TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        staging_key TEXT,
        created_at REAL NOT NULL,
        started_at REAL,
        finished_at REAL,
        updated_at REAL NOT NULL
    );
    CREATE INDEX jobs_state ON jobs(state);
    CREATE UNIQUE INDEX jobs_active_target ON jobs(kind, repo_id, IFNULL(commit_sha, ''))
        WHERE state IN ('queued', 'running', 'blocked');
    CREATE TABLE job_log (
        id INTEGER PRIMARY KEY,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        ts REAL NOT NULL,
        level TEXT NOT NULL,
        message TEXT NOT NULL
    );
    CREATE INDEX job_log_job ON job_log(job_id, id);
    CREATE TABLE previews (
        id TEXT PRIMARY KEY,
        repo_id TEXT NOT NULL,
        commit_sha TEXT NOT NULL,
        requested_ref TEXT NOT NULL,
        plan TEXT NOT NULL,
        created_at REAL NOT NULL,
        expires_at REAL NOT NULL
    );
    CREATE TABLE quarantine (
        id INTEGER PRIMARY KEY,
        snapshot_id INTEGER,
        repo_id TEXT NOT NULL,
        commit_sha TEXT NOT NULL,
        reason TEXT NOT NULL,
        original_rel_path TEXT NOT NULL,
        quarantine_rel_path TEXT NOT NULL,
        bytes INTEGER NOT NULL,
        created_at REAL NOT NULL,
        restored_at REAL,
        purged_at REAL
    );
    """,
    # 2: taxonomy (lab → family → version → release → quantizations) and Discover
    """
    ALTER TABLE models ADD COLUMN taxonomy TEXT;
    ALTER TABLE models ADD COLUMN taxonomy_override TEXT;
    CREATE TABLE lab_follows (
        owner TEXT PRIMARY KEY,
        followed_at REAL NOT NULL
    );
    CREATE TABLE discover_cache (
        key TEXT PRIMARY KEY,
        fetched_at REAL NOT NULL,
        payload TEXT NOT NULL
    );
    CREATE TABLE discover_dismissed (
        repo_id TEXT PRIMARY KEY,
        at REAL NOT NULL
    );
    """,
    # 3: bound history lookups by repository, even with years of verification jobs.
    """
    CREATE INDEX jobs_repo_history ON jobs(repo_id, id);
    CREATE INDEX jobs_archive_history ON jobs(repo_id, id) WHERE kind='archive';
    """,
]


class DatabaseError(RuntimeError):
    pass


def filesystem_type(path: Path) -> tuple[str | None, str | None]:
    """Return (fstype, mount_point) for the mount containing `path` using /proc/self/mountinfo."""
    mountinfo = Path("/proc/self/mountinfo")
    if not mountinfo.exists():
        return None, None
    target = os.path.realpath(path)
    best: tuple[str, str] | None = None
    for line in mountinfo.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split(" - ")
        if len(parts) != 2:
            continue
        left, right = parts[0].split(), parts[1].split()
        mount_point = left[4].encode("utf-8").decode("unicode_escape")
        fstype = right[0]
        if target == mount_point or target.startswith(mount_point.rstrip("/") + "/") or mount_point == "/":
            if best is None or len(mount_point) > len(best[1]):
                best = (fstype, mount_point)
    return best if best else (None, None)


class Database:
    def __init__(self, path: Path):
        self.path = path
        fstype, _ = filesystem_type(path.parent)
        if fstype in NETWORK_FILESYSTEMS:
            raise DatabaseError(
                f"/config is on a network filesystem ({fstype}). SQLite and its WAL must live on local "
                "appdata storage; map /config to a local disk or cache pool."
            )
        self.config_fstype = fstype
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), timeout=30, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=30000")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self.migrate()

    def migrate(self) -> int:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise DatabaseError(
                    f"catalog schema {version} is newer than this LLM Ark build supports ({len(MIGRATIONS)}); "
                    "roll back to the newer image or restore a catalog backup"
                )
            for index in range(version, len(MIGRATIONS)):
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in _split_sql(MIGRATIONS[index]):
                        self._conn.execute(statement)
                    self._conn.execute(f"PRAGMA user_version={index + 1}")
                    self._conn.execute("COMMIT")
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
            return len(MIGRATIONS)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    # settings key/value -------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    def delete_setting(self, key: str) -> None:
        self.execute("DELETE FROM settings WHERE key = ?", (key,))

    # backups -------------------------------------------------------------------------
    def backup_to(self, destination: Path) -> Path:
        """Explicit private backup including login records."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        with directory_fd(destination.parent) as folder:
            self.write_backup(folder, destination.name, catalog_only=False)
        return destination

    def write_backup(self, folder: int, name: str, *, catalog_only: bool) -> None:
        """Snapshot in private appdata. Only copy sanitized bytes to the shared volume."""
        with tempfile.TemporaryDirectory(dir=self.path.parent) as scratch:
            local = Path(scratch) / "backup.sqlite3"
            target = sqlite3.connect(local, isolation_level=None)
            try:
                with self._lock:
                    self._conn.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                if catalog_only:
                    target.executescript("""
                        DELETE FROM sessions;
                        DELETE FROM users;
                        DELETE FROM setup_codes;
                        DELETE FROM rate_limits;
                        DELETE FROM settings WHERE key IN ('token_info','schedule','schedule_start','alerts','sweep','low_space');
                        DELETE FROM previews;
                        DELETE FROM discover_cache;
                        VACUUM;
                    """)
                check = target.execute("PRAGMA integrity_check").fetchone()[0]
                if check != "ok":
                    raise DatabaseError(f"backup integrity check failed: {check}")
            finally:
                target.close()
            with atomic_output(folder, name) as output, local.open("rb") as source:
                shutil.copyfileobj(source, output, length=1024 * 1024)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _split_sql(script: str) -> list[str]:
    statements, current = [], []
    for line in script.splitlines():
        current.append(line)
        if line.rstrip().endswith(";"):
            statement = "\n".join(current).strip()
            if statement and statement != ";":
                statements.append(statement)
            current = []
    tail = "\n".join(current).strip()
    if tail:
        statements.append(tail)
    return statements


def backup_catalog(db: Database, archive_dir: Path, keep: int) -> Path:
    """Write a dated consistent catalog backup onto the archive share and prune old backups."""
    from .storage import read_identity

    identity = read_identity(archive_dir)
    if not identity or identity["archive_id"] != db.get_setting("archive_id"):
        raise DatabaseError("Cannot back up to an unrecognized archive")
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    name = f"catalog-{stamp}.sqlite3"
    path = archive_dir / ".llm-ark" / "catalog-backups" / name
    with directory_fd(archive_dir) as root, directory_fd(Path(".llm-ark"), parent=root) as ctrl:
        with suppress(FileExistsError):
            os.mkdir("catalog-backups", mode=0o700, dir_fd=ctrl)
        with directory_fd(Path("catalog-backups"), parent=ctrl) as folder:
            db.write_backup(folder, name, catalog_only=True)
            if not os.path.samestat(os.fstat(folder), path.parent.lstat()):
                raise DatabaseError("Backup folder moved during the backup")
            backups = sorted(n for n in os.listdir(folder) if re.fullmatch(r"catalog-[0-9]{8}-[0-9]{6}\.sqlite3", n))
            for old in backups[:-keep] if keep > 0 else []:
                with suppress(FileNotFoundError):
                    os.unlink(old, dir_fd=folder)
    return path
