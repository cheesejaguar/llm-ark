"""Seed staging with independent files. Never hard-link revisions or trust a source's size alone."""

import ctypes
import fcntl
import hashlib
import os
import shutil
import sys
import tempfile
from pathlib import Path

from .collections_local import source_file
from .layout import LayoutError, atomic_output, directory_fd, read_manifest, safe_child


class InsufficientSpace(RuntimeError):
    pass


def _clone(reader, folder, name):
    if sys.platform == "darwin":
        clone = getattr(ctypes.CDLL(None, use_errno=True), "fclonefileat", None)
        if clone and clone(reader.fileno(), folder, os.fsencode(name), 0) == 0:
            return True
    elif sys.platform.startswith("linux"):
        # Linux FICLONE. A failure leaves the source untouched.
        try:
            with atomic_output(folder, name, mode=0o644) as writer:
                fcntl.ioctl(writer.fileno(), getattr(fcntl, "FICLONE", 0x40049409), reader.fileno())
            return True
        except OSError:
            pass
    return False


def supports_clone(archive):
    try:
        staging = safe_child(archive, ".llm-ark/staging")
        with tempfile.TemporaryDirectory(dir=staging) as probe:
            with directory_fd(Path(probe)) as folder, tempfile.TemporaryFile(dir=probe) as sample:
                sample.write(b"LLM Ark\n")
                sample.flush()
                return _clone(sample, folder, "probe")
    except (OSError, LayoutError):
        return False


def plan_reuse(archive, archive_id, repo_id, files, saved):
    wanted = {}
    for file in files:
        digest = file.get("hub_lfs_sha256") or file.get("hub_blob_id")
        if digest:
            wanted.setdefault((digest, file["size"]), []).append(file["path"])
    sources = {}
    for row in saved[:20]:
        if not wanted:
            break
        if row["verify_result"] != "intact" or row["verify_origin"] != "local":
            continue
        try:
            rel = f"snapshots/{repo_id}/{row['commit_sha']}"
            manifest = read_manifest(safe_child(archive, rel), repo_id=repo_id,
                                     commit=row["commit_sha"], archive_id=archive_id)
            for f in manifest.files:
                for digest in (f.sha256, f.git_blob_sha1):
                    key = (digest, f.size)
                    if key in wanted:
                        src = f"{rel}/{manifest.payload_dir}/{f.path}"
                        if safe_child(archive, src).is_file():
                            for path in wanted.pop(key):
                                sources[path] = src
        except (OSError, LayoutError):
            continue
    reusable = sum(f["size"] for f in files if f["path"] in sources)
    clone = bool(reusable) and supports_clone(archive)
    return {"sources": sources, "reusable": reusable, "clone": clone}


def seed(spec, payload, progress, cancelled):
    plan = spec["plan"]
    archive = Path(spec["archive_dir"])
    imported = plan.get("import_sources", {})
    reuse = plan.get("reuse", {})
    cloned = copied = 0
    for target in plan["files"]:
        name = target["path"]
        existing = reuse.get("sources", {}).get(name)
        selected = imported.get(name)
        if not (existing or selected):
            continue
        dst = safe_child(payload, name)
        if dst.exists() and not plan.get("local"):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            root, src = (archive, existing) if existing else (Path(spec["import_dir"]), selected["source"])
            with source_file(root, src) as reader, directory_fd(dst.parent) as folder:
                before = os.fstat(reader.fileno())
                if before.st_size != target["size"] or (not existing and before.st_mtime_ns != selected["mtime_ns"]):
                    raise LayoutError("The import changed. Scan the collection again.")
                if existing and reuse["clone"] and _clone(reader, folder, name):
                    cloned += before.st_size
                    continue
                # A per-file clone can fail across Unraid disks even when the probe succeeded.
                # Recheck the full copy against available space before writing any fallback bytes.
                if existing and reuse["clone"] and shutil.disk_usage(payload).free < before.st_size + (1 << 30):
                    raise InsufficientSpace("Cloning failed and the fallback copy needs more free space.")
                # Ordinary copies still save bandwidth. Local-only imports retain a hash from the source.
                sha = hashlib.sha256()
                blob = hashlib.sha1(f"blob {before.st_size}\0".encode(), usedforsecurity=False)
                with atomic_output(folder, name, mode=0o644) as writer:
                    while data := reader.read(8 * 1024 * 1024):
                        cancelled()
                        writer.write(data)
                        progress(len(data))
                        if plan.get("local"):
                            sha.update(data)
                            blob.update(data)
                    if writer.tell() != before.st_size or os.fstat(reader.fileno()).st_mtime_ns != before.st_mtime_ns:
                        raise LayoutError("Source changed during the copy.")
                    if plan.get("local"):
                        if selected.get("expected") not in (None, sha.hexdigest(), blob.hexdigest()):
                            raise LayoutError("The source file does not match its cache digest.")
                        target["local_sha256"] = sha.hexdigest()
                copied += before.st_size
        except (OSError, LayoutError):
            if plan.get("local"):
                raise
            # The pinned mirror fetches missing files and rejects stale or corrupt candidates.
    return {"cloned_bytes": cloned, "copied_bytes": copied}
