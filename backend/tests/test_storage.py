"""Archive mount, identity and writability states. Fail closed; never write to the wrong place."""

from __future__ import annotations

import json
import os
import shutil

import pytest


def test_share_missing_writes_nothing(make_ark, dirs, toy_repo):
    shutil.rmtree(dirs["archive"])
    ark = make_ark()
    ark.setup_admin()
    s = ark.get("/api/storage").json()
    assert s["state"] == "not_mounted" and s["headline"] == "Archive share missing. No files written."
    r = ark.post("/api/storage/enroll", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_mounted"
    assert not dirs["archive"].exists()
    assert ark.get("/api/health").json()["app"] == "ok"
    assert ark.get("/api/health/storage").status_code == 503


def test_not_a_mount_point_is_refused_without_dev_override(make_ark, dirs):
    ark = make_ark({"LLM_ARK_DEV_ALLOW_NON_MOUNT": "0"})
    ark.setup_admin()
    s = ark.get("/api/storage").json()
    assert s["state"] == "not_mounted" and "docker.img" in s["detail"]
    assert ark.post("/api/storage/enroll", json={}).status_code == 409
    assert list(dirs["archive"].iterdir()) == []


def test_enroll_requires_empty_folder(make_ark, dirs):
    (dirs["archive"] / "somebody-elses-files").mkdir()
    ark = make_ark()
    ark.setup_admin()
    r = ark.post("/api/storage/enroll", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_empty"
    assert not (dirs["archive"] / ".llm-ark").exists()


def test_marker_missing_after_path_change_fails_closed(ready_ark, dirs, toy_repo):
    preview = ready_ark.resolve("acme/toy-llm")
    shutil.rmtree(dirs["archive"])
    dirs["archive"].mkdir()  # e.g. a mistyped host path becomes a fresh empty folder
    s = ready_ark.get("/api/storage").json()
    assert s["state"] == "marker_missing" and "No files written" in s["headline"]
    r = ready_ark.post("/api/jobs", json={"kind": "archive", "preview_id": preview["preview_id"]})
    assert r.status_code == 409
    # it never silently becomes a new archive
    assert ready_ark.post("/api/storage/enroll", json={}).status_code == 409
    assert list(dirs["archive"].iterdir()) == []


def test_wrong_archive_is_refused(ready_ark, dirs, toy_repo):
    marker = dirs["archive"] / ".llm-ark" / "identity.json"
    data = json.loads(marker.read_text())
    data["archive_id"] = "11111111-2222-4333-8444-555555555555"
    marker.write_text(json.dumps(data))
    s = ready_ark.get("/api/storage").json()
    assert s["state"] == "wrong_archive"
    preview = ready_ark.resolve("acme/toy-llm")
    r = ready_ark.post("/api/jobs", json={"kind": "archive", "preview_id": preview["preview_id"]})
    assert r.status_code == 409


def test_jobs_wait_while_storage_is_gone_and_runner_refuses_mismatch(ready_ark, dirs, toy_repo):
    preview = ready_ark.resolve("acme/toy-llm")
    marker = dirs["archive"] / ".llm-ark" / "identity.json"
    original = marker.read_text()
    job = ready_ark.confirm(preview["preview_id"])["job"]
    # Swap identity right after queueing; the runner itself re-checks before writing.
    data = json.loads(original)
    data["archive_id"] = "99999999-2222-4333-8444-555555555555"
    marker.write_text(json.dumps(data))
    ready_ark.state.supervisor.storage(refresh=True)
    final = ready_ark.wait_job(job["id"], timeout=8, states=("succeeded", "failed", "canceled", "queued"))
    assert final["state"] in {"queued", "failed"}
    assert not (dirs["archive"] / "snapshots" / "acme").exists()
    marker.write_text(original)
    ready_ark.state.supervisor.storage(refresh=True)
    if final["state"] == "failed":
        assert final["error_code"] == "archive_mismatch"
        ready_ark.post(f"/api/jobs/{job['id']}/retry")
    assert ready_ark.wait_job(job["id"])["state"] == "succeeded"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permission bits")
def test_read_only_archive_allows_verify_but_pauses_writes(ready_ark, dirs, toy_repo):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    ctrl = dirs["archive"] / ".llm-ark"
    os.chmod(ctrl, 0o555)
    try:
        record = next((ctrl / "verifications").glob("*.jsonl"))
        before = record.read_bytes()
        s = ready_ark.post("/api/storage/recheck").json()
        assert s["state"] == "read_only" and s["can_read"] and not s["can_write"]
        v = ready_ark.post("/api/jobs", json={"kind": "verify", "repo_id": "acme/toy-llm", "commit": commit})
        assert v.status_code in (200, 201)
        job = ready_ark.wait_job(v.json()["job"]["id"])
        assert job["state"] == "succeeded" and job["result"]["verify"]["ok"]
        assert record.read_bytes() == before
        q = ready_ark.post(f"/api/models/acme/toy-llm/snapshots/{commit}/quarantine", json={"confirm_commit": commit})
        assert q.status_code == 409 and q.json()["error"]["code"] == "storage_unavailable"
    finally:
        os.chmod(ctrl, 0o755)


def test_second_instance_cannot_write(ready_ark, dirs):
    from llm_ark.storage import WriterLock

    other = WriterLock(dirs["archive"])
    assert other.held_elsewhere() is True
    assert other.acquire() is False


def test_idle_checks_do_not_sync_probes_or_walk_snapshots(ready_ark, dirs, monkeypatch):
    from pathlib import Path

    sup = ready_ark.state.supervisor
    original = Path.iterdir

    def tracked(path):
        assert path != dirs["archive"] / "snapshots"
        return original(path)

    monkeypatch.setattr(Path, "iterdir", tracked)
    monkeypatch.setattr("llm_ark.storage._write_probe", lambda path: pytest.fail("idle write probe"))
    sup._status_at = 0
    assert sup.storage().can_write


@pytest.mark.parametrize("name", ["staging", "quarantine", "verifications", "catalog-backups", "writer.lock"])
def test_control_links_block_writes(ready_ark, dirs, name):
    # Finish any enrollment backup before replacing its destination in this test.
    ready_ark.state.supervisor.stop()
    target = dirs["archive"] / ".llm-ark" / name
    if target.exists():
        target.rename(target.with_name(name + ".saved"))
    target.symlink_to(dirs["export"])
    assert not ready_ark.get("/api/storage").json()["can_write"]
    assert ready_ark.post("/api/storage/backup").status_code == 409
    assert not list(dirs["export"].iterdir())


def test_no_lock_created_on_wrong_share(ready_ark, dirs):
    archive = dirs["archive"]
    archive.rename(archive.with_name("original"))
    assert ready_ark.get("/api/storage").json()["state"] == "not_mounted"
    ctrl = archive / ".llm-ark"
    ctrl.mkdir(parents=True)
    (ctrl / "identity.json").write_text("[]")
    assert ready_ark.get("/api/storage").json()["state"] == "wrong_archive"
    assert not (ctrl / "writer.lock").exists()


def test_shared_backup_omits_auth_material(ready_ark, dirs):
    import sqlite3
    from pathlib import Path

    db = ready_ark.state.db
    password_hash = db.one("SELECT password_hash FROM users")[0]
    db.set_setting("token_info", {"account": "private-account"})
    response = ready_ark.post("/api/storage/backup")
    assert response.status_code == 200
    path = Path(response.json()["path"])
    raw = path.read_bytes()
    assert password_hash.encode() not in raw and ready_ark.csrf.encode() not in raw
    assert b"private-account" not in raw
    assert path.stat().st_mode & 0o077 == 0
    with sqlite3.connect(path) as catalog:
        assert catalog.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        for table in ("sessions", "users", "setup_codes", "rate_limits"):
            assert not catalog.execute(f"SELECT * FROM {table}").fetchall()
        assert catalog.execute("SELECT value FROM settings WHERE key='archive_id'").fetchone()
    assert ready_ark.get("/api/session").status_code == 200
    assert db.get_setting("token_info")["account"] == "private-account"


def test_daily_backup_waits_for_a_writable_archive(ark, monkeypatch):
    from types import SimpleNamespace

    from llm_ark.supervisor import Supervisor

    running = ark.state.supervisor
    running.stop()
    sup = Supervisor(running.settings, running.db, running.broker)
    checks = []
    backups = []

    def check_storage():
        checks.append(len(checks) + 1)
        if len(checks) == 3:
            sup._stop.set()
        return SimpleNamespace(can_write=len(checks) >= 2, can_read=False)

    monkeypatch.setattr(sup, "storage", check_storage)
    monkeypatch.setattr(sup._wake, "wait", lambda timeout: None)
    monkeypatch.setattr(sup, "_backup_catalog", lambda: backups.append(len(checks)))
    sup._loop()
    assert backups == [2]
