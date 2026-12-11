"""Archive mount checks, explicit enrollment, identity verification and space preflight.

Fail closed: no job writes to /archive unless the mount is a distinct bind mount (or the
dev override is set), the identity marker exists, and it matches the identity persisted in
/config. Nothing here ever creates the marker implicitly or chowns existing files.
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import secrets
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .db import filesystem_type
from .layout import (
    SNAPSHOTS_DIR,
    control_dir,
    fsync_dir,
    quarantine_root,
    staging_root,
    verification_log_dir,
    write_json_atomic,
)

IDENTITY_FILE = "identity.json"
IDENTITY_SCHEMA = "llm-ark-archive"
WRITER_LOCK = "writer.lock"
IGNORABLE_ENTRIES = {".DS_Store", "lost+found", ".Trashes", ".fseventsd", "@eaDir", "Thumbs.db", "desktop.ini"}
README_NAME = "README-LLM-ARK.txt"

README_TEXT = """\
This folder is an LLM Ark model archive.

Each saved model revision is a complete, self-describing snapshot:

  snapshots/<owner>/<repo>/<commit>/llm-ark.json           what was saved and its hashes
  snapshots/<owner>/<repo>/<commit>/models/<owner>/<repo>/ the model files, usable directly

Point your runtime (transformers, llama.cpp, vLLM, ...) at the models/<owner>/<repo>/ folder.
Hidden files beside the model (.manifest, .verification, .model-mirror/) are integrity records
written by model-mirror; keep them when copying.

To restore on another machine: copy this entire folder, including hidden files and the
.llm-ark/ folder, then start LLM Ark with it mounted at /archive and choose "Adopt existing
archive". Verify offline afterwards; it needs no internet access.

