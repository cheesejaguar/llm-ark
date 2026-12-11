"""Offline integrity: rehash every payload byte and compare with recorded evidence.

Expected values come from two independent records written at archive time:
- the Hub's own evidence pinned in upstream's snapshot.json (LFS SHA-256 or git blob SHA-1), and
- LLM Ark's local SHA-256 in llm-ark.json.
A file passes only when its size and every available hash match. A cached "clean" flag or a
size comparison is never treated as verification.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from model_mirror.payload import PayloadMissingError, PayloadPathError, validate_payload_file

CHUNK = 8 * 1024 * 1024


@dataclass
class ExpectedFile:
    path: str
    size: int
    sha256: str | None = None  # LLM Ark local record
    hub_lfs_sha256: str | None = None
    hub_blob_id: str | None = None


@dataclass
class FileResult:
    path: str
    size: int
    status: str  # verified | missing | damaged | unsafe
    reason: str | None = None
    sha256: str | None = None
    git_blob_sha1: str | None = None


@dataclass
class VerifyReport:
    files: list[FileResult] = field(default_factory=list)
    bytes_hashed: int = 0

    @property
    def verified(self) -> list[FileResult]:
        return [f for f in self.files if f.status == "verified"]

    @property
    def missing(self) -> list[FileResult]:
        return [f for f in self.files if f.status == "missing"]

    @property
    def damaged(self) -> list[FileResult]:
        return [f for f in self.files if f.status in {"damaged", "unsafe"}]

    @property
    def ok(self) -> bool:
        return bool(self.files) and all(f.status == "verified" for f in self.files)

    def summary(self) -> dict:
        return {
            "ok": self.ok,
            "verified": len(self.verified),
            "missing": len(self.missing),
            "damaged": len(self.damaged),
            "bytes_hashed": self.bytes_hashed,
            "problems": [
                {"path": f.path, "status": f.status, "reason": f.reason} for f in self.files if f.status != "verified"
            ],
        }


class Cancelled(Exception):
    pass


def hash_file(
    path: Path,
    size_hint: int,
    on_bytes: Callable[[int], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    drop_cache: bool = True,
) -> tuple[str, str, int]:
    """Return (sha256, git_blob_sha1, bytes_read) reading sequentially in 8 MiB chunks.

    On Linux the page cache for the file is dropped first so a just-written file is
    re-read from the disk rather than from memory.
    """
    sha = hashlib.sha256()
    blob = hashlib.sha1(usedforsecurity=False)
    blob.update(f"blob {size_hint}\0".encode("ascii"))
    read = 0
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        if drop_cache and hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_SEQUENTIAL)
            except OSError:
                pass
        while True:
            if cancelled is not None and cancelled():
                raise Cancelled()
            chunk = os.read(fd, CHUNK)
            if not chunk:
                break
            sha.update(chunk)
            blob.update(chunk)
            read += len(chunk)
            if on_bytes is not None:
                on_bytes(len(chunk))
        if drop_cache and hasattr(os, "posix_fadvise"):
            try:
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            except OSError:
                pass
    finally:
        os.close(fd)
    if read != size_hint:
        # The blob header assumed size_hint; recompute so the value is still a correct git blob id.
        blob = hashlib.sha1(usedforsecurity=False)
        blob.update(f"blob {read}\0".encode("ascii"))
        with open(path, "rb") as handle:
            while chunk := handle.read(CHUNK):
                blob.update(chunk)
    return sha.hexdigest(), blob.hexdigest(), read


def verify_files(
    payload_root: Path,
    expected: Iterable[ExpectedFile],
    *,
    on_bytes: Callable[[int], None] | None = None,
    on_file: Callable[[FileResult], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> VerifyReport:
    report = VerifyReport()
    for item in expected:
        path = payload_root / item.path
        try:
            validate_payload_file(payload_root, path, item.path)
        except PayloadMissingError:
            result = FileResult(item.path, item.size, "missing", "file is missing")
            report.files.append(result)
            if on_file:
                on_file(result)
            if on_bytes:
                on_bytes(0)
            continue
        except PayloadPathError as exc:
            result = FileResult(item.path, item.size, "unsafe", str(exc))
            report.files.append(result)
            if on_file:
                on_file(result)
            continue
        actual_size = os.lstat(path).st_size
        if actual_size != item.size:
            result = FileResult(item.path, item.size, "damaged", f"size {actual_size} bytes, expected {item.size}")
            report.files.append(result)
            if on_file:
                on_file(result)
            if on_bytes:
                on_bytes(item.size)  # count it as processed for progress without reading it
            continue
        sha256, blob_id, read = hash_file(path, item.size, on_bytes=on_bytes, cancelled=cancelled)
        report.bytes_hashed += read
        reasons = []
        if item.hub_lfs_sha256 and sha256 != item.hub_lfs_sha256:
            reasons.append("SHA-256 differs from the Hub's LFS hash")
        if item.hub_blob_id and not item.hub_lfs_sha256 and blob_id != item.hub_blob_id:
            reasons.append("git blob hash differs from the Hub's")
        if item.sha256 and sha256 != item.sha256:
            reasons.append("SHA-256 differs from the archived record")
        if not (item.hub_lfs_sha256 or item.hub_blob_id or item.sha256):
            reasons.append("no recorded hash to compare against")
        result = FileResult(
            item.path,
            item.size,
            "damaged" if reasons else "verified",
            "; ".join(reasons) or None,
            sha256,
            blob_id,
        )
        report.files.append(result)
        if on_file:
            on_file(result)
    return report
