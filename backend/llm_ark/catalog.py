"""Catalog operations: models, snapshots, library view, rebuild-from-disk and reconciliation."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from .db import Database
from .layout import (
    LayoutError,
    SnapshotManifest,
    open_regular,
    parse_iso,
    read_json,
    read_manifest,
    safe_child,
    validate_repo_id,
)

log = logging.getLogger("llm_ark.catalog")

ACTIVE_JOB_STATES = ("queued", "running")


def upsert_model(db: Database, repo_id: str, *, license: str | None = None, gated: bool = False,
                 private: bool = False, tags: list[str] | None = None) -> int:
    owner, name = validate_repo_id(repo_id)
    row = db.one("SELECT id FROM models WHERE repo_id = ?", (repo_id,))
    if row:
        db.execute(
            "UPDATE models SET license = COALESCE(?, license), gated = MAX(gated, ?), private = MAX(private, ?), "
            "tags = CASE WHEN ? IS NULL THEN tags ELSE ? END WHERE id = ?",
            (license, int(gated), int(private), None if tags is None else 1, json.dumps(tags or []), row["id"]),
        )
        return int(row["id"])
    cur = db.execute(
        "INSERT INTO models(repo_id, owner, name, license, gated, private, tags, added_at) VALUES (?,?,?,?,?,?,?,?)",
        (repo_id, owner, name, license, int(gated), int(private), json.dumps(tags or []), time.time()),
    )
    return int(cur.lastrowid)


def record_snapshot(db: Database, manifest: SnapshotManifest, rel_path: str, *, origin: str,
                    verify_summary: dict | None = None, job_id: int | None = None) -> int:
    model_id = upsert_model(db, manifest.repo_id, license=manifest.license, gated=manifest.gated,
                            private=manifest.private)
    verified_at = parse_iso(manifest.verified_at)
    result = None
    ok = missing = damaged = None
    if verify_summary:
        ok, missing, damaged = verify_summary["verified"], verify_summary["missing"], verify_summary["damaged"]
        result = "intact" if verify_summary["ok"] else ("missing" if missing and not damaged else "damaged")
    elif origin == "local":
        result = "intact"
        ok, missing, damaged = len(manifest.files), 0, 0
    row = db.one("SELECT id FROM snapshots WHERE model_id = ? AND commit_sha = ?", (model_id, manifest.resolved_commit))
    values = (
        manifest.requested_revision, "complete", rel_path, manifest.total_bytes, len(manifest.files), manifest.license,
        parse_iso(manifest.published_at) or time.time(), parse_iso(manifest.resolved_at), verified_at,
        manifest.verify_method, origin, result, ok, missing, damaged, job_id,
    )
    if row:
        db.execute(
            "UPDATE snapshots SET requested_ref=?, state=?, rel_path=?, bytes=?, file_count=?, license=?, published_at=?, "
            "resolved_at=?, verified_at=?, verify_method=?, verify_origin=?, verify_result=?, verify_ok=?, "
            "verify_missing=?, verify_damaged=?, verify_details=NULL, job_id=COALESCE(?, job_id) WHERE id = ?",
            (*values, row["id"]),
        )
        return int(row["id"])
    cur = db.execute(
        "INSERT INTO snapshots(model_id, commit_sha, requested_ref, state, rel_path, bytes, file_count, license, "
        "published_at, resolved_at, verified_at, verify_method, verify_origin, verify_result, verify_ok, verify_missing, "
        "verify_damaged, job_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (model_id, manifest.resolved_commit, *values),
    )
    return int(cur.lastrowid)


def apply_verification(db: Database, snapshot_id: int, summary: dict, verified_at: float, method: str) -> None:
    result = "intact" if summary["ok"] else ("missing" if summary["missing"] and not summary["damaged"] else "damaged")
    details = json.dumps({"problems": summary.get("problems", []), "notes": summary.get("notes", []),
                          "files": summary.get("files", [])})
    db.execute(
        "UPDATE snapshots SET verified_at=?, verify_method=?, verify_origin='local', verify_result=?, verify_ok=?, "
        "verify_missing=?, verify_damaged=?, verify_details=? WHERE id = ?",
        (verified_at, method, result, summary["verified"], summary["missing"], summary["damaged"], details, snapshot_id),
    )


def _job_row(row) -> dict:
    data = dict(row)
    for key in ("plan", "result"):
        if data.get(key):
            try:
                data[key] = json.loads(data[key])
            except json.JSONDecodeError:
                pass
    if isinstance(data.get("plan"), dict):
        plan = data["plan"]
        data["plan"] = {k: plan.get(k) for k in ("license", "total_bytes", "file_count", "largest_file", "gated",
                                                 "private", "requested_ref", "resolved_commit", "weights")}
    return data


def job_dict(db: Database, job_id: int) -> dict | None:
    row = db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    return _job_row(row) if row else None


def list_jobs(db: Database, limit: int = 200) -> list[dict]:
    rows = db.query(
        "SELECT * FROM jobs ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
        "COALESCE(finished_at, created_at) DESC LIMIT ?",
        (limit,),
    )
    return [_job_row(r) for r in rows]


def library(db: Database) -> list[dict]:
    models = db.query("SELECT * FROM models ORDER BY repo_id COLLATE NOCASE")
    # The overview never needs per-file plans, results, or historical verification details.
    snaps = db.query(
        "SELECT model_id, state, commit_sha, requested_ref, bytes, verified_at, verify_origin, verify_result, "
        "verify_missing, verify_damaged FROM snapshots WHERE state IN ('complete', 'missing_on_disk') "
        "ORDER BY published_at, id"
    )
    jobs = db.query(
        "SELECT id, repo_id, state, kind, bytes_done, bytes_total, phase, rate_bps, eta_seconds, error_code, error_message "
        "FROM jobs WHERE state IN ('queued','running') OR id IN "
        "(SELECT MAX(id) FROM jobs WHERE kind='archive' GROUP BY repo_id) ORDER BY id"
    )
    by_model: dict[int, list] = {}
    for s in snaps:
        by_model.setdefault(s["model_id"], []).append(s)
    jobs_by_repo: dict[str, list] = {}
    for j in jobs:
        jobs_by_repo.setdefault(j["repo_id"], []).append(j)
    out = []
    for m in models:
        snapshots = by_model.get(m["id"], [])
        repo_jobs = jobs_by_repo.get(m["repo_id"], [])
        active = next((j for j in repo_jobs if j["state"] in ACTIVE_JOB_STATES), None)
        last_archive = next((j for j in reversed(repo_jobs) if j["kind"] == "archive"), None)
        out.append(model_summary(m, snapshots, active, last_archive))
    return out


def model_summary(m, snapshots, active, last_archive) -> dict:
    complete = [s for s in snapshots if s["state"] == "complete"]
    latest = complete[-1] if complete else None
    verified_times = [s["verified_at"] for s in complete if s["verified_at"] and s["verify_origin"] == "local"]
    problems = [s for s in snapshots if s["state"] == "missing_on_disk"
                or (s["verify_origin"] == "local" and s["verify_result"] in ("missing", "damaged"))]
    status = "intact"
    detail = None
    if active:
        status = {"verify": "verifying", "repair": "repairing", "export": "exporting"}.get(active["kind"], "downloading")
        if active["state"] == "queued":
            status = "queued" if active["kind"] == "archive" else status
    elif problems:
        p = problems[0]
        if p["state"] == "missing_on_disk":
            status, detail = "missing", "Snapshot folder missing"
        else:
            status = "damaged" if p["verify_result"] == "damaged" else "missing"
            missing, damaged = p["verify_missing"] or 0, p["verify_damaged"] or 0
            if missing and damaged:
                detail = f"{damaged} damaged, {missing} missing"
            elif damaged:
                detail = f"{damaged} file{'s' if damaged != 1 else ''} damaged"
            else:
                detail = f"{missing} file{'s' if missing != 1 else ''} missing"
    elif not complete:
        status = "failed" if last_archive and last_archive["state"] == "failed" else (
            "canceled" if last_archive and last_archive["state"] == "canceled" else "empty")
    elif any(s["verify_origin"] != "local" or not s["verified_at"] for s in complete):
        status = "unverified"
    elif m["upstream_state"] == "gone":
        status = "intact_upstream_gone"
    progress = None
    if active and active["bytes_total"]:
        progress = {"bytes_done": active["bytes_done"], "bytes_total": active["bytes_total"], "phase": active["phase"],
                    "state": active["state"], "job_id": active["id"], "rate_bps": active["rate_bps"],
                    "eta_seconds": active["eta_seconds"]}
    elif active:
        progress = {"state": active["state"], "phase": active["phase"], "job_id": active["id"]}
    return {
        "repo_id": m["repo_id"],
        "local_only": bool(latest and latest["requested_ref"] == ":local:"),
        "owner": m["owner"],
        "name": m["name"],
        "tags": json.loads(m["tags"] or "[]"),
        "license": m["license"],
        "gated": bool(m["gated"]),
        "revisions": len(complete),
        "bytes": sum(s["bytes"] for s in complete) or (last_archive["bytes_total"] if last_archive and not complete
                                                       else 0) or 0,
        "status": status,
        "status_detail": detail,
        "last_verified_at": max(verified_times) if verified_times else None,
        "latest_commit": latest["commit_sha"] if latest else None,
        "added_at": m["added_at"],
        "upstream_state": m["upstream_state"],
        "upstream_checked_at": m["upstream_checked_at"],
        "progress": progress,
        "last_error": ({"code": last_archive["error_code"], "message": last_archive["error_message"],
                        "job_id": last_archive["id"]}
                       if last_archive and last_archive["state"] == "failed" and not complete else None),
        "taxonomy": taxonomy_of(m),
        "grouping_overridden": bool(m["taxonomy_override"]),
    }


def model_detail(db: Database, repo_id: str) -> dict | None:
    m = db.one("SELECT * FROM models WHERE repo_id = ?", (repo_id,))
    if m is None:
        return None
    snaps = db.query("SELECT * FROM snapshots WHERE model_id = ? ORDER BY published_at, id", (m["id"],))
    jobs = db.query("SELECT * FROM jobs WHERE repo_id = ? ORDER BY id DESC LIMIT 20", (repo_id,))
    active = db.one("SELECT * FROM jobs WHERE repo_id=? AND state IN ('queued','running') ORDER BY id LIMIT 1",
                    (repo_id,))
    last_archive = db.one("SELECT * FROM jobs WHERE repo_id=? AND kind='archive' ORDER BY id DESC LIMIT 1", (repo_id,))
    summary = model_summary(m, [s for s in snaps if s["state"] in ("complete", "missing_on_disk")], active, last_archive)
    snapshots = []
    for s in snaps:
        if s["state"] not in ("complete", "missing_on_disk"):
            continue
        details = json.loads(s["verify_details"]) if s["verify_details"] else {}
        snapshots.append({
            "local_only": s["requested_ref"] == ":local:",
            "id": s["id"], "commit": s["commit_sha"], "requested_ref": s["requested_ref"], "state": s["state"],
            "rel_path": s["rel_path"], "bytes": s["bytes"], "files": s["file_count"], "license": s["license"],
            "published_at": s["published_at"], "resolved_at": s["resolved_at"], "verified_at": s["verified_at"],
            "verify_method": s["verify_method"], "verify_origin": s["verify_origin"], "verify_result": s["verify_result"],
            "verify_counts": {"verified": s["verify_ok"], "missing": s["verify_missing"], "damaged": s["verify_damaged"]},
            "problems": details.get("problems", []), "notes": details.get("notes", []),
        })
    quarantined = db.query(
        "SELECT * FROM quarantine WHERE repo_id = ? AND restored_at IS NULL AND purged_at IS NULL ORDER BY id DESC",
        (repo_id,),
    )
    release = summary["taxonomy"]["release_id"]
    siblings = []
    for other in db.query(
        "SELECT m.repo_id, m.taxonomy, COUNT(s.id) AS revisions, COALESCE(SUM(s.bytes), 0) AS bytes "
        "FROM models m JOIN snapshots s ON s.model_id=m.id AND s.state='complete' "
        "WHERE m.repo_id != ? AND (m.taxonomy IS NULL OR json_extract(m.taxonomy, '$.release_id') = ?) "
        "GROUP BY m.id", (repo_id, release),
    ):
        t = taxonomy_of(other)
        if t["release_id"] == release:
            siblings.append({"repo_id": other["repo_id"], "quant_kind": t["quant_kind"], "quant_levels": t["quant_levels"],
                             "revisions": other["revisions"], "bytes": other["bytes"]})
    return {
        **summary,
        "siblings": siblings,
        "snapshots": list(reversed(snapshots)),
        "jobs": [_job_row(j) for j in jobs],
        "quarantined": [dict(q) for q in quarantined],
        "upstream": {"state": m["upstream_state"], "checked_at": m["upstream_checked_at"],
                     "commit": m["upstream_commit"], "message": m["upstream_message"]},
    }


def snapshot_by_commit(db: Database, repo_id: str, commit: str):
    return db.one(
        "SELECT s.*, m.repo_id FROM snapshots s JOIN models m ON m.id = s.model_id "
        "WHERE m.repo_id = ? AND s.commit_sha = ?",
        (repo_id, commit),
    )


def iter_manifests(archive: Path, archive_id: str | None = None):
    root = safe_child(archive, "snapshots")
    if not root.is_dir():
        return
    for owner_dir in sorted(root.iterdir()):
        if owner_dir.is_symlink() or not owner_dir.is_dir():
            continue
        for repo_dir in sorted(owner_dir.iterdir()):
            if repo_dir.is_symlink() or not repo_dir.is_dir():
                continue
            for commit_dir in sorted(repo_dir.iterdir()):
                if commit_dir.is_symlink() or not commit_dir.is_dir():
                    continue
                rel = f"snapshots/{owner_dir.name}/{repo_dir.name}/{commit_dir.name}"
                try:
                    manifest = read_manifest(commit_dir, archive_id=archive_id)
                except LayoutError as exc:
                    yield rel, None, str(exc)
                    continue
                if f"snapshots/{manifest.repo_id}/{manifest.resolved_commit}" != rel:
                    yield rel, None, "manifest does not match its folder"
                    continue
                yield rel, manifest, None


def last_recorded_verification(archive: Path, repo_id: str, commit: str) -> dict | None:
    owner, name = validate_repo_id(repo_id)
    last = None
    try:
        path = safe_child(archive, f".llm-ark/verifications/{owner}--{name}.jsonl")
        with open_regular(path) as handle:
            while line := handle.readline(65537):
                if len(line) > 65536:
                    break
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if (isinstance(record, dict) and record.get("commit") == commit and record.get("repo_id") == repo_id
                        and isinstance(record.get("method"), str) and parse_iso(record.get("at"))
                        and all(type(record.get(k)) is int and 0 <= record[k] < 2**63
                                for k in ("missing", "damaged", "verified"))):
                    last = record
    except (OSError, LayoutError):
        return None
    return last


def rebuild_from_disk(db: Database, archive: Path, *, local_archive_id: str | None) -> dict:
    """Import every published snapshot's manifest. Never rehashes; marks imports as 'recorded'."""
    imported, skipped, errors = 0, 0, []
    for rel, manifest, error in iter_manifests(archive, local_archive_id):
        if manifest is None:
            errors.append({"path": rel, "error": error})
            continue
        existing = snapshot_by_commit(db, manifest.repo_id, manifest.resolved_commit)
        if existing and existing["state"] == "complete":
            skipped += 1
            continue
        record = last_recorded_verification(archive, manifest.repo_id, manifest.resolved_commit)
        snapshot_id = record_snapshot(db, manifest, rel, origin="recorded")
        if record and sum(record[k] for k in ("verified", "missing", "damaged")) == len(manifest.files):
            result = "intact" if not record.get("missing") and not record.get("damaged") else "damaged"
            db.execute(
                "UPDATE snapshots SET verified_at = ?, verify_method = ?, verify_result = ?, verify_ok = ?, "
                "verify_missing = ?, verify_damaged = ? WHERE id = ?",
                (parse_iso(record.get("at")), record.get("method"), result, record.get("verified"),
                 record.get("missing"), record.get("damaged"), snapshot_id),
            )
        imported += 1
    return {"imported": imported, "already_known": skipped, "errors": errors}


