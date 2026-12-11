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
import stat
import time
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
        if not _REPO_PART.match(part) or ".." in part or "--" in part or part.endswith(".git"):
            raise LayoutError("That is not a valid Hugging Face model ID.")
    return owner, name


def validate_commit(commit: str) -> str:
    if not isinstance(commit, str) or not _COMMIT.match(commit):
        raise LayoutError("A commit is 40 lowercase hex characters.")
    return commit


def validate_revision(revision: str) -> str:
    if (
        not isinstance(revision, str)
        or not _REVISION.match(revision)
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
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise LayoutError(f"unsafe path: {rel!r}")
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


def write_json_atomic(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    fsync_dir(path.parent)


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
                "hub": self.hub_endpoint,
                "resolved_at": self.resolved_at,
                "last_modified": self.last_modified,
                "license_declared": self.license,
                "gated": self.gated,
                "private": self.private,
            },
            "evidence": {
                "upstream": "Hub file list, sizes, LFS SHA-256 and git blob IDs from repo_info at the resolved commit",
                "local_verified_at": self.verified_at,
                "local_method": self.verify_method,
                "note": "A checksum match proves file integrity, not model quality or runtime compatibility.",
            },
            "upstream_engine": {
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


def read_manifest(snapshot_dir: Path) -> SnapshotManifest:
    path = snapshot_dir / MANIFEST_NAME
    try:
        if path.stat().st_size > 64 * 1024 * 1024:
            raise LayoutError("manifest is unreasonably large")
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LayoutError(f"no {MANIFEST_NAME} in {snapshot_dir}") from exc
    except json.JSONDecodeError as exc:
        raise LayoutError(f"{MANIFEST_NAME} is not valid JSON") from exc
    if data.get("schema") != MANIFEST_SCHEMA or data.get("version") != MANIFEST_VERSION:
        raise LayoutError(f"unsupported manifest schema {data.get('schema')!r} v{data.get('version')!r}")
    owner, name = validate_repo_id(str(data["repo_id"]))
    commit = validate_commit(str(data["resolved_commit"]))
    if data.get("payload_dir") != payload_rel(owner, name):
        raise LayoutError("manifest payload_dir does not match its repo")
    files = []
    seen = set()
    for item in data.get("files", []):
        rel = str(item["path"])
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

    try:
        validate_payload_path(rel)
    except PayloadPathError as exc:
        raise LayoutError(f"unsafe path in manifest: {rel!r}") from exc


def iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_iso(value: str | None) -> float | None:
    if not value:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
