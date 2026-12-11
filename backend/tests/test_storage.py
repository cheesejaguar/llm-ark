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
        s = ready_ark.post("/api/storage/recheck").json()
        assert s["state"] == "read_only" and s["can_read"] and not s["can_write"]
        v = ready_ark.post("/api/jobs", json={"kind": "verify", "repo_id": "acme/toy-llm", "commit": commit})
        assert v.status_code in (200, 201)
        job = ready_ark.wait_job(v.json()["job"]["id"])
        assert job["state"] == "succeeded" and job["result"]["verify"]["ok"]
        q = ready_ark.post(f"/api/models/acme/toy-llm/snapshots/{commit}/quarantine", json={"confirm_commit": commit})
        assert q.status_code == 409 and q.json()["error"]["code"] == "storage_unavailable"
    finally:
        os.chmod(ctrl, 0o755)


def test_second_instance_cannot_write(ready_ark, dirs):
    from llm_ark.storage import WriterLock

    other = WriterLock(dirs["archive"])
    assert other.held_elsewhere() is True
    assert other.acquire() is False