def reconcile(db: Database, archive: Path, *, writable: bool = True, interrupted_id: int | None = None) -> dict:
    """Bring the catalog in line with disk after a restart or crash. Never deletes payload."""
    report: dict = {"requeued": [], "published_after_crash": [], "missing_on_disk": [], "orphan_staging": [],
                    "swaps_finished": [], "swaps_rolled_back": []}
    now = time.time()
    for job in db.query("SELECT id FROM jobs WHERE state = 'running'"):
        if job["id"] == interrupted_id:
            continue
        db.execute(
            "UPDATE jobs SET state = 'queued', phase = NULL, attempts = attempts + 1, updated_at = ? WHERE id = ?",
            (now, job["id"]),
        )
        db.execute("INSERT INTO job_log(job_id, ts, level, message) VALUES (?, ?, 'warning', ?)",
                   (job["id"], now, "LLM Ark restarted while this job was running; it will resume."))
        report["requeued"].append(job["id"])
    # A repair journal lives on shared storage. Derive both destinations from the local job.
    archive_id = db.get_setting("archive_id")
    sroot = safe_child(archive, ".llm-ark/staging")
    if writable and sroot.is_dir():
        for journal in sorted(sroot.glob("*.swap.json")):
            key = journal.name.removesuffix(".swap.json")
            job = db.one("SELECT * FROM jobs WHERE kind='repair' AND staging_key=? AND state IN ('queued','failed','running')",
                         (key,))
            if not job or (interrupted_id is not None and job["id"] != interrupted_id):
                continue
            rel = f"snapshots/{job['repo_id']}/{job['commit_sha']}"
            old_rel = f"repair-replaced-j{job['id']}/{job['commit_sha']}"
            try:
                data = read_json(journal)
                if (data.get("snapshot_rel"), data.get("staging_key"), data.get("replaced_rel")) != (rel, key, old_rel):
                    continue
                snap = safe_child(archive, rel)
                staged = safe_child(sroot, key)
                replaced = safe_child(archive, f".llm-ark/quarantine/{old_rel}")
                if not snap.exists() and replaced.is_dir():
                    source = staged if staged.is_dir() else replaced
                    read_manifest(source, repo_id=job["repo_id"], commit=job["commit_sha"], archive_id=archive_id)
                    os.rename(source, snap)
                    report["swaps_finished" if source == staged else "swaps_rolled_back"].append(rel)
                if snap.is_dir() and replaced.is_dir() and not staged.exists():
                    read_manifest(snap, repo_id=job["repo_id"], commit=job["commit_sha"], archive_id=archive_id)
                    with db.tx() as conn:
                        conn.execute("UPDATE snapshots SET verify_origin='recorded', verify_result=NULL, "
                                     "verified_at=NULL, verify_details=NULL, verify_missing=NULL, verify_damaged=NULL, "
                                     "verify_ok=NULL WHERE id=?", (job["snapshot_id"],))
                        conn.execute("INSERT INTO quarantine(snapshot_id, repo_id, commit_sha, reason, original_rel_path, "
                                     "quarantine_rel_path, bytes, created_at) VALUES (?,?,?,?,?,?,?,?)",
                                     (job["snapshot_id"], job["repo_id"], job["commit_sha"], "replaced by repair",
                                      rel, f".llm-ark/quarantine/{old_rel}", 0, now))
                        conn.execute("UPDATE jobs SET state='failed', phase=NULL, error_code='repair_interrupted', "
                                     "error_message='Recovered the repair after an interruption. Verify offline again.', "
                                     "finished_at=?, updated_at=? WHERE id=?", (now, now, job["id"]))
                journal.unlink(missing_ok=True)
            except (OSError, LayoutError):
                continue
    if interrupted_id is not None:
        target = db.one("SELECT repo_id, commit_sha FROM jobs WHERE id=? AND kind='archive'", (interrupted_id,))
        if not target:
            return report
        rel = f"snapshots/{target['repo_id']}/{target['commit_sha']}"
        manifest = read_manifest(safe_child(archive, rel), repo_id=target["repo_id"],
                                 commit=target["commit_sha"], archive_id=archive_id)
        candidates = [(rel, manifest, None)]
    else:
        candidates = iter_manifests(archive, archive_id)
    known = {(r["repo_id"], r["commit_sha"]): r for r in db.query(
        "SELECT s.id, s.state, s.rel_path, s.commit_sha, m.repo_id FROM snapshots s JOIN models m ON m.id = s.model_id"
    )}
    on_disk = set()
    for rel, manifest, _error in candidates:
        if manifest is None:
            continue
        key = (manifest.repo_id, manifest.resolved_commit)
        on_disk.add(key)
        if key in known and known[key]["state"] == "complete":
            continue
        job = None
        if manifest.job_id and key not in known and interrupted_id in (None, manifest.job_id):
            job = db.one("SELECT * FROM jobs WHERE id = ? AND repo_id = ? AND commit_sha = ? AND kind='archive' "
                         "AND (state='running' OR (state='queued' AND started_at IS NOT NULL) OR error_code='worker_crashed')",
                         (manifest.job_id, manifest.repo_id, manifest.resolved_commit))
        if job:
            from .hub import plan_digest

            confirmed = json.loads(job["plan"] or "{}").get("files", [])
            if not confirmed or plan_digest(confirmed) != plan_digest([vars(f) for f in manifest.files]):
                job = None
        origin = "local" if job else "recorded"
        snap_id = record_snapshot(db, manifest, rel, origin=origin, job_id=job["id"] if job else None)
        if job:
            db.execute(
                "UPDATE jobs SET state='succeeded', phase='done', finished_at=?, updated_at=?, error_code=NULL, "
                "error_message=NULL, snapshot_id=?, bytes_done=bytes_total, files_done=files_total WHERE id = ?",
                (now, now, snap_id, job["id"]),
            )
            db.execute("INSERT INTO job_log(job_id, ts, level, message) VALUES (?, ?, 'info', ?)",
                       (job["id"], now, "Found this revision published on disk after a restart; recorded it."))
        report["published_after_crash"].append(rel)
    if interrupted_id is not None:
        return report
    for key, row in known.items():
        if row["state"] == "complete" and key not in on_disk:
            db.execute("UPDATE snapshots SET state = 'missing_on_disk' WHERE id = ?", (row["id"],))
            report["missing_on_disk"].append(row["rel_path"])
        elif row["state"] == "missing_on_disk" and key in on_disk:
            db.execute("UPDATE snapshots SET state = 'complete' WHERE id = ?", (row["id"],))
    if sroot.is_dir():
        referenced = {r["staging_key"] for r in db.query(
            "SELECT staging_key FROM jobs WHERE staging_key IS NOT NULL AND state IN ('queued','running','failed','canceled')"
        )}
        for entry in sorted(sroot.iterdir()):
            if entry.is_dir() and entry.name not in referenced:
                report["orphan_staging"].append(entry.name)
    return report


