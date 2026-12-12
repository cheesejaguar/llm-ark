"""Archive layout, input validation and the portable snapshot manifest.

    /archive/
      .llm-ark/identity.json                    archive identity marker (explicit enrollment)
      .llm-ark/staging/<key>/                   in-flight upstream roots (never a saved model)
      .llm-ark/quarantine/<id>/<commit>/        removed snapshots, same filesystem, undoable
      .llm-ark/verifications/<owner>--<repo>.jsonl  append-only offline verification records
      .llm-ark/catalog-backups/                 consistent SQLite backups of /config's catalog
      snapshots/<owner>/<repo>/<commit>/
        llm-ark.json                            portable manifest (this module)
        models/<owner>/<repo>/                  upstream model-mirror workspace = the model files
"""

from __future__ import annotations

import json
import os
import re
import secrets
import stat
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANIFEST_NAME = "llm-ark.json"
MANIFEST_SCHEMA = "llm-ark-snapshot"
MANIFEST_VERSION = 1
CONTROL_DIR = ".llm-ark"
SNAPSHOTS_DIR = "snapshots"

_REPO_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_REVISION = re.compile(r"^[A-Za-z0-9._/@+-]{1,200}$")


class LayoutError(ValueError):
    pass


def validate_repo_id(repo_id: str) -> tuple[str, str]:
    if not isinstance(repo_id, str) or repo_id.count("/") != 1:
        raise LayoutError("A model ID looks like owner/name.")
    owner, name = repo_id.split("/")
    for part in (owner, name):
        if not _REPO_PART.fullmatch(part) or ".." in part or "--" in part or part.endswith(".git"):
            raise LayoutError("That is not a valid Hugging Face model ID.")
    return owner, name


def validate_commit(commit: str) -> str:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise LayoutError("A commit is 40 lowercase hex characters.")
    return commit


def validate_revision(revision: str) -> str:
    if (
        not isinstance(revision, str)
        or not _REVISION.fullmatch(revision)
        or ".." in revision
        or revision.startswith("/")
        or revision.endswith("/")
        or "//" in revision
    ):
        raise LayoutError("Use a branch, tag or commit hash.")
    return revision


def control_dir(archive: Path) -> Path:
    return archive / CONTROL_DIR


def staging_root(archive: Path) -> Path:
    return control_dir(archive) / "staging"


def quarantine_root(archive: Path) -> Path:
    return control_dir(archive) / "quarantine"


def verification_log_dir(archive: Path) -> Path:
    return control_dir(archive) / "verifications"


def snapshot_rel(owner: str, name: str, commit: str) -> str:
    validate_repo_id(f"{owner}/{name}")
    validate_commit(commit)
    return f"{SNAPSHOTS_DIR}/{owner}/{name}/{commit}"


def payload_rel(owner: str, name: str) -> str:
    return f"models/{owner}/{name}"


def staging_key(kind: str, owner: str, name: str, commit: str, job_id: int) -> str:
    return f"{kind}-{owner}--{name}--{commit[:12]}-j{job_id}"


def safe_child(base: Path, rel: str) -> Path:
    """Join a relative POSIX path under `base` refusing traversal and symlinked components."""
    if not rel or "\x00" in rel or "\\" in rel:
        raise LayoutError(f"unsafe path: {rel!r}")
    pure = PurePosixPath(rel)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in rel.split("/")):
        raise LayoutError(f"unsafe path: {rel!r}")
    if base.is_symlink():
        raise LayoutError("base folder is a symlink")
    current = base
    for part in pure.parts:
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise LayoutError(f"path contains a symlink: {rel!r}")
    return current


def ensure_inside(base: Path, candidate: Path) -> Path:
    base_real = os.path.realpath(base)
    cand_real = os.path.realpath(candidate)
    if cand_real != base_real and not cand_real.startswith(base_real.rstrip(os.sep) + os.sep):
        raise LayoutError("path escapes its allowed folder")
    return candidate


def fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextmanager
def directory_fd(path: Path, *, parent: int | None = None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def atomic_output(folder: int, name: str, *, mode: int = 0o600):
    """Create, publish and clean up relative to one open folder, even if its path changes."""
    tmp = f".{secrets.token_hex(16)}.partial"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, name, src_dir_fd=folder, dst_dir_fd=folder)
        with suppress(OSError):
            os.fsync(folder)
    except BaseException:
        with suppress(FileNotFoundError):
            os.unlink(tmp, dir_fd=folder)
        raise


