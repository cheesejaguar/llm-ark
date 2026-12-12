"""Durable job supervisor: one I/O job at a time, each in its own child process.

Jobs live in SQLite and survive restarts. The supervisor only marks a job succeeded when the
runner reports a published, read-back-verified snapshot (or a verification result); a child
merely exiting 0 is not enough. Storage readiness is re-checked before every job and the
archive writer lock is held while this instance may write.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import __version__, catalog, maintenance
from .db import Database
from .events import Broker
from .hub import token_source
from .layout import read_manifest, safe_child, staging_key, staging_root, validate_repo_id
from .redact import redact
from .settings import Settings
from .storage import ArchiveStatus, WriterLock, inspect_archive, valid_export_dir

log = logging.getLogger("llm_ark.supervisor")

WRITE_KINDS = {"archive", "repair", "export", "purge"}
PHASE_LOG = {
    "downloading": "Downloading files into staging (resumable).",
    "verifying": "Reading every byte back from disk and checking its hashes.",
    "publishing": "Saving: moving the verified snapshot into place in one step.",
    "preparing": "Preparing a repair copy beside the saved one (hard links, no extra space).",
    "copying": "Copying files into a separate folder for verification.",
}


class JobError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, job_id: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.job_id = job_id


class Supervisor:
    def __init__(self, settings: Settings, db: Database, broker: Broker):
        self.settings = settings
        self.db = db
        self.broker = broker
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._current: tuple[int, subprocess.Popen] | None = None
        self._lock = threading.RLock()
        self.writer_lock = WriterLock(settings.archive_dir)
        self._status: ArchiveStatus | None = None
        self._status_at = 0.0
        self.last_reconcile: dict | None = None

    # storage -----------------------------------------------------------------------------------
    def expected_archive_id(self) -> str | None:
        return self.db.get_setting("archive_id")

    def storage(self, refresh: bool = False) -> ArchiveStatus:
        with self._lock:
            if not refresh and self._status is not None and time.time() - self._status_at < 10:
                return self._status
            expected = self.expected_archive_id()
            # Healthy idle heartbeats check identity and access without fsync or mkdir.
            probe = refresh or not self.writer_lock.owns_current_lock()
            status = inspect_archive(
                self.settings.archive_dir,
                expected,
                allow_non_mount=self.settings.allow_non_mount_archive,
                writer_lock=self.writer_lock,
                probe_write=probe,
            )
            if not status.can_write:
                self.writer_lock.release()
            previous = self._status.state if self._status else None
            self._status, self._status_at = status, time.time()
        if previous != status.state:
            self.broker.publish("storage", state=status.state, headline=status.headline)
            if status.state == "ready":
                self.wake()
        return status

    # lifecycle ---------------------------------------------------------------------------------
    def start(self) -> None:
        status = self.storage(refresh=True)
        if status.can_read and self.expected_archive_id():
            try:
                self.last_reconcile = catalog.reconcile(self.db, self.settings.archive_dir, writable=status.can_write)
            except OSError as exc:
                log.warning("reconcile skipped: %s", exc)
            threading.Thread(target=self._backfill_taxonomy, name="llm-ark-taxonomy", daemon=True).start()
        else:
            # Even without storage, a job left 'running' by a crash must not look active forever.
            self._requeue_running()
        self._thread = threading.Thread(target=self._loop, name="llm-ark-supervisor", daemon=True)
        self._thread.start()

    def _backfill_taxonomy(self) -> None:
        try:
            n = catalog.backfill_taxonomy(self.db, self.settings.archive_dir)
            if n:
                log.info("grouped %s model(s) by lab, family and version", n)
                self.broker.publish("library")
        except Exception:  # pragma: no cover - grouping is advisory
            log.exception("taxonomy backfill failed")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        with self._lock:
            current = self._current
        if current:
            self._terminate(current[1])
        if self._thread:
            self._thread.join(timeout=20)
        self.writer_lock.release()

    def wake(self) -> None:
        self._wake.set()

    def _requeue_running(self) -> None:
        now = time.time()
        for job in self.db.query("SELECT id FROM jobs WHERE state = 'running'"):
            self.db.execute("UPDATE jobs SET state='queued', phase=NULL, attempts=attempts+1, updated_at=? WHERE id=?",
                            (now, job["id"]))
            self._log(job["id"], "LLM Ark restarted while this job was running; it will resume.", "warning")

    # queue -------------------------------------------------------------------------------------
    def enqueue(self, kind: str, repo_id: str, *, commit: str | None = None, requested_ref: str | None = None,
                plan: dict | None = None, snapshot_id: int | None = None, extra: dict | None = None) -> dict:
        validate_repo_id(repo_id)
        now = time.time()
        existing = self.db.one(
            "SELECT id FROM jobs WHERE kind = ? AND repo_id = ? AND IFNULL(commit_sha,'') = IFNULL(?, '') "
            "AND state IN ('queued','running')",
            (kind, repo_id, commit),
        )
        if existing:
            return {"job": catalog.job_dict(self.db, existing["id"]), "created": False}
        payload = dict(plan or {})
        if extra:
            payload["extra"] = extra
        try:
            with self.db.tx() as conn:
                cur = conn.execute(
                    "INSERT INTO jobs(kind, repo_id, commit_sha, requested_ref, snapshot_id, state, plan, bytes_total, "
                    "files_total, created_at, updated_at) VALUES (?,?,?,?,?,'queued',?,?,?,?,?)",
                    (kind, repo_id, commit, requested_ref, snapshot_id, json.dumps(payload),
                     payload.get("total_bytes"), payload.get("file_count"), now, now),
                )
                job_id = int(cur.lastrowid)
                if kind in {"archive", "repair"} and commit:
                    owner, name = validate_repo_id(repo_id)
                    conn.execute("UPDATE jobs SET staging_key = ? WHERE id = ?",
                                 (staging_key(kind, owner, name, commit, job_id), job_id))
        except Exception as exc:
            if "UNIQUE" in str(exc):
                again = self.db.one(
                    "SELECT id FROM jobs WHERE kind = ? AND repo_id = ? AND IFNULL(commit_sha,'') = IFNULL(?, '') "
                    "AND state IN ('queued','running')", (kind, repo_id, commit))
                if again:
                    return {"job": catalog.job_dict(self.db, again["id"]), "created": False}
            raise
        self._log(job_id, f"Queued {kind} of {repo_id}" + (f" at {commit[:12]}" if commit else ""))
        if kind in {"archive", "repair"} and not payload.get("local"):
            path, source = token_source(self.settings)
            self._log(job_id, "Using the saved read-only Hugging Face token." if path else
                      "No Hugging Face token configured; using public access.")
        self.broker.publish("job", job_id=job_id, state="queued", repo_id=repo_id, kind=kind)
        self.wake()
        return {"job": catalog.job_dict(self.db, job_id), "created": True}

    def cancel(self, job_id: int) -> dict:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if job is None:
            raise JobError("not_found", "No such job.", 404)
        now = time.time()
        if job["state"] == "queued":
            canceled = self.db.execute(
                "UPDATE jobs SET state='canceled', finished_at=?, updated_at=? WHERE id=? AND state='queued'",
                (now, now, job_id),
            )
            if not canceled.rowcount:
                return self.cancel(job_id)  # the worker claimed it first
            self._log(job_id, "Canceled before it started.")
            self.broker.publish("job", job_id=job_id, state="canceled", repo_id=job["repo_id"])
            return catalog.job_dict(self.db, job_id)
        if job["state"] != "running":
            raise JobError("not_running", "This job is not running.")
        self.db.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE id=?", (now, job_id))
        with self._lock:
            current = self._current
        if current and current[0] == job_id:
            self._terminate(current[1])
        return catalog.job_dict(self.db, job_id)

    def retry(self, job_id: int) -> dict:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if job is None:
            raise JobError("not_found", "No such job.", 404)
        if job["state"] not in {"failed", "canceled"}:
            raise JobError("not_retryable", "Only failed or stopped jobs can be retried.")
        clash = self.db.one(
            "SELECT id FROM jobs WHERE kind = ? AND repo_id = ? AND IFNULL(commit_sha,'') = IFNULL(?, '') "
            "AND state IN ('queued','running') AND id != ?", (job["kind"], job["repo_id"], job["commit_sha"], job_id))
        if clash:
            raise JobError("already_queued", "The same work is already queued.", 409, clash["id"])
        if job["kind"] == "archive" and catalog.snapshot_by_commit(self.db, job["repo_id"], job["commit_sha"] or ""):
            snap = catalog.snapshot_by_commit(self.db, job["repo_id"], job["commit_sha"])
            if snap and snap["state"] == "complete":
                raise JobError("already_saved", "This revision is already saved.")
        now = time.time()
        self.db.execute(
            "UPDATE jobs SET state='queued', phase=NULL, error_code=NULL, error_message=NULL, result=NULL, cancel_requested=0, "
            "attempts=attempts+1, finished_at=NULL, rate_bps=NULL, eta_seconds=NULL, updated_at=? WHERE id=?",
            (now, job_id),
        )
        self._log(job_id, "Retry requested; data already downloaded will be reused.")
        self.broker.publish("job", job_id=job_id, state="queued", repo_id=job["repo_id"])
        self.wake()
        return catalog.job_dict(self.db, job_id)

    def discard_partial(self, job_id: int) -> dict:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if job is None:
            raise JobError("not_found", "No such job.", 404)
        if job["state"] not in {"failed", "canceled"} or not job["staging_key"]:
            raise JobError("not_discardable", "Only a stopped or failed download has partial data to discard.")
        if not self.storage(refresh=True).can_write:
            raise JobError("storage_unavailable", "The archive is not writable right now.")
        root = staging_root(self.settings.archive_dir)
        target = safe_child(root, job["staging_key"])
        freed = 0
        if target.exists():
            from .storage import disk_usage, remove_tree_inside

            freed = disk_usage(target)
            remove_tree_inside(root, target)
        self._log(job_id, f"Discarded partial download ({freed} bytes).")
        self.db.execute("UPDATE jobs SET bytes_done = 0, updated_at = ? WHERE id = ?", (time.time(), job_id))
        return {"freed_bytes": freed}

    # main loop ---------------------------------------------------------------------------------
    def _loop(self) -> None:
        last_backup = last_prune = 0.0
        while not self._stop.is_set():
            self._wake.wait(timeout=5)
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                status = self.storage()
                job = self._next_job(status)
                if job is not None:
                    fresh = self.storage(refresh=True)
                    if fresh.can_write or (job["kind"] == "verify" and fresh.can_read):
                        self._run(job)
                        self._wake.set()
                    continue
                now = time.time()
                if now - last_prune > 24 * 3600:
                    last_prune = now
                    pruned = self.prune_logs()
                    if pruned:
                        log.info("pruned %s job log lines older than %s days", pruned, self.settings.log_retention_days)
                # A missing or read-only share must not use up today's backup.
                if status.can_write and now - last_backup > 24 * 3600:
                    last_backup = now
                    self._backup_catalog()
                maintenance.tick(self, status)
            except Exception:  # pragma: no cover - keep the supervisor alive
                log.exception("supervisor iteration failed")
                time.sleep(2)

    def _backup_catalog(self) -> None:
        from .db import backup_catalog

        try:
            path = backup_catalog(self.db, self.settings.archive_dir, self.settings.catalog_backups_kept)
            log.info("catalog backup written to %s", path)
        except Exception as exc:  # pragma: no cover
            log.warning("catalog backup failed: %s", exc)

    def _next_job(self, status: ArchiveStatus):
        if not self.expected_archive_id():
            return None
        if not status.can_read:
            return None
        # On restart a scheduled job may have been interrupted outside its window.
        # Leave that check queued without holding up manual work.
        blocked = 0
        if not maintenance.allowed(self.db):
            blocked = self.db.get_setting("sweep", {}).get("job", 0)
        return self.db.one(
            "SELECT * FROM jobs WHERE state='queued' AND (? OR kind='verify') AND id!=? ORDER BY id LIMIT 1",
            (status.can_write, blocked),
        )

    def _child_env(self, token_path: Path | None) -> dict:
        runtime = self.settings.runtime_dir
        for sub in ("home", "tmp", "hf-home"):
            (runtime / sub).mkdir(parents=True, exist_ok=True)
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": str(runtime / "home"),
            "TMPDIR": str(runtime / "tmp"),
            "HF_HOME": str(runtime / "hf-home"),
            "HF_ENDPOINT": self.settings.hf_endpoint,
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "HF_HUB_ENABLE_HF_TRANSFER": "0",
            "DO_NOT_TRACK": "1",
            "TQDM_DISABLE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        }
        if token_path is not None:
            env["HF_TOKEN_PATH"] = str(token_path)
        else:
            env["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"  # noqa: S105 - a flag, not a secret
        return env

    def _spec(self, job) -> dict:
        plan = json.loads(job["plan"] or "{}")
        online = job["kind"] in {"archive", "repair"} and not plan.get("local")
        token_path, _ = token_source(self.settings) if online else (None, None)
        spec = {
            "op": job["kind"],
            "job_id": job["id"],
            "archive_dir": str(self.settings.archive_dir),
            "archive_id": self.expected_archive_id(),
            "repo_id": job["repo_id"],
            "commit": job["commit_sha"],
            "requested_ref": job["requested_ref"],
            "staging_key": job["staging_key"],
            "hub_endpoint": self.settings.hf_endpoint,
            "token_path": str(token_path) if token_path else None,
            "stall_timeout": self.settings.stall_timeout_seconds,
            "hdd_sequential": self.settings.hdd_sequential_writes,
            "app_version": __version__,
            "faults": os.environ.get("LLM_ARK_FAULTS") if self.settings.enable_faults else None,
        }
        extra = plan.pop("extra", {}) if isinstance(plan, dict) else {}
        if job["kind"] == "archive":
            spec["plan"] = plan
            if plan.get("import_sources"):
                from .collections_local import available

                if not available(self.settings):
                    raise JobError("missing_import", "Reconnect the read-only collection and retry.")
                spec["import_dir"] = str(self.settings.import_dir)
        else:
            snap = self.db.one("SELECT rel_path, verify_details FROM snapshots WHERE id = ? AND state='complete'",
                               (job["snapshot_id"],))
            if snap is None:
                raise JobError("snapshot_gone", "The snapshot for this job no longer exists in the catalog.")
            spec["snapshot_rel"] = snap["rel_path"]
            if job["kind"] == "verify":
                spec["record"] = self.writer_lock.owns_current_lock()
            if job["kind"] == "repair":
                details = json.loads(snap["verify_details"] or "{}")
                spec["problem_paths"] = [p["path"] for p in details.get("problems", [])]
                spec["quarantine_name"] = f"repair-replaced-j{job['id']}"
            if job["kind"] == "export":
                if not valid_export_dir(self.settings):
                    raise JobError("export_disabled", "No export folder is configured.")
                spec["export_dir"] = str(self.settings.export_dir)
                spec["allow_non_mount"] = self.settings.allow_non_mount_archive
        spec.update(extra or {})
        return spec, token_path

    def _run(self, job) -> None:
        job_id = job["id"]
        now = time.time()
        claimed = self.db.execute(
            "UPDATE jobs SET state='running', phase='starting', started_at=COALESCE(started_at, ?), updated_at=?, "
            "cancel_requested=0 WHERE id=? AND state='queued'",
            (now, now, job_id),
        )
        if not claimed.rowcount:
            return
        try:
            spec, token_path = self._spec(job)
        except JobError as exc:
            self._finish(job_id, "failed", code=exc.code, message=exc.message)
            return
        self.broker.publish("job", job_id=job_id, state="running", repo_id=job["repo_id"], kind=job["kind"])
        argv = [self.settings.worker_python, "-I", "-m", "llm_ark.runner"]
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self._child_env(token_path),
                cwd=str(self.settings.runtime_dir),
                start_new_session=True,
                close_fds=True,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            self._finish(job_id, "failed", code="spawn_failed", message=f"Could not start the worker: {exc.strerror}")
            return
        with self._lock:
            self._current = (job_id, proc)
        if self._stop.is_set() or self.db.one("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,))[0]:
            self._terminate(proc)
        stderr_lines: list[str] = []
        stderr_thread = threading.Thread(target=self._drain_stderr, args=(proc, job_id, stderr_lines), daemon=True)
        stderr_thread.start()
        try:
            proc.stdin.write(json.dumps(spec))
            proc.stdin.close()
        except BrokenPipeError:
            pass
        outcome: dict | None = None
        meter = RateMeter()
        last_write = 0.0
        for raw in proc.stdout:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                self._log(job_id, redact(raw.strip())[:500], "debug")
                continue
            kind = msg.get("type")
            if kind == "phase":
                updates = {"phase": msg["phase"], "rate_bps": None, "eta_seconds": None}
                if msg.get("bytes_total") is not None:
                    updates["bytes_total"] = msg["bytes_total"]
                if msg.get("files_total") is not None:
                    updates["files_total"] = msg["files_total"]
                meter.reset()
                if msg["phase"] in {"verifying", "copying"}:
                    updates["bytes_done"] = 0
                    updates["files_done"] = 0
                self._update(job_id, **updates)
                self._log(job_id, PHASE_LOG.get(msg["phase"], f"Phase: {msg['phase']}"))
                self.broker.publish("job", job_id=job_id, state="running", phase=msg["phase"], repo_id=job["repo_id"])
            elif kind == "progress":
                rate, eta = meter.sample(msg.get("bytes_done", 0), msg.get("bytes_total") or job["bytes_total"])
                if time.monotonic() - last_write > 1.0:
                    last_write = time.monotonic()
                    self._update(job_id, bytes_done=msg.get("bytes_done", 0), files_done=msg.get("files_done", 0),
                                 rate_bps=rate, eta_seconds=eta)
                self.broker.publish("progress", job_id=job_id, repo_id=job["repo_id"], phase=msg.get("phase"),
                                    bytes_done=msg.get("bytes_done", 0),
                                    bytes_total=msg.get("bytes_total") or job["bytes_total"],
                                    files_done=msg.get("files_done", 0), active=msg.get("active", []),
                                    rate_bps=rate, eta_seconds=eta)
            elif kind == "log":
                self._log(job_id, msg.get("message", ""), msg.get("level", "info"))
            elif kind in {"result", "error", "cancelled"}:
                outcome = msg
        proc.wait()
        stderr_thread.join(timeout=5)
        with self._lock:
            self._current = None
        cancel_requested = bool(self.db.one("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,))["cancel_requested"])
        if self._stop.is_set() and not cancel_requested and (outcome is None or outcome["type"] == "cancelled"):
            self.db.execute("UPDATE jobs SET state='queued', phase=NULL, attempts=attempts+1, updated_at=? WHERE id=?",
                            (time.time(), job_id))
            self._log(job_id, "Paused for shutdown. This job will resume on restart.")
            return
        if outcome is None or outcome["type"] == "cancelled":
            # Reconcile before exposing a terminal state to pollers or allowing Retry.
            if self._after_crash(job):
                return
        if outcome is None:
            if cancel_requested:
                self._finish(job_id, "canceled", message="Stopped. Downloaded data is kept in staging so it can resume.")
            else:
                tail = redact(" | ".join(stderr_lines[-3:]))[:400]
                self._finish(job_id, "failed", code="worker_crashed",
                             message=f"The worker stopped unexpectedly (exit {proc.returncode}). Nothing was published "
                             f"unless the library shows it. {tail}".strip())
            return
        if outcome["type"] == "cancelled":
            self._finish(job_id, "canceled", message=outcome.get("message"))
            return
        if outcome["type"] == "error":
            details = outcome.get("details")
            message = outcome.get("message", "Failed.")
            if outcome.get("hint"):
                message = f"{message} {outcome['hint']}"
            if job["kind"] == "verify" and outcome.get("code") in {"unsafe_path", "manifest_mismatch", "invalid_metadata"}:
                self.db.execute(
                    "UPDATE snapshots SET verify_origin=NULL, verify_result=NULL, verified_at=NULL, verify_details=NULL, "
                    "verify_ok=NULL, verify_missing=NULL, verify_damaged=NULL WHERE id=?", (job["snapshot_id"],),
                )
            self._finish(job_id, "failed", code=outcome.get("code"), message=message,
                         result={"details": details} if details else None)
            return
        try:
            self._apply_result(job, outcome)
        except Exception as exc:
            log.exception("could not record job result")
            self._finish(job_id, "failed", code="record_failed", message=redact(f"Finished, but recording failed: {exc}"))
            return
        self._finish(job_id, "succeeded", result=outcome)

    def _after_crash(self, job) -> bool:
        if job["kind"] not in {"archive", "repair"}:
            return False
        try:
            if not self.storage(refresh=True).can_write:
                return False
            # No I/O across unrelated snapshots for an interrupted transfer.
            archive = self.settings.archive_dir
            if job["kind"] == "archive":
                rel = f"snapshots/{job['repo_id']}/{job['commit_sha']}"
                if not safe_child(archive, rel).is_dir():
                    return False
            elif not (staging_root(archive) / f"{job['staging_key']}.swap.json").exists():
                return False
            catalog.reconcile(self.db, archive, interrupted_id=job["id"])
            result = self.db.one("SELECT state FROM jobs WHERE id=?", (job["id"],))
            if result["state"] != "running":
                self.broker.publish("job", job_id=job["id"], state=result["state"], repo_id=job["repo_id"])
                self.broker.publish("library")
                return True
        except (OSError, ValueError) as exc:
            log.warning("Could not reconcile interrupted job %s: %s", job["id"], exc)
        return False

    def _apply_result(self, job, outcome: dict) -> None:
        archive = self.settings.archive_dir
        now = time.time()
        if job["kind"] == "archive":
            if not outcome.get("published"):
                raise JobError("not_published", "The worker did not publish a snapshot.")
            snapshot_dir = safe_child(archive, outcome["snapshot_rel"])
            manifest = read_manifest(snapshot_dir, repo_id=job["repo_id"], commit=job["commit_sha"],
                                     archive_id=self.expected_archive_id())
            plan = json.loads(job["plan"] or "{}")
            snap_id = catalog.record_snapshot(self.db, manifest, outcome["snapshot_rel"], origin="local",
                                              verify_summary=outcome.get("verify"), job_id=job["id"])
            catalog.upsert_model(self.db, job["repo_id"], license=plan.get("license"), gated=plan.get("gated", False),
                                 private=plan.get("private", False), tags=_tags_from_plan(plan))
            if catalog.taxonomy_from_disk(self.db, archive, job["repo_id"], plan_tags=plan.get("tags")) is None:
                catalog.taxonomy_from_plan(self.db, job["repo_id"], plan)
            self.db.execute("UPDATE jobs SET snapshot_id = ? WHERE id = ?", (snap_id, job["id"]))
        elif job["kind"] in {"verify", "repair"}:
            summary = outcome["verify"]
            catalog.apply_verification(self.db, job["snapshot_id"], summary, now,
                                       "full-rehash" if job["kind"] == "verify" else "full-rehash after repair")
            if job["kind"] == "repair":
                snap = self.db.one("SELECT * FROM snapshots WHERE id = ?", (job["snapshot_id"],))
                self.db.execute(
                    "INSERT INTO quarantine(snapshot_id, repo_id, commit_sha, reason, original_rel_path, "
                    "quarantine_rel_path, bytes, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (job["snapshot_id"], job["repo_id"], snap["commit_sha"], "replaced by repair", snap["rel_path"],
                     f".llm-ark/quarantine/{outcome['replaced_rel']}", 0, now),
                )
        self.broker.publish("library", repo_id=job["repo_id"])

    def _finish(self, job_id: int, state: str, *, code: str | None = None, message: str | None = None,
                result: dict | None = None) -> None:
        now = time.time()
        self.db.execute(
            "UPDATE jobs SET state=?, phase=?, error_code=?, error_message=?, result=?, finished_at=?, updated_at=?, "
            "rate_bps=NULL, eta_seconds=NULL, "
            "bytes_done=CASE WHEN ?='succeeded' THEN COALESCE(bytes_total,bytes_done) ELSE bytes_done END, "
            "files_done=CASE WHEN ?='succeeded' THEN COALESCE(files_total,files_done) ELSE files_done END WHERE id=?",
            (state, "done" if state == "succeeded" else None, code, message,
             json.dumps(result) if result is not None else None, now, now, state, state, job_id),
        )
        level = "info" if state == "succeeded" else ("warning" if state == "canceled" else "error")
        self._log(job_id, {"succeeded": "Finished.", "canceled": message or "Stopped."}.get(state, message or "Failed."),
                  level)
        job = self.db.one("SELECT repo_id, kind FROM jobs WHERE id=?", (job_id,))
        self.broker.publish("job", job_id=job_id, state=state, repo_id=job["repo_id"], kind=job["kind"],
                            error_code=code)
        self.broker.publish("library", repo_id=job["repo_id"])
        if job["kind"] == "verify" and (state == "failed" or (result or {}).get("verify", {}).get("ok") is False):
            maintenance.notify(self.db, self.settings, f"Integrity check needs attention for {job['repo_id']} (job {job_id}).")

    def _update(self, job_id: int, **fields) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)  # keys are internal column names, never user input
        sql = f"UPDATE jobs SET {cols}, updated_at = ? WHERE id = ?"  # noqa: S608 - internal column names only
        self.db.execute(sql, (*fields.values(), time.time(), job_id))

    def _log(self, job_id: int, message: str, level: str = "info") -> None:
        message = redact(message)[:2000]
        self.db.execute("INSERT INTO job_log(job_id, ts, level, message) VALUES (?, ?, ?, ?)",
                        (job_id, time.time(), level, message))
        keep = self.settings.job_log_lines
        self.db.execute(
            "DELETE FROM job_log WHERE job_id = ? AND id <= (SELECT id FROM job_log WHERE job_id = ? "
            "ORDER BY id DESC LIMIT 1 OFFSET ?)",
            (job_id, job_id, keep),
        )

    def _drain_stderr(self, proc: subprocess.Popen, job_id: int, sink: list[str]) -> None:
        for line in proc.stderr:
            line = redact(line.rstrip())
            if not line:
                continue
            sink.append(line)
            del sink[:-50]
            if any(noise in line for noise in ("it/s]", "B/s]", "%|")):
                continue
            if "no Hugging Face token found" in line:
                continue  # upstream CLI advice; LLM Ark logs its own access mode

            self._log(job_id, line[:500], "debug")

    def _terminate(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def prune_logs(self) -> int:
        cutoff = time.time() - self.settings.log_retention_days * 86400
        cur = self.db.execute(
            "DELETE FROM job_log WHERE job_id IN (SELECT id FROM jobs WHERE finished_at IS NOT NULL AND finished_at < ?)",
            (cutoff,),
        )
        return cur.rowcount


def _tags_from_plan(plan: dict) -> list[str] | None:
    tags = plan.get("tags")
    if not tags:
        return None
    keep = []
    for t in tags:
        if ":" in t or t in {"region:us", "endpoints_compatible", "autotrain_compatible"}:
            continue
        keep.append(t)
    return keep[:12]


class RateMeter:
    """Exponential moving average of bytes/second; ETA only once the rate is stable."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.last_t = None
        self.last_b = None
        self.rate = None
        self.samples = 0

    def sample(self, done: int, total: int | None) -> tuple[float | None, float | None]:
        now = time.monotonic()
        if self.last_t is not None and now > self.last_t:
            instant = max(0, done - self.last_b) / (now - self.last_t)
            # Hub HTTP writes land in 10 MB chunks, so smooth hard over ~15 samples.
            self.rate = instant if self.rate is None else 0.9 * self.rate + 0.1 * instant
            self.samples += 1
        self.last_t, self.last_b = now, done
        eta = None
        if self.rate and self.rate > 1024 and self.samples >= 5 and total:
            eta = max(0.0, (total - done) / self.rate)
        return (self.rate if self.samples >= 2 else None), eta
