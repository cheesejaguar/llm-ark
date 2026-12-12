"""Job runner: one child process per job, started by the supervisor.

    python -I -m llm_ark.runner        (job spec as JSON on stdin; no secrets in argv)

The child speaks newline-delimited JSON on a private file descriptor (the original stdout);
anything upstream libraries print is redirected to stderr, which the supervisor captures as
a redacted log. The runner never imports model code, never unpickles, never executes repo
content: payloads are opaque bytes.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import signal
import sys
import threading
import time
import traceback
from pathlib import Path

from .integrity import Cancelled, ExpectedFile, verify_files
from .layout import (
    MANIFEST_NAME,
    LayoutError,
    ManifestFile,
    SnapshotManifest,
    fsync_dir,
    iso_now,
    open_regular,
    payload_rel,
    read_json,
    read_manifest,
    safe_child,
    staging_root,
    validate_commit,
    validate_repo_id,
    write_json_atomic,
)
from .redact import redact, register_secret

_out = None
_cancel = threading.Event()


class JobCancelled(KeyboardInterrupt):
    """Raised in the main thread on SIGTERM; a BaseException so `except Exception` cannot swallow it."""


class JobFailed(Exception):
    def __init__(self, code: str, message: str, **extra):
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


def emit(kind: str, **payload) -> None:
    line = json.dumps({"type": kind, "ts": time.time(), **payload}, default=str)
    _out.write(redact(line) + "\n")
    _out.flush()


def log(message: str, level: str = "info") -> None:
    emit("log", level=level, message=message)


def _on_sigterm(signum, frame):  # pragma: no cover - exercised via subprocess tests
    _cancel.set()
    raise JobCancelled()


def check_identity(archive: Path, expected: str) -> None:
    from .storage import StorageError, read_identity

    try:
        data = read_identity(archive)
    except StorageError as exc:
        raise JobFailed("archive_marker_missing", "Archive marker unreadable. No files written.") from exc
    if not data:
        raise JobFailed("archive_marker_missing", "Archive marker missing. No files written.")
    if data["archive_id"] != expected:
        raise JobFailed("archive_mismatch", "This is a different archive than expected. No files written.")


def _classify_os_error(exc: OSError, context: str) -> JobFailed:
    if exc.errno == errno.ENOSPC or exc.errno == getattr(errno, "EDQUOT", -1):
        return JobFailed(
            "disk_full",
            f"The archive disk filled up while {context}. The partial download is kept so it can resume; free space, "
            "then choose Retry download.",
        )
    if exc.errno == errno.EROFS:
        return JobFailed("read_only", f"Archive became read-only while {context}. Nothing was published.")
    if exc.errno in (errno.EACCES, errno.EPERM):
        return JobFailed(
            "permission_denied",
            f"Permission denied while {context} ({os.path.basename(str(exc.filename or ''))}). Check that the "
            f"container user (uid {os.getuid()}) can write to the archive share.",
        )
    if exc.errno == errno.EXDEV:
        return JobFailed("cross_device", "Staging and the archive are on different filesystems; refusing to copy. "
                         "Nothing was published.")
    if exc.errno == errno.EIO:
        return JobFailed("io_error", f"The disk reported an I/O error while {context}. Nothing was published; check "
                         "the array's disk health.")
    return JobFailed("os_error", redact(f"{exc.strerror or exc} while {context}."))


def _install_faults(spec: dict) -> None:
    faults = spec.get("faults") or ""
    if not faults:
        return
    for fault in faults.split(","):
        if fault.startswith("enospc_after:"):
            limit = int(fault.split(":", 1)[1])
            from model_mirror import checksums

            original = checksums.HashingWriter.write
            state = {"n": 0}

            def failing_write(self, data, _orig=original, _state=state, _limit=limit):
                _state["n"] += len(data)
                if _state["n"] > _limit:
                    raise OSError(errno.ENOSPC, "No space left on device (injected)")
                return _orig(self, data)

            checksums.HashingWriter.write = failing_write
        elif fault == "fsync_eio":
            real_fsync = os.fsync
            state = {"armed": True}

            def failing_fsync(fd, _real=real_fsync, _state=state):
                if _state["armed"]:
                    _state["armed"] = False
                    raise OSError(errno.EIO, "Input/output error (injected)")
                return _real(fd)

            os.fsync = failing_fsync


def _fault_point(spec: dict, name: str) -> None:
    if name in (spec.get("faults") or "").split(","):
        sys.stderr.write(f"fault injection: {name}\n")
        sys.stderr.flush()
        os._exit(137)


class ProgressPoller(threading.Thread):
    """Reports bytes on disk for a staging payload once per second."""

    def __init__(self, payload: Path, files: list[dict], phase: str):
        super().__init__(daemon=True)
        self.payload = payload
        self.files = files
        self.phase = phase
        self.stop_event = threading.Event()

    def sample(self) -> dict:
        done = 0
        files_done = 0
        active = []
        for f in self.files:
            final = self.payload / f["path"]
            partial = final.with_name(final.name + ".incomplete")
            try:
                st = os.lstat(final)
                if st.st_size == f["size"]:
                    done += f["size"]
                    files_done += 1
                    continue
            except OSError:
                pass
            try:
                size = os.lstat(partial).st_size
                done += min(size, f["size"])
                active.append({"path": f["path"], "bytes_done": size, "bytes_total": f["size"]})
            except OSError:
                pass
        return {"bytes_done": done, "files_done": files_done, "active": active[:8]}

    def run(self) -> None:
        while not self.stop_event.wait(1.0):
            try:
                emit("progress", phase=self.phase, **self.sample())
            except Exception:  # noqa: S110  # pragma: no cover - progress is best effort
                pass

    def stop(self) -> None:
        self.stop_event.set()


class HashProgress:
    def __init__(self, total: int, files_total: int, phase: str = "verifying"):
        self.total = total
        self.files_total = files_total
        self.done = 0
        self.files_done = 0
        self.phase = phase
        self.last = 0.0

    def on_bytes(self, n: int) -> None:
        self.done += n
        now = time.monotonic()
        if now - self.last >= 0.5:
            self.last = now
            emit("progress", phase=self.phase, bytes_done=self.done, bytes_total=self.total,
                 files_done=self.files_done, files_total=self.files_total)

    def on_file(self, result) -> None:
        self.files_done += 1
        if result.status != "verified":
            log(f"{result.status}: {result.path} ({result.reason})", "warning")


def _upstream_config(root: Path, spec: dict):
    from model_mirror.config import Config

    return Config(
        directory=root,
        checksum=True,
        checksum_workers=1,
        download_workers=1,
        stall_timeout_seconds=int(spec.get("stall_timeout", 600)),
        stall_retries=3,
        verify_after_mirror=True,
        hf_xet_reconstruct_write_sequentially=bool(spec.get("hdd_sequential", True)),
        hf_xet_num_concurrent_range_gets=1,
        token_path=Path(spec["token_path"]) if spec.get("token_path") else None,
    )


def _expected_from_plan(plan_files: list[dict]) -> list[ExpectedFile]:
    return [
        ExpectedFile(f["path"], int(f["size"]), f.get("local_sha256"), f.get("hub_lfs_sha256"), f.get("hub_blob_id"))
        for f in plan_files
    ]


def _expected_from_manifest(manifest: SnapshotManifest) -> list[ExpectedFile]:
    return [ExpectedFile(f.path, f.size, f.sha256, f.hub_lfs_sha256, f.hub_blob_id, f.git_blob_sha1) for f in manifest.files]


def _compare_plan(snapshot_files, plan_files: list[dict]) -> list[str]:
    actual = {f.path: (f.size, f.lfs_sha256, f.blob_id) for f in snapshot_files}
    expected = {f["path"]: (int(f["size"]), f.get("hub_lfs_sha256"), f.get("hub_blob_id")) for f in plan_files}
    problems = []
    for path in sorted(set(actual) | set(expected)):
        if path not in actual:
            problems.append(f"missing from Hub listing: {path}")
        elif path not in expected:
            problems.append(f"not in the confirmed plan: {path}")
        elif actual[path] != expected[path]:
            problems.append(f"metadata changed: {path}")
    return problems


def _run_upstream_mirror(root: Path, spec: dict, repo_id: str, commit: str) -> None:
    from model_mirror.lock import ModelBusyError
    from model_mirror.mirror import mirror

    from . import hub as hubmod
    from . import netguard

    netguard.install(spec["hub_endpoint"])
    hubmod.set_endpoint(spec["hub_endpoint"])
    config = _upstream_config(root, spec)
    try:
        result = mirror(config, repo_id, revision=commit, verify_after=True,
                        stall_timeout_seconds=int(spec.get("stall_timeout", 600)))
    except (JobCancelled, KeyboardInterrupt):
        raise
    except ModelBusyError as exc:
        raise JobFailed("busy", "Another process is working on this revision. Try again when it finishes.") from exc
    except OSError as exc:
        from huggingface_hub.errors import HfHubHTTPError

        if not isinstance(exc, HfHubHTTPError) and exc.errno is not None:
            raise _classify_os_error(exc, "downloading") from exc
        _raise_hub_failure(exc, spec, commit)
    except hubmod.HubError:
        raise
    except Exception as exc:
        _raise_hub_failure(exc, spec, commit)
    if result.status not in {"downloaded", "complete"}:
        raise JobFailed("upstream_unverified", f"model-mirror finished with status {result.status!r}; nothing was "
                        "published.")


def _raise_hub_failure(exc: Exception, spec: dict, commit: str):
    from . import hub as hubmod

    name = exc.__class__.__name__
    if "DownloadIntegrity" in name or "UnsafeDownload" in name:
        raise JobFailed("integrity_error", redact(f"Hugging Face served data that did not match its own hashes: "
                                                  f"{exc}. The bad partial file was discarded.")) from exc
    if "StallTimeout" in name:
        raise JobFailed("stalled", "The download stopped making progress and was retried until it gave up. "
                        "Retry download to resume from where it stopped.") from exc
    classified = hubmod._classify(exc, commit, bool(spec.get("token_path")))
    if classified.code == "repo_not_found":
        classified = hubmod.HubError(
            "repo_gone",
            "Hugging Face no longer serves this repository or commit. Files already downloaded are kept in "
            "staging; nothing was published.",
            404,
        )
    raise classified from exc


def _manifest_from(spec: dict, plan: dict, report, archive_id: str, verified_at: str) -> SnapshotManifest:
    owner, name = validate_repo_id(spec["repo_id"])
    by_path = {r.path: r for r in report.files}
    files = []
    for f in plan["files"]:
        r = by_path[f["path"]]
        files.append(ManifestFile(f["path"], int(f["size"]), r.sha256, r.git_blob_sha1,
                                  f.get("hub_lfs_sha256"), f.get("hub_blob_id")))
    from importlib.metadata import version

    try:
        upstream_version = version("model-mirror-cli")
    except Exception:  # pragma: no cover
        upstream_version = ""
    return SnapshotManifest(
        repo_id=spec["repo_id"],
        resolved_commit=spec["commit"],
        requested_revision=spec.get("requested_ref") or spec["commit"],
        files=files,
        payload_dir=payload_rel(owner, name),
        archive_id=archive_id,
        published_at=iso_now(),
        resolved_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(plan.get("resolved_at") or time.time())),
        license=plan.get("license"),
        gated=bool(plan.get("gated")),
        private=bool(plan.get("private")),
        last_modified=plan.get("last_modified"),
        verified_at=verified_at,
        verify_method="full-rehash",
        hub_endpoint="local" if plan.get("local") else spec["hub_endpoint"],
        partial=bool(plan.get("local")),
        job_id=spec.get("job_id"),
        app_version=spec.get("app_version", ""),
        upstream_version=upstream_version,
    )


def _append_verification(archive: Path, repo_id: str, commit: str, summary: dict, method: str) -> None:
    try:
        folder = safe_child(archive, ".llm-ark/verifications")
        folder.mkdir(parents=True, exist_ok=True)
        owner, name = validate_repo_id(repo_id)
        record = {"at": iso_now(), "repo_id": repo_id, "commit": commit, "method": method,
                  "verified": summary["verified"], "missing": summary["missing"], "damaged": summary["damaged"],
                  "bytes_hashed": summary["bytes_hashed"]}
        with open_regular(folder / f"{owner}--{name}.jsonl", append=True) as handle:
            handle.write((json.dumps(record) + "\n").encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
    except (LayoutError, OSError) as exc:
        log(f"could not append verification record ({exc}). Result is saved in the catalog.", "warning")


def _record_attempt(staging: Path, spec: dict, payload: Path, plan_files: list[dict]) -> None:
    """Keep resumed-download provenance: every attempt, what was already on disk when it started."""
    path = staging / "llm-ark-job.json"
    try:
        data = read_json(path)
    except FileNotFoundError:
        data = {"schema": "llm-ark-staging", "version": 1, "job_id": spec.get("job_id"), "op": spec["op"],
                "repo_id": spec["repo_id"], "commit": spec["commit"], "requested_ref": spec.get("requested_ref"),
                "attempts": []}
    poller = ProgressPoller(payload, plan_files, "downloading")
    on_disk = poller.sample()["bytes_done"] if payload.exists() else 0
    data["attempts"].append({"started_at": iso_now(), "bytes_already_on_disk": on_disk, "pid": os.getpid()})
    write_json_atomic(path, data)
    if on_disk:
        log(f"resuming: {on_disk} bytes already in staging from an earlier attempt")


# Operations -------------------------------------------------------------------------------------------


def op_archive(spec: dict) -> dict:
    archive = Path(spec["archive_dir"])
    repo_id = spec["repo_id"]
    owner, name = validate_repo_id(repo_id)
    commit = validate_commit(spec["commit"])
    plan = spec["plan"]
    check_identity(archive, spec["archive_id"])
    final = safe_child(archive, f"snapshots/{owner}/{name}/{commit}")
    if (final / MANIFEST_NAME).exists():
        manifest = read_manifest(final, repo_id=repo_id, commit=commit, archive_id=spec["archive_id"])
        if manifest.job_id == spec["job_id"]:
            log("Found this job’s published revision. Rechecking it before recording success.")
            rel = f"snapshots/{repo_id}/{commit}"
            verified = op_verify({**spec, "snapshot_rel": rel})
            if not verified["verify"]["ok"]:
                raise JobFailed("verify_failed", "The existing snapshot did not pass verification.")
            return {"published": True, "already": True, "snapshot_rel": rel, **verified,
                    "bytes": manifest.total_bytes, "files": len(manifest.files)}
    if final.exists():
        raise JobFailed("target_exists", "A folder already exists where this revision would be saved, without an "
                        "LLM Ark manifest. Nothing was changed.")
    staging = safe_child(archive, f".llm-ark/staging/{spec['staging_key']}")
    staging.mkdir(parents=True, exist_ok=True)
    payload = safe_child(staging, payload_rel(owner, name))
    _record_attempt(staging, spec, payload, plan["files"])
    _install_faults(spec)

    from .reuse import InsufficientSpace, seed

    def check_cancel():
        if _cancel.is_set():
            raise JobCancelled()

    reuse_stats = {}
    if plan.get("import_sources") or plan.get("reuse", {}).get("sources"):
        emit("phase", phase="copying", bytes_total=plan["total_bytes"], files_total=plan["file_count"])
        copying = HashProgress(plan["total_bytes"], plan["file_count"], phase="copying")
        try:
            reuse_stats = seed(spec, payload, copying.on_bytes, check_cancel)
        except InsufficientSpace as exc:
            raise JobFailed("insufficient_space", str(exc)) from exc
        if plan.get("reuse", {}).get("clone"):
            remaining = plan["total_bytes"] - ProgressPoller(payload, plan["files"], "copying").sample()["bytes_done"]
            if shutil.disk_usage(payload if payload.exists() else staging).free < remaining + (1 << 30):
                raise JobFailed("insufficient_space", "The remaining files no longer fit. Free space and retry.")
        log(f"Prepared {reuse_stats['cloned_bytes']} bytes by cloning and {reuse_stats['copied_bytes']} by copying.")
    if not plan.get("local"):
        emit("phase", phase="downloading", bytes_total=plan["total_bytes"], files_total=plan["file_count"])
        poller = ProgressPoller(payload, plan["files"], "downloading")
        poller.start()
        try:
            _run_upstream_mirror(staging, spec, repo_id, commit)
        finally:
            poller.stop()
        emit("progress", phase="downloading", **poller.sample())

        from model_mirror.hub import read_snapshot_plan

        snapshot = read_snapshot_plan(payload)
        if snapshot is None or snapshot.resolved_commit != commit:
            raise JobFailed("upstream_unverified", "model-mirror did not record the pinned commit; nothing was published.")
        mismatches = _compare_plan(snapshot.files, plan["files"])
        if mismatches:
            raise JobFailed("plan_mismatch", "Hugging Face returned a different file list for this commit than the one "
                            "you confirmed. Nothing was published.", details=mismatches[:20])

    emit("phase", phase="verifying", bytes_total=plan["total_bytes"], files_total=plan["file_count"])
    progress = HashProgress(plan["total_bytes"], plan["file_count"])
    try:
        report = verify_files(payload, _expected_from_plan(plan["files"]), on_bytes=progress.on_bytes,
                              on_file=progress.on_file, cancelled=_cancel.is_set)
    except Cancelled:
        raise JobCancelled() from None
    except OSError as exc:
        raise _classify_os_error(exc, "verifying") from exc
    upstream_rows = _upstream_manifest_rows(payload)
    for r in report.files:
        row = upstream_rows.get(r.path)
        if r.status == "verified" and row and row.get("sha256") and row["sha256"] != r.sha256:
            r.status, r.reason = "damaged", "bytes changed on disk after download"
    if not report.ok:
        for r in report.damaged:
            if r.status == "unsafe":
                continue
            try:
                safe_child(payload, r.path).unlink()
            except (OSError, LayoutError):
                pass
        summary = report.summary()
        raise JobFailed("verify_failed", f"Read-back verification failed: {summary['missing']} missing, "
                        f"{summary['damaged']} damaged. Damaged files were removed from staging; Retry download fetches "
                        "them again. Nothing was published.", details=summary["problems"][:20])

    emit("phase", phase="publishing")
    verified_at = iso_now()
    manifest = _manifest_from(spec, plan, report, spec["archive_id"], verified_at)
    try:
        write_json_atomic(staging / MANIFEST_NAME, manifest.to_json())
        _fault_point(spec, "crash_before_publish")
        check_identity(archive, spec["archive_id"])
        final.parent.mkdir(parents=True, exist_ok=True)
        if final.exists():
            raise JobFailed("target_exists", "Another copy of this revision appeared while publishing; nothing was "
                            "overwritten.")
        os.rename(staging, final)
        fsync_dir(final.parent)
        fsync_dir(staging.parent)
    except OSError as exc:
        raise _classify_os_error(exc, "publishing") from exc
    _fault_point(spec, "crash_after_publish")
    summary = report.summary()
    _append_verification(archive, repo_id, commit, summary, "full-rehash")
    log(f"published {len(manifest.files)} files, {manifest.total_bytes} bytes; read-back rehash clean")
    return {"published": True, "snapshot_rel": f"snapshots/{owner}/{name}/{commit}", "bytes": manifest.total_bytes,
            "files": len(manifest.files), "verified_at": verified_at, "verify": summary, **reuse_stats}


def _upstream_manifest_rows(payload: Path) -> dict:
    try:
        from model_mirror.checksums import load_manifest

        return load_manifest(payload)
    except Exception:
        return {}


def op_verify(spec: dict) -> dict:
    archive = Path(spec["archive_dir"])
    check_identity(archive, spec["archive_id"])
    snapshot_dir = safe_child(archive, spec["snapshot_rel"])
    manifest = read_manifest(snapshot_dir, repo_id=spec["repo_id"], commit=spec["commit"],
                             archive_id=spec["archive_id"])
    payload = safe_child(snapshot_dir, manifest.payload_dir)
    notes = []
    from model_mirror.hub import read_snapshot_plan

    plan_path = safe_child(payload, ".model-mirror/snapshot.json")
    if plan_path.exists() and (not plan_path.is_file() or plan_path.stat().st_size > 64 * 1024 * 1024):
        raise JobFailed("invalid_metadata", "The upstream file list is not a valid snapshot record.")
    try:
        upstream = read_snapshot_plan(payload)
    except Exception as exc:
        upstream = None
        notes.append(f"upstream snapshot.json unreadable: {exc}")
    if upstream is None:
        notes.append("Local import. Verified against the original file hashes." if manifest.partial else
                     "upstream snapshot.json is missing; verified against llm-ark.json only")
    else:
        plan_files = [{"path": f.path, "size": f.size, "hub_lfs_sha256": f.hub_lfs_sha256,
                       "hub_blob_id": f.hub_blob_id} for f in manifest.files]
        if (upstream.resolved_commit != manifest.resolved_commit or upstream.repo_id != manifest.repo_id
                or upstream.repo_type != "model" or _compare_plan(upstream.files, plan_files)):
            raise JobFailed("manifest_mismatch", "The two archived file lists disagree. Check the snapshot metadata "
                            "against an independent backup before repairing.")
    expected = _expected_from_manifest(manifest)
    total = manifest.total_bytes
    emit("phase", phase="verifying", bytes_total=total, files_total=len(expected))
    progress = HashProgress(total, len(expected))
    try:
        report = verify_files(payload, expected, on_bytes=progress.on_bytes, on_file=progress.on_file,
                              cancelled=_cancel.is_set)
    except Cancelled:
        raise JobCancelled() from None
    except OSError as exc:
        raise _classify_os_error(exc, "verifying") from exc
    summary = report.summary()
    summary["notes"] = notes
    summary["files"] = [{"path": f.path, "status": f.status, "reason": f.reason} for f in report.files]
    if spec.get("record", True):
        _append_verification(archive, manifest.repo_id, manifest.resolved_commit, summary, "full-rehash")
    return {"verify": summary, "verified_at": iso_now()}


def _link_or_copy(src: Path, dst: Path) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst, follow_symlinks=False)
        return "link"
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EMLINK, errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", -1)):
            raise
    shutil.copy2(src, dst, follow_symlinks=False)
    return "copy"


def op_repair(spec: dict) -> dict:
    """Restore missing/damaged files of the same commit without mutating the saved copy in place."""
    archive = Path(spec["archive_dir"])
    check_identity(archive, spec["archive_id"])
    snapshot_dir = safe_child(archive, spec["snapshot_rel"])
    manifest = read_manifest(snapshot_dir, repo_id=spec["repo_id"], commit=spec["commit"],
                             archive_id=spec["archive_id"])
    owner, name = validate_repo_id(manifest.repo_id)
    commit = manifest.resolved_commit
    payload = safe_child(snapshot_dir, manifest.payload_dir)
    problems = set(spec.get("problem_paths") or [])
    if not problems:
        raise JobFailed("nothing_to_repair", "The last verification found nothing to repair. Verify offline first.")
    staging = safe_child(archive, f".llm-ark/staging/{spec['staging_key']}")
    if staging.exists():
        # This job may be retried after a crash. Keep any recovery evidence until reconciliation.
        if (staging.parent / f"{staging.name}.swap.json").exists():
            raise JobFailed("repair_interrupted", "A repair is awaiting recovery. Restart with the archive writable.")
        shutil.rmtree(staging)
    staged_payload = staging / manifest.payload_dir
    staged_payload.mkdir(parents=True)
    copies = 0
    emit("phase", phase="preparing")
    for f in manifest.files:
        if f.path in problems:
            continue
        src = safe_child(payload, f.path)
        try:
            if _link_or_copy(src, safe_child(staged_payload, f.path)) == "copy":
                copies += 1
        except FileNotFoundError:
            problems.add(f.path)
        except OSError as exc:
            raise _classify_os_error(exc, "preparing the repair") from exc
    if copies:
        log(f"hard links unavailable for {copies} file(s); copied them instead", "warning")
    for meta in (".model-mirror/snapshot.json", ".manifest"):
        src = safe_child(payload, meta)
        if src.is_file():
            dst = staged_payload / meta
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst, follow_symlinks=False)
    plan_files = [{"path": f.path, "size": f.size, "hub_lfs_sha256": f.hub_lfs_sha256, "hub_blob_id": f.hub_blob_id}
                  for f in manifest.files]
    total = manifest.total_bytes
    emit("phase", phase="downloading", bytes_total=total, files_total=len(plan_files))
    spec = {**spec, "repo_id": manifest.repo_id, "commit": commit}
    _install_faults(spec)
    poller = ProgressPoller(staged_payload, plan_files, "downloading")
    poller.start()
    try:
        _run_upstream_mirror(staging, spec, manifest.repo_id, commit)
    finally:
        poller.stop()
    emit("phase", phase="verifying", bytes_total=total, files_total=len(plan_files))
    progress = HashProgress(total, len(plan_files))
    try:
        report = verify_files(staged_payload, _expected_from_manifest(manifest), on_bytes=progress.on_bytes,
                              on_file=progress.on_file, cancelled=_cancel.is_set)
    except Cancelled:
        raise JobCancelled() from None
    if not report.ok:
        summary = report.summary()
        raise JobFailed("verify_failed", "The repaired copy did not verify; the saved copy was left exactly as it was.",
                        details=summary["problems"][:20])
    emit("phase", phase="publishing")
    verified_at = iso_now()
    data = manifest.to_json()
    data["evidence"]["local_verified_at"] = verified_at
    data.setdefault("history", []).append({"event": "repaired", "at": verified_at, "paths": sorted(problems),
                                           "job_id": spec.get("job_id")})
    write_json_atomic(staging / MANIFEST_NAME, data)
    replaced_rel = f"{spec['quarantine_name']}/{commit}"
    replaced = safe_child(archive, f".llm-ark/quarantine/{replaced_rel}")
    replaced.parent.mkdir(parents=True, exist_ok=True)
    journal = staging_root(archive) / f"{spec['staging_key']}.swap.json"
    write_json_atomic(journal, {"snapshot_rel": spec["snapshot_rel"], "staging_key": spec["staging_key"],
                                "replaced_rel": replaced_rel, "at": verified_at})
    check_identity(archive, spec["archive_id"])
    try:
        os.rename(snapshot_dir, replaced)
    except OSError as exc:
        journal.unlink(missing_ok=True)
        raise _classify_os_error(exc, "setting the old copy aside") from exc
    try:
        _fault_point(spec, "crash_mid_swap")
        os.rename(staging, snapshot_dir)
    except OSError as exc:
        os.rename(replaced, snapshot_dir)  # roll back: the saved copy goes back exactly where it was
        journal.unlink(missing_ok=True)
        raise _classify_os_error(exc, "swapping in the repaired copy") from exc
    fsync_dir(snapshot_dir.parent)
    fsync_dir(replaced.parent)
    journal.unlink(missing_ok=True)
    summary = report.summary()
    _append_verification(archive, manifest.repo_id, commit, summary, "full-rehash after repair")
    return {"repaired": sorted(problems), "replaced_rel": replaced_rel, "verified_at": verified_at, "verify": summary,
            "bytes": total, "files": len(manifest.files), "snapshot_rel": spec["snapshot_rel"]}


def op_export(spec: dict) -> dict:
    archive = Path(spec["archive_dir"])
    check_identity(archive, spec["archive_id"])
    from .storage import is_distinct_mount

    export_root = Path(spec["export_dir"])
    if (export_root.is_symlink() or not export_root.is_dir()
            or not (spec.get("allow_non_mount") or is_distinct_mount(export_root))):
        raise JobFailed("export_disabled", "The export mount is missing.")
    snapshot_dir = safe_child(archive, spec["snapshot_rel"])
    manifest = read_manifest(snapshot_dir, repo_id=spec["repo_id"], commit=spec["commit"],
                             archive_id=spec["archive_id"])
    payload = safe_child(snapshot_dir, manifest.payload_dir)
    owner, name = validate_repo_id(manifest.repo_id)
    dest_name = f"{owner}--{name}--{manifest.resolved_commit[:12]}"
    dest = safe_child(export_root, dest_name)
    if dest.exists():
        raise JobFailed("export_exists", f"{dest_name} already exists in the export folder. Remove it there first.")
    if any(f.path.split("/")[0].casefold() == "llm-ark-export.json" for f in manifest.files):
        raise JobFailed("export_conflict", "A model file has the same name as the export record. Nothing was copied.")
    partial = safe_child(export_root, f".partial-{dest_name}")
    try:
        partial.mkdir()
    except FileExistsError as exc:
        raise JobFailed("export_exists", f"{partial.name} already exists. Inspect it and move it before retrying.") from exc
    total = manifest.total_bytes
    emit("phase", phase="copying", bytes_total=total, files_total=len(manifest.files))
    progress = HashProgress(total, len(manifest.files), phase="copying")
    try:
        for f in manifest.files:
            src = safe_child(payload, f.path)
            dst = safe_child(partial, f.path)
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open_regular(src) as reader, open(dst, "xb") as writer:
                while True:
                    if _cancel.is_set():
                        raise JobCancelled()
                    chunk = reader.read(8 * 1024 * 1024)
                    if not chunk:
                        break
                    writer.write(chunk)
                    progress.on_bytes(len(chunk))
                writer.flush()
                os.fsync(writer.fileno())
            progress.files_done += 1
        emit("phase", phase="verifying", bytes_total=total, files_total=len(manifest.files))
        check = HashProgress(total, len(manifest.files))
        report = verify_files(partial, _expected_from_manifest(manifest), on_bytes=check.on_bytes,
                              on_file=check.on_file, cancelled=_cancel.is_set)
        if not report.ok:
            raise JobFailed("verify_failed", "The exported copy did not verify; it was left in the export folder as "
                            f".partial-{dest_name} for inspection.")
        write_json_atomic(partial / "llm-ark-export.json", {
            "exported_from": manifest.repo_id, "commit": manifest.resolved_commit, "at": iso_now(),
            "files": len(manifest.files), "bytes": total, "verified": "full-rehash of the exported copy",
        })
        os.rename(partial, dest)
        fsync_dir(export_root)
    except OSError as exc:
        raise _classify_os_error(exc, "exporting") from exc
    return {"export_name": dest_name, "bytes": total, "files": len(manifest.files)}


OPS = {"archive": op_archive, "verify": op_verify, "repair": op_repair, "export": op_export}


def main() -> int:
    global _out
    # Protocol on a private copy of stdout; route fd 1 to stderr so stray prints cannot corrupt it.
    protocol_fd = os.dup(1)
    os.dup2(2, 1)
    _out = os.fdopen(protocol_fd, "w", buffering=1, encoding="utf-8")
    signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        spec = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        emit("error", code="bad_spec", message="Invalid job spec.")
        return 2
    if spec.get("token_path"):
        try:
            register_secret(Path(spec["token_path"]).read_text(encoding="utf-8").strip())
        except OSError:
            pass
    op = OPS.get(spec.get("op"))
    if op is None:
        emit("error", code="bad_spec", message="Unknown operation.")
        return 2
    try:
        result = op(spec)
    except JobCancelled:
        emit("cancelled", message="Stopped. Downloaded data is kept in staging so it can resume.")
        return 130
    except JobFailed as exc:
        emit("error", code=exc.code, message=exc.message, **exc.extra)
        return 1
    except LayoutError as exc:
        emit("error", code="unsafe_path", message=redact(str(exc)))
        return 1
    except OSError as exc:
        failure = _classify_os_error(exc, "working")
        emit("error", code=failure.code, message=failure.message)
        return 1
    except Exception as exc:
        from .hub import HubError

        if isinstance(exc, HubError):
            emit("error", code=exc.code, message=exc.message, hint=exc.hint)
            return 1
        sys.stderr.write(redact(traceback.format_exc()))
        emit("error", code="internal", message=redact(f"Unexpected error: {exc.__class__.__name__}: {exc}"))
        return 1
    emit("result", **result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