# Taxonomy ------------------------------------------------------------------------------------------------

OVERRIDES_FILE = "grouping-overrides.json"


def _override(db: Database, repo_id: str) -> dict | None:
    row = db.one("SELECT taxonomy_override FROM models WHERE repo_id = ?", (repo_id,))
    if row and row["taxonomy_override"]:
        try:
            return json.loads(row["taxonomy_override"])
        except json.JSONDecodeError:
            return None
    return None


def store_taxonomy(db: Database, repo_id: str, *, tags=None, card=None, files=None, torch_dtype=None) -> dict:
    from .taxonomy import classify

    taxon = classify(repo_id, tags=tags, card=card, files=files, torch_dtype=torch_dtype,
                     override=_override(db, repo_id)).to_json()
    db.execute("UPDATE models SET taxonomy = ? WHERE repo_id = ?", (json.dumps(taxon), repo_id))
    return taxon


def taxonomy_from_plan(db: Database, repo_id: str, plan: dict) -> dict:
    card_base = plan.get("card_base_model")
    card = {"base_model": card_base} if card_base else None
    return store_taxonomy(db, repo_id, tags=plan.get("tags"), card=card, files=plan.get("files") or [])


def taxonomy_from_disk(db: Database, archive: Path, repo_id: str, plan_tags: list[str] | None = None) -> dict | None:
    """Classify from the newest saved snapshot's README front matter, config.json and file list."""
    from .taxonomy import offline_inputs

    row = db.one(
        "SELECT s.rel_path FROM snapshots s JOIN models m ON m.id = s.model_id WHERE m.repo_id = ? "
        "AND s.state = 'complete' ORDER BY s.published_at DESC, s.id DESC LIMIT 1",
        (repo_id,),
    )
    if row is None:
        return None
    try:
        snapshot_dir = safe_child(archive, row["rel_path"])
        manifest = read_manifest(snapshot_dir, repo_id=repo_id, archive_id=db.get_setting("archive_id"))
        payload = safe_child(snapshot_dir, manifest.payload_dir)
    except (LayoutError, OSError):
        return None
    files = [{"path": f.path, "size": f.size} for f in manifest.files]
    inputs = offline_inputs(payload, files)
    tags = list(dict.fromkeys([*(plan_tags or []), *inputs["tags"]]))
    return store_taxonomy(db, repo_id, tags=tags, card=inputs["card"], files=files, torch_dtype=inputs["torch_dtype"])


