"""Queue semantics, interruption, crash recovery and failure isolation."""

from __future__ import annotations

import json
import os
import threading
import time

import pytest

from fakehub import tiny_model_files


def snap_dir(dirs, repo_id, commit):
    return dirs["archive"] / "snapshots" / repo_id / commit


def test_duplicate_enqueue_is_idempotent(ready_ark, toy_repo, hub):
    hub.throttle_bps = 400_000
    p1 = ready_ark.resolve("acme/toy-llm")
    p2 = ready_ark.resolve("acme/toy-llm")
    first = ready_ark.confirm(p1["preview_id"])
    second = ready_ark.confirm(p2["preview_id"])
    assert first["created"] is True and second["created"] is False
    assert first["job"]["id"] == second["job"]["id"]
    p3 = ready_ark.resolve("acme/toy-llm")
    assert p3["duplicate"] == "queued"
    hub.throttle_bps = None
    assert ready_ark.wait_job(first["job"]["id"])["state"] == "succeeded"
    p4 = ready_ark.resolve("acme/toy-llm")
    assert p4["duplicate"] == "saved"
    r = ready_ark.post("/api/jobs", json={"kind": "archive", "preview_id": p4["preview_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_saved"
    # a preview id is single use
    r = ready_ark.post("/api/jobs", json={"kind": "archive", "preview_id": p1["preview_id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "preview_expired"


def test_simultaneous_requests_create_one_job(ready_ark, toy_repo, hub):
    hub.throttle_bps = 300_000
    previews = [ready_ark.resolve("acme/toy-llm")["preview_id"] for _ in range(6)]
    results = []

    def go(pid):
        r = ready_ark.post("/api/jobs", json={"kind": "archive", "preview_id": pid})
        results.append((r.status_code, r.json()))

    threads = [threading.Thread(target=go, args=(pid,)) for pid in previews]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ids = {body["job"]["id"] for status, body in results if status in (200, 201)}
    assert len(ids) == 1, results
    assert sum(1 for status, body in results if status == 201) == 1
    hub.throttle_bps = None
    assert ready_ark.wait_job(ids.pop())["state"] == "succeeded"
    rows = ready_ark.state.db.query("SELECT COUNT(*) n FROM jobs WHERE kind='archive'")
    assert rows[0]["n"] == 1


def test_cancel_then_resume_keeps_partial_and_provenance(ready_ark, big_repo, hub, dirs):
    hub.throttle_bps = 6_000_000  # 24 MB shard takes ~4 s; hub writes land in 10 MB chunks
    preview = ready_ark.resolve("acme/big-llm")
    job_id = ready_ark.confirm(preview["preview_id"])["job"]["id"]
    deadline = time.time() + 30
    staging = dirs["archive"] / ".llm-ark" / "staging"
    partial_size = 0
    while time.time() < deadline:
        sizes = [p.stat().st_size for p in staging.rglob("*.safetensors.incomplete") if p.exists()]
        if sizes and max(sizes) >= 10_000_000:
            partial_size = max(sizes)
            break
        time.sleep(0.02)
    assert partial_size > 0, "never saw a partial download"
    r = ready_ark.post(f"/api/jobs/{job_id}/cancel")
    assert r.status_code == 200
    job = ready_ark.wait_job(job_id)
    assert job["state"] == "canceled"
    kept = [p.stat().st_size for p in staging.rglob("*.safetensors.incomplete")]
    assert kept and max(kept) >= 10_000_000, "partial data should be kept for resume"
    assert not (dirs["archive"] / "snapshots" / "acme").exists()
    hub.throttle_bps = None
    hub.requests.clear()
    r = ready_ark.post(f"/api/jobs/{job_id}/retry")
    assert r.status_code == 200
    job = ready_ark.wait_job(job_id)
    assert job["state"] == "succeeded", job
    commit = big_repo.refs["main"]
    attempts = json.loads((snap_dir(dirs, "acme/big-llm", commit) / "llm-ark-job.json").read_text())["attempts"]
    assert len(attempts) == 2 and attempts[1]["bytes_already_on_disk"] >= 10_000_000
    v = ready_ark.run_job("verify", "acme/big-llm", commit)
    assert v["result"]["verify"]["ok"]


def test_crash_immediately_before_publish_then_retry(ready_ark, toy_repo, dirs, monkeypatch):
    monkeypatch.setenv("LLM_ARK_FAULTS", "crash_before_publish")
    preview = ready_ark.resolve("acme/toy-llm")
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "failed" and job["error_code"] == "worker_crashed"
    commit = preview["resolved_commit"]
    assert not snap_dir(dirs, "acme/toy-llm", commit).exists(), "an active stage is not a saved model"
    lib = ready_ark.get("/api/library").json()["models"][0]
    assert lib["revisions"] == 0 and lib["status"] == "failed"
    monkeypatch.delenv("LLM_ARK_FAULTS")
    ready_ark.post(f"/api/jobs/{job['id']}/retry")
    job = ready_ark.wait_job(job["id"])
    assert job["state"] == "succeeded"
    assert (snap_dir(dirs, "acme/toy-llm", commit) / "llm-ark.json").exists()


def test_crash_immediately_after_publish_is_reconciled(ready_ark, toy_repo, dirs, monkeypatch):
    monkeypatch.setenv("LLM_ARK_FAULTS", "crash_after_publish")
    preview = ready_ark.resolve("acme/toy-llm")
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "succeeded", job
    model = ready_ark.get("/api/library").json()["models"][0]
    assert model["revisions"] == 1 and model["status"] == "intact"


def test_restart_reconciliation_requeues_and_imports(make_ark, big_repo, dirs, hub):
    ark = make_ark()
    ark.setup_admin()
    ark.enroll()
    hub.throttle_bps = 6_000_000
    preview = ark.resolve("acme/big-llm")
    job_id = ark.confirm(preview["preview_id"])["job"]["id"]
    staging = dirs["archive"] / ".llm-ark" / "staging"
    deadline = time.time() + 20
    while time.time() < deadline and not any(p.stat().st_size >= 10_000_000 for p in staging.rglob("*.incomplete")):
        time.sleep(0.02)
    # Simulate the container dying: kill the worker without the supervisor recording anything.
    sup = ark.state.supervisor
    current = sup._current
    sup._stop.set()
    os.killpg(current[1].pid, 9)
    time.sleep(0.5)
    ark.state.db.execute("UPDATE jobs SET state='running' WHERE id=?", (job_id,))
    ark.client.__exit__(None, None, None)
    hub.throttle_bps = None
    ark2 = make_ark()
    login = ark2.post("/api/auth/login", json={"username": "keeper", "password": "correct horse battery"})
    ark2.csrf = login.json()["csrf_token"]
    job = ark2.wait_job(job_id)
    assert job["state"] == "succeeded", job
    assert job["attempts"] >= 1
    log = ark2.get(f"/api/jobs/{job_id}/log").json()["lines"]
    assert any("restarted" in line["message"] for line in log)


def test_enospc_mid_write_keeps_partial_and_recovers(ready_ark, toy_repo, dirs, monkeypatch):
    monkeypatch.setenv("LLM_ARK_FAULTS", "enospc_after:300000")
    preview = ready_ark.resolve("acme/toy-llm")
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "failed" and job["error_code"] == "disk_full", job
    assert "filled up" in job["error_message"].lower()
    assert not (dirs["archive"] / "snapshots" / "acme").exists()
    monkeypatch.delenv("LLM_ARK_FAULTS")
    ready_ark.post(f"/api/jobs/{job['id']}/retry")
    assert ready_ark.wait_job(job["id"])["state"] == "succeeded"


def test_fsync_failure_is_reported_not_published(ready_ark, toy_repo, dirs, monkeypatch):
    monkeypatch.setenv("LLM_ARK_FAULTS", "fsync_eio")
    preview = ready_ark.resolve("acme/toy-llm")
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "failed" and job["error_code"] in {"io_error", "os_error"}, job
    assert not (dirs["archive"] / "snapshots" / "acme").exists()


def test_previous_revision_preserved_when_new_one_fails(ready_ark, toy_repo, dirs, monkeypatch, hub):
    preview1, job1 = ready_ark.archive("acme/toy-llm")
    assert job1["state"] == "succeeded"
    c1 = preview1["resolved_commit"]
    before = {p.name: p.read_bytes() for p in (snap_dir(dirs, "acme/toy-llm", c1) / "models/acme/toy-llm").iterdir()
              if p.is_file()}
    c2 = toy_repo.add_commit(tiny_model_files("v2", big=700_000), ref="main")
    monkeypatch.setenv("LLM_ARK_FAULTS", "enospc_after:200000")
    preview2 = ready_ark.resolve("acme/toy-llm")
    assert preview2["resolved_commit"] == c2 and preview2["duplicate"] == "other_revisions"
    job2 = ready_ark.wait_job(ready_ark.confirm(preview2["preview_id"])["job"]["id"])
    assert job2["state"] == "failed"
    after = {p.name: p.read_bytes() for p in (snap_dir(dirs, "acme/toy-llm", c1) / "models/acme/toy-llm").iterdir()
             if p.is_file()}
    assert before == after, "a failed update must not touch the saved revision"
    v = ready_ark.run_job("verify", "acme/toy-llm", c1)
    assert v["state"] == "succeeded" and v["result"]["verify"]["ok"]
    monkeypatch.delenv("LLM_ARK_FAULTS")
    ready_ark.post(f"/api/jobs/{job2['id']}/retry")
    assert ready_ark.wait_job(job2["id"])["state"] == "succeeded"
    detail = ready_ark.get("/api/models/acme/toy-llm").json()
    assert [s["commit"] for s in detail["snapshots"]] == [c2, c1]
    w1 = (snap_dir(dirs, "acme/toy-llm", c1) / "models/acme/toy-llm/model-00001-of-00002.safetensors").read_bytes()
    w2 = (snap_dir(dirs, "acme/toy-llm", c2) / "models/acme/toy-llm/model-00001-of-00002.safetensors").read_bytes()
    assert w1 != w2, "two revisions must hold their own, different contents"


def test_permission_denied_in_staging(ready_ark, toy_repo, dirs):
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    staging = dirs["archive"] / ".llm-ark" / "staging"
    os.chmod(staging, 0o500)
    try:
        preview = ready_ark.resolve("acme/toy-llm")
        job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
        assert job["state"] == "failed" and job["error_code"] == "permission_denied", job
        assert "uid" in job["error_message"]
    finally:
        os.chmod(staging, 0o755)


def test_upstream_serves_corrupt_bytes_once(ready_ark, toy_repo, hub):
    hub.corrupt_once.add(("acme/toy-llm", "model-00001-of-00002.safetensors"))
    preview, job = ready_ark.archive("acme/toy-llm")
    # upstream detects the hash mismatch, discards the partial and refetches once
    assert job["state"] == "succeeded", job


def test_repo_removed_after_confirmation(ready_ark, toy_repo, hub, dirs):
    preview = ready_ark.resolve("acme/toy-llm")
    toy_repo.removed = True
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "failed" and job["error_code"] in {"repo_gone", "repo_not_found"}, job
    assert not (dirs["archive"] / "snapshots" / "acme").exists()


def test_job_log_is_capped_and_redacted(ready_ark, toy_repo):
    sup = ready_ark.state.supervisor
    preview, job = ready_ark.archive("acme/toy-llm")
    for i in range(sup.settings.job_log_lines + 50):
        sup._log(job["id"], f"line {i} token hf_{'x' * 30}")
    lines = ready_ark.get(f"/api/jobs/{job['id']}/log").json()["lines"]
    rows = ready_ark.state.db.one("SELECT COUNT(*) n FROM job_log WHERE job_id=?", (job["id"],))["n"]
    assert rows <= sup.settings.job_log_lines + 1
    assert all("hf_xxxx" not in line["message"] for line in lines)


def test_canceled_queued_job_cannot_be_claimed(ready_ark, toy_repo):
    sup = ready_ark.state.supervisor
    sup.stop()
    preview = ready_ark.resolve("acme/toy-llm")
    job = ready_ark.confirm(preview["preview_id"])["job"]
    stale = sup._next_job(sup.storage(refresh=True))
    sup.cancel(job["id"])
    sup._run(stale)
    assert ready_ark.get(f"/api/jobs/{job['id']}").json()["state"] == "canceled"


def test_orderly_shutdown_resumes_instead_of_canceling(make_ark, big_repo, hub):
    ark = make_ark()
    ark.setup_admin()
    ark.enroll()
    hub.throttle_bps = 300_000
    pending = ark.confirm(ark.resolve("acme/big-llm")["preview_id"])["job"]
    ark.wait_job(pending["id"], states=("running",))
    ark.state.supervisor.stop()
    assert ark.get(f"/api/jobs/{pending['id']}").json()["state"] == "queued"
    hub.throttle_bps = None
    ark.client.__exit__(None, None, None)
    restarted = make_ark()
    r = restarted.post("/api/auth/login", json={"username": "keeper", "password": "correct horse battery"})
    restarted.csrf = r.json()["csrf_token"]
    assert restarted.wait_job(pending["id"])["state"] == "succeeded"