Do not edit files inside snapshots/. Removing a snapshot through LLM Ark moves it to
.llm-ark/quarantine/ first so it can be restored.
"""


@dataclass
class ArchiveStatus:
    state: str  # ready | not_mounted | not_enrolled | marker_missing | wrong_archive | read_only | unreadable | busy
    headline: str
    detail: str
    path: str
    mounted: bool = False
    writable: bool = False
    readable: bool = False
    fs_type: str | None = None
    mount_point: str | None = None
    total_bytes: int | None = None
    free_bytes: int | None = None
    archive_id: str | None = None
    expected_id: str | None = None
    label: str | None = None
    created_at: str | None = None
    existing_snapshots: int | None = None
    checked_at: float = field(default_factory=time.time)
    network_fs: bool = False
    unraid_user_share: bool = False

    @property
    def can_read(self) -> bool:
        return self.state in {"ready", "read_only", "busy"}

    @property
    def can_write(self) -> bool:
        return self.state == "ready"

    def to_json(self) -> dict:
        data = asdict(self)
        data["can_read"] = self.can_read
        data["can_write"] = self.can_write
        return data


class StorageError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def is_distinct_mount(path: Path) -> bool:
    """True when `path` is its own mount point (a bind mount into the container)."""
    try:
        if os.path.ismount(path):
            return True
        parent = path.resolve().parent
        return os.stat(path).st_dev != os.stat(parent).st_dev
    except OSError:
        return False


def read_identity(archive: Path) -> dict | None:
    path = control_dir(archive) / IDENTITY_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as exc:
        raise StorageError("identity_unreadable", f"Archive identity marker is unreadable: {exc}") from exc
    if data.get("schema") != IDENTITY_SCHEMA or not data.get("archive_id"):
        raise StorageError("identity_invalid", "Archive identity marker is not an LLM Ark marker.")
    return data


def _space(path: Path) -> tuple[int | None, int | None]:
    try:
        st = os.statvfs(path)
    except OSError:
        return None, None
    return st.f_blocks * st.f_frsize, st.f_bavail * st.f_frsize


def _write_probe(folder: Path) -> tuple[bool, str | None]:
    """Create, fsync and remove a probe file. Returns (ok, errno name)."""
    probe = folder / f".write-probe-{secrets.token_hex(6)}"
    try:
        fd = os.open(str(probe), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, b"llm-ark")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.unlink(probe)
        return True, None
    except OSError as exc:
        try:
            probe.unlink(missing_ok=True)
        except OSError:
            pass
        return False, errno.errorcode.get(exc.errno or 0, "EIO")


def inspect_archive(
    archive: Path,
    expected_id: str | None,
    *,
    allow_non_mount: bool = False,
    lock_held_elsewhere: bool = False,
    probe_write: bool = True,
) -> ArchiveStatus:
    path = str(archive)
    if not archive.exists() or not archive.is_dir():
        return ArchiveStatus(
            "not_mounted",
            "Archive share missing. No files written.",
            f"Nothing is mounted at {path}. Map your archive share to this path in the container settings, then check "
            "again. Saved models are untouched.",
            path,
            expected_id=expected_id,
        )
    mounted = is_distinct_mount(archive)
    fstype, mount_point = filesystem_type(archive)
    total, free = _space(archive)
    base = dict(
        path=path,
        mounted=mounted,
        fs_type=fstype,
        mount_point=mount_point,
        total_bytes=total,
        free_bytes=free,
        expected_id=expected_id,
        network_fs=fstype in {"nfs", "nfs4", "cifs", "smb3", "smbfs"},
        unraid_user_share=fstype == "fuse.shfs",
    )
    if not mounted and not allow_non_mount:
        return ArchiveStatus(
            "not_mounted",
            "Archive share missing. No files written.",
            f"{path} is part of the container image, not a mounted share. Files written here would land in "
            "docker.img. Map your archive share to this path and restart the container.",
            **base,
        )
    try:
        entries = [e for e in os.listdir(archive) if e not in IGNORABLE_ENTRIES]
        readable = True
    except PermissionError:
        return ArchiveStatus(
            "unreadable",
            "Archive share is not readable. No files written.",
            f"The container user (uid {os.getuid()}) cannot list {path}. Grant it read and write access to the share.",
            **base,
        )
    try:
        identity = read_identity(archive)
    except StorageError as exc:
        return ArchiveStatus("wrong_archive", "Archive marker is damaged. No files written.", exc.message, readable=True, **base)
    snapshot_count = None
    snapshots_dir = archive / SNAPSHOTS_DIR
    if snapshots_dir.is_dir():
        try:
            snapshot_count = sum(1 for _ in snapshots_dir.glob("*/*/*/llm-ark.json"))
        except OSError:
            snapshot_count = None
    if identity is None:
        if expected_id:
            return ArchiveStatus(
                "marker_missing",
                "Archive marker missing. No files written.",
                f"This app was set up with archive {expected_id[:8]}, but {path} has no LLM Ark marker. The share may "
                "be unmounted or the host path may have changed (a mistyped path becomes an empty folder). Fix the "
                "mapping and check again.",
                readable=readable,
                existing_snapshots=snapshot_count,
                **base,
            )
        return ArchiveStatus(
            "not_enrolled",
            "Archive folder found. Not set up yet.",
            "Set this folder up as your archive to start saving models." if not entries else
            f"{path} already contains {len(entries)} item(s). LLM Ark only enrolls an empty folder, so it never "
            "mixes with other files.",
            readable=readable,
            existing_snapshots=snapshot_count,
            **base,
        )
    archive_id = identity["archive_id"]
    common = dict(
        readable=True,
        archive_id=archive_id,
        label=identity.get("label"),
        created_at=identity.get("created_at"),
        existing_snapshots=snapshot_count,
    )
    if not expected_id:
        return ArchiveStatus(
            "not_enrolled",
            "Existing archive found. Not adopted yet.",
            f"{path} holds archive {archive_id[:8]} with {snapshot_count or 0} saved snapshot(s). Inspect it read-only, "
            "or adopt it to rebuild the library from its manifests.",
            **base,
            **common,
        )
    if archive_id != expected_id:
        return ArchiveStatus(
            "wrong_archive",
            "This is a different archive. No files written.",
            f"Expected archive {expected_id[:8]} but {path} holds archive {archive_id[:8]}. Check the share mapping.",
            **base,
            **common,
        )
    if lock_held_elsewhere:
        return ArchiveStatus(
            "busy",
            "Another LLM Ark is writing to this archive.",
            "Only one LLM Ark container may write to an archive share. Stop the other one; saved models stay readable.",
            **base,
            **common,
        )
    writable = True
    reason = None
    if probe_write:
        writable, reason = _write_probe(control_dir(archive))
    if not writable:
        if reason in {"EROFS", "EACCES", "EPERM"}:
            detail = (
                "Saved models can still be verified. Downloads, repairs and removals are paused until the share is "
                f"writable for uid {os.getuid()}." if reason != "EROFS" else
                "The share is mounted read-only. Saved models can still be verified; downloads are paused."
            )
            return ArchiveStatus("read_only", "Archive is read-only.", detail, writable=False, **base, **common)
        if reason == "ENOSPC":
            return ArchiveStatus("read_only", "Archive disk is full.", "Free space on the share; downloads are paused.", **base, **common)
        return ArchiveStatus("read_only", "Archive writes are failing.", f"A test write failed ({reason}).", **base, **common)
    return ArchiveStatus("ready", "Archive ready.", f"Archive {archive_id[:8]} at {path}.", writable=True, **base, **common)


def enroll(archive: Path, *, label: str | None, allow_non_mount: bool) -> dict:
    """Explicitly create the identity marker in an empty, mounted folder."""
    if not archive.is_dir():
        raise StorageError("not_mounted", "Archive share missing. No files written.")
    if not allow_non_mount and not is_distinct_mount(archive):
        raise StorageError("not_mounted", f"{archive} is not a mounted share. No files written.")
    if read_identity(archive) is not None:
        raise StorageError("already_enrolled", "This folder is already an LLM Ark archive. Adopt it instead.")
    entries = [e for e in os.listdir(archive) if e not in IGNORABLE_ENTRIES]
    if entries:
        raise StorageError(
            "not_empty",
            f"{archive} is not empty ({len(entries)} item(s)). Choose an empty folder or share for the archive.",
        )
    ok, reason = _write_probe(archive)
    if not ok:
        raise StorageError("read_only", f"The archive folder is not writable ({reason}). No files written.")
    identity = {
        "schema": IDENTITY_SCHEMA,
        "version": 1,
        "archive_id": str(uuid.uuid4()),
        "label": (label or "").strip()[:80] or None,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "layout": "snapshots/<owner>/<repo>/<commit>/ (llm-ark.json + models/<owner>/<repo>/)",
    }
    ctrl = control_dir(archive)
    ctrl.mkdir(mode=0o755, exist_ok=False)
    for folder in (staging_root(archive), quarantine_root(archive), verification_log_dir(archive)):
        folder.mkdir(mode=0o755, parents=True, exist_ok=True)
    (archive / SNAPSHOTS_DIR).mkdir(mode=0o755, exist_ok=True)
    write_json_atomic(ctrl / IDENTITY_FILE, identity)
    readme = archive / README_NAME
    readme.write_text(README_TEXT, encoding="utf-8")
    fsync_dir(archive)
    return identity


def ensure_control_dirs(archive: Path) -> None:
    for folder in (staging_root(archive), quarantine_root(archive), verification_log_dir(archive)):
        folder.mkdir(mode=0o755, parents=True, exist_ok=True)


class WriterLock:
    """Advisory flock on .llm-ark/writer.lock held while this instance may write.

    Kernel flock works on local filesystems and Unraid user shares on the same host; it is not
    reliable across hosts over SMB/NFS, which is why the docs say: one active writer per share.
    """

    def __init__(self, archive: Path):
        self.path = control_dir(archive) / WRITER_LOCK
        self.handle = None

    def acquire(self) -> bool:
        if self.handle is not None:
            return True
        try:
            handle = open(self.path, "a+", encoding="utf-8")
        except OSError:
            return False
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(json.dumps({"pid": os.getpid(), "host": os.uname().nodename, "since": time.time()}))
        handle.flush()
        self.handle = handle
        return True

    def held_elsewhere(self) -> bool:
        if self.handle is not None:
            return False
        try:
            with open(self.path, "a+", encoding="utf-8") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    return True
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                return False
        except OSError:
            return False

    def release(self) -> None:
        if self.handle is not None:
            try:
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            finally:
                self.handle.close()
                self.handle = None


@dataclass
class SpacePlan:
    required_bytes: int
    free_bytes: int | None
    headroom_bytes: int
    reserved_bytes: int
    largest_file_bytes: int
    ok: bool
    warnings: list[str]

    def to_json(self) -> dict:
        return asdict(self)


def preflight_space(
    free_bytes: int | None,
    remaining_bytes: int,
    largest_file: int,
    reserved_by_other_jobs: int,
    unraid_user_share: bool,
) -> SpacePlan:
    """Honest space check: remaining payload + other queued work + headroom vs. statvfs free space."""
    headroom = max(1 << 30, int(remaining_bytes * 0.02))
    required = remaining_bytes + reserved_by_other_jobs + headroom
    warnings: list[str] = []
    ok = True
    if free_bytes is None:
        warnings.append("Free space on the archive share could not be read.")
    elif free_bytes < remaining_bytes + headroom:
        ok = False
        warnings.append(
            f"Not enough free space: needs about {human_bytes(remaining_bytes + headroom)}, "
            f"{human_bytes(free_bytes)} free."
        )
    elif free_bytes < required:
        warnings.append(
            f"Fits on its own, but queued downloads already need {human_bytes(reserved_by_other_jobs)}; "
            "together they exceed free space."
        )
    if unraid_user_share and largest_file > 0:
        warnings.append(
            f"Largest file is {human_bytes(largest_file)}. On an Unraid share one disk must hold it whole; make sure "
            "the share's Minimum Free Space is above this."
        )
    return SpacePlan(required, free_bytes, headroom, reserved_by_other_jobs, largest_file, ok, warnings)


def human_bytes(value: int | None) -> str:
    if value is None:
        return "unknown"
    step = 1000.0
    units = ["B", "kB", "MB", "GB", "TB", "PB"]
    size = float(value)
    for unit in units:
        if abs(size) < step or unit == units[-1]:
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
        size /= step
    return f"{value} B"


def disk_usage(path: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(path, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def remove_tree_inside(base: Path, target: Path) -> None:
    """Delete `target` (a directory strictly inside `base`) without following symlinks."""
    base_real = os.path.realpath(base)
    target_real = os.path.realpath(target)
    if not target_real.startswith(base_real.rstrip(os.sep) + os.sep) or target_real == base_real:
        raise StorageError("unsafe_path", "Refusing to delete outside the allowed folder.", 400)
    if os.path.islink(target):
        raise StorageError("unsafe_path", "Refusing to delete a symlink.", 400)
    shutil.rmtree(target)  # rmtree never follows symlinks inside the tree (it unlinks them)