def write_atomic(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    with directory_fd(path.parent) as folder, atomic_output(folder, path.name, mode=mode) as handle:
        handle.write(data)


def write_json_atomic(path: Path, payload: dict) -> None:
    write_atomic(path, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def open_regular(path: Path, *, append: bool = False):
    """Open a leaf without following links or waiting on a FIFO on a shared volume."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT if append else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (append and info.st_nlink != 1):
            raise LayoutError(f"Expected a regular file at {path.name}")
        return os.fdopen(fd, "ab" if append else "rb")
    except BaseException:
        os.close(fd)
        raise


def read_json(path: Path, limit: int = 1024 * 1024) -> dict:
    with open_regular(path) as handle:
        if os.fstat(handle.fileno()).st_size > limit:
            raise LayoutError(f"{path.name} is too large")
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise LayoutError(f"{path.name} is too large")
    try:
        result = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise LayoutError(f"{path.name} is not valid JSON") from exc
    if not isinstance(result, dict):
        raise LayoutError(f"{path.name} must contain a JSON object")
    return result


@dataclass
class ManifestFile:
    path: str
    size: int
    sha256: str
    git_blob_sha1: str
    hub_lfs_sha256: str | None
    hub_blob_id: str | None


@dataclass
class SnapshotManifest:
    repo_id: str
    resolved_commit: str
    requested_revision: str
    files: list[ManifestFile]
    payload_dir: str
    archive_id: str
    published_at: str
    resolved_at: str | None = None
    license: str | None = None
    gated: bool = False
    private: bool = False
    last_modified: str | None = None
    verified_at: str | None = None
    verify_method: str = "full-rehash"
    hub_endpoint: str = "https://huggingface.co"
    job_id: int | None = None
    app_version: str = ""
    upstream_version: str = ""
    partial: bool = False

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    def to_json(self) -> dict:
        return {
            "schema": MANIFEST_SCHEMA,
            "version": MANIFEST_VERSION,
            "repo_type": "model",
            "repo_id": self.repo_id,
            "resolved_commit": self.resolved_commit,
            "requested_revision": self.requested_revision,
            "partial": self.partial,
            "payload_dir": self.payload_dir,
            "archive_id": self.archive_id,
            "published_at": self.published_at,
            "source": {
                "kind": "local" if self.partial else "hub",
                "hub": self.hub_endpoint,
                "resolved_at": self.resolved_at,
                "last_modified": self.last_modified,
                "license_declared": self.license,
                "gated": self.gated,
                "private": self.private,
            },
            "evidence": {
                "upstream": ("Local file set only. No claim of repository completeness." if self.partial else
                             "Hub file list, sizes, LFS SHA-256 and git blob IDs from repo_info at the resolved commit"),
                "local_verified_at": self.verified_at,
                "local_method": self.verify_method,
                "note": "A checksum match proves file integrity, not model quality or runtime compatibility.",
            },
            "upstream_engine": {} if self.partial else {
                "name": "model-mirror-cli",
                "version": self.upstream_version,
                "state_files": [
                    f"{self.payload_dir}/.model-mirror/snapshot.json",
                    f"{self.payload_dir}/.manifest",
                    f"{self.payload_dir}/.verification",
                ],
            },
            "created_by": {"app": "llm-ark", "version": self.app_version, "job_id": self.job_id},
            "totals": {"files": len(self.files), "bytes": self.total_bytes},
            "files": [
                {
                    "path": f.path,
                    "size": f.size,
                    "sha256": f.sha256,
                    "git_blob_sha1": f.git_blob_sha1,
                    "hub_lfs_sha256": f.hub_lfs_sha256,
                    "hub_blob_id": f.hub_blob_id,
                }
                for f in self.files
            ],
        }


def read_manifest(snapshot_dir: Path, *, repo_id: str | None = None, commit: str | None = None,
                  archive_id: str | None = None) -> SnapshotManifest:
    try:
        data = read_json(safe_child(snapshot_dir, MANIFEST_NAME), 64 * 1024 * 1024)
        manifest = _parse_manifest(data)
    except LayoutError:
        raise
    except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise LayoutError(f"Missing or invalid {MANIFEST_NAME} in {snapshot_dir.name}") from exc
    if (repo_id is not None and manifest.repo_id != repo_id
            or commit is not None and manifest.resolved_commit != commit
            or archive_id is not None and manifest.archive_id != archive_id):
        raise LayoutError("The snapshot manifest does not match the expected repository, commit or archive.")
    return manifest


def _parse_manifest(data: dict) -> SnapshotManifest:
    if data.get("schema") != MANIFEST_SCHEMA or data.get("version") != MANIFEST_VERSION:
        raise LayoutError(f"unsupported manifest schema {data.get('schema')!r} v{data.get('version')!r}")
    owner, name = validate_repo_id(str(data["repo_id"]))
    commit = validate_commit(str(data["resolved_commit"]))
    if data.get("payload_dir") != payload_rel(owner, name):
        raise LayoutError("manifest payload_dir does not match its repo")
    local = data.get("requested_revision") == ":local:"
    if local != bool(data.get("partial")) or (local and (
        owner != "local-ark" or data["source"].get("kind") != "local" or data["source"].get("hub") != "local"
    )):
        raise LayoutError("Invalid local snapshot provenance")
    if not isinstance(data.get("files"), list) or not data["files"]:
        raise LayoutError("Expected a snapshot with at least one file.")
    files = []
    seen = set()
    for item in data.get("files", []):
        rel = item["path"]
        if (not isinstance(rel, str) or type(item["size"]) is not int or item["size"] < 0
                or not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
            raise LayoutError("Invalid file record in manifest")
        for field, length in (("hub_lfs_sha256", 64), ("hub_blob_id", 40), ("git_blob_sha1", 40)):
            if item.get(field) is not None and not re.fullmatch(f"[0-9a-f]{{{length}}}", item[field]):
                raise LayoutError(f"Invalid {field} in manifest")
        _validate_rel(rel)
        if rel in seen:
            raise LayoutError(f"duplicate file in manifest: {rel}")
        seen.add(rel)
        files.append(
            ManifestFile(
                path=rel,
                size=int(item["size"]),
                sha256=str(item["sha256"]),
                git_blob_sha1=str(item.get("git_blob_sha1") or ""),
                hub_lfs_sha256=item.get("hub_lfs_sha256"),
                hub_blob_id=item.get("hub_blob_id"),
            )
        )
    source = data.get("source") or {}
    evidence = data.get("evidence") or {}
    created = data.get("created_by") or {}
    total = sum(f.size for f in files)
    if total >= 2**63 or data.get("totals") != {"files": len(files), "bytes": total}:
        raise LayoutError("Snapshot file list does not match the recorded totals")
    for field in ("resolved_at", "last_modified", "license_declared"):
        if source.get(field) is not None and not isinstance(source[field], str):
            raise LayoutError(f"Invalid {field} in manifest")
    job_id = created.get("job_id")
    if job_id is not None and (type(job_id) is not int or not 0 < job_id < 2**63):
        raise LayoutError("Invalid job ID in manifest")
    return SnapshotManifest(
        repo_id=f"{owner}/{name}",
        resolved_commit=commit,
        requested_revision=str(data.get("requested_revision") or commit),
        files=files,
        payload_dir=str(data["payload_dir"]),
        archive_id=str(data.get("archive_id") or ""),
        published_at=str(data.get("published_at") or ""),
        resolved_at=source.get("resolved_at"),
        license=source.get("license_declared"),
        gated=bool(source.get("gated")),
        private=bool(source.get("private")),
        last_modified=source.get("last_modified"),
        verified_at=evidence.get("local_verified_at"),
        verify_method=str(evidence.get("local_method") or "full-rehash"),
        hub_endpoint=str(source.get("hub") or "https://huggingface.co"),
        job_id=created.get("job_id"),
        app_version=str(created.get("version") or ""),
        upstream_version=str((data.get("upstream_engine") or {}).get("version") or ""),
        partial=bool(data.get("partial")),
    )


def _validate_rel(rel: str) -> None:
    """Syntax-only check of a payload path (filesystem state is judged by verification, not parsing)."""
    from model_mirror.payload import PayloadPathError, validate_payload_path

    if rel == ".":
        raise LayoutError("Invalid payload path")
    try:
        validate_payload_path(rel)
    except PayloadPathError as exc:
        raise LayoutError(f"unsafe path in manifest: {rel!r}") from exc


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_iso(value: str | None) -> float | None:
    if not value or not isinstance(value, str):
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError, OverflowError):
        return None