def backfill_taxonomy(db: Database, archive: Path | None, *, force: bool = False) -> int:
    count = 0
    query = "SELECT repo_id FROM models" + ("" if force else " WHERE taxonomy IS NULL")  # noqa: S608 - constant
    for row in db.query(query):
        taxon = taxonomy_from_disk(db, archive, row["repo_id"]) if archive is not None else None
        if taxon is None:
            job = db.one("SELECT plan FROM jobs WHERE repo_id = ? AND kind = 'archive' ORDER BY id DESC LIMIT 1",
                         (row["repo_id"],))
            plan = json.loads(job["plan"]) if job and job["plan"] else {}
            taxonomy_from_plan(db, row["repo_id"], plan)
        count += 1
    return count


def set_override(db: Database, archive: Path | None, repo_id: str, override: dict | None, *, writable: bool) -> dict:
    db.execute("UPDATE models SET taxonomy_override = ? WHERE repo_id = ?",
               (json.dumps(override) if override else None, repo_id))
    taxon = (taxonomy_from_disk(db, archive, repo_id) if archive is not None else None)
    if taxon is None:
        current = db.one("SELECT taxonomy FROM models WHERE repo_id = ?", (repo_id,))
        base = json.loads(current["taxonomy"]) if current and current["taxonomy"] else {}
        from .taxonomy import classify

        taxon = classify(repo_id, tags=[f"base_model:{base['release_id']}"] if base.get("release_id") not in (None, repo_id)
                         else None, override=override).to_json()
        db.execute("UPDATE models SET taxonomy = ? WHERE repo_id = ?", (json.dumps(taxon), repo_id))
    if archive is not None and writable:
        _mirror_overrides(db, archive)
    return taxon


def _mirror_overrides(db: Database, archive: Path) -> None:
    """Keep manual grouping on the archive share too, so it survives lost appdata."""
    from .layout import control_dir, write_json_atomic

    data = {r["repo_id"]: json.loads(r["taxonomy_override"]) for r in db.query(
        "SELECT repo_id, taxonomy_override FROM models WHERE taxonomy_override IS NOT NULL")}
    try:
        write_json_atomic(control_dir(archive) / OVERRIDES_FILE, {"schema": "llm-ark-grouping", "version": 1,
                                                                  "overrides": data})
    except OSError as exc:
        log.warning("could not mirror grouping overrides to the archive: %s", exc)


def restore_overrides(db: Database, archive: Path) -> int:
    try:
        path = safe_child(archive, f".llm-ark/{OVERRIDES_FILE}")
        data = read_json(path, 8 * 1024 * 1024).get("overrides", {})
        if not isinstance(data, dict):
            return 0
    except (OSError, ValueError, AttributeError):
        return 0
    count = 0
    for repo_id, override in data.items():
        if isinstance(override, dict) and db.one("SELECT 1 FROM models WHERE repo_id = ?", (repo_id,)):
            db.execute("UPDATE models SET taxonomy_override = ? WHERE repo_id = ?", (json.dumps(override), repo_id))
            count += 1
    return count


def taxonomy_of(row) -> dict:
    if row["taxonomy"]:
        try:
            return json.loads(row["taxonomy"])
        except json.JSONDecodeError:
            pass
    from .taxonomy import classify

    return classify(row["repo_id"]).to_json()
