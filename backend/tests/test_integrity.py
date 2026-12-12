"""Offline verification, repair, quarantine, upstream checks, export and offline restore."""

from __future__ import annotations

import json
import os
import shutil

from fakehub import tiny_model_files


def payload(dirs, repo_id, commit):
    return dirs["archive"] / "snapshots" / repo_id / commit / "models" / repo_id


def test_verify_offline_detects_corruption_and_missing_files(ready_ark, toy_repo, dirs, hub):
    preview, job = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    p = payload(dirs, "acme/toy-llm", commit)
    hub.stop()  # verification must not need the Hub
    shard = p / "model-00001-of-00002.safetensors"
    data = bytearray(shard.read_bytes())
    data[1234] ^= 0x01  # same size, one flipped bit: a size check alone would miss it
    stat = shard.stat()
    shard.write_bytes(bytes(data))
    os.utime(shard, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # even with the original mtime restored
    (p / "config.json").unlink()
    v = ready_ark.run_job("verify", "acme/toy-llm", commit)
    assert v["state"] == "succeeded"
    summary = v["result"]["verify"]
    assert summary["ok"] is False and summary["missing"] == 1 and summary["damaged"] == 1
    assert summary["bytes_hashed"] > 0
    model = ready_ark.get("/api/library").json()["models"][0]
    assert model["status"] == "damaged"
    files = {f["path"]: f for f in ready_ark.get(f"/api/models/acme/toy-llm/snapshots/{commit}/files").json()["files"]}
    assert files["config.json"]["status"] == "missing"
    assert files["model-00001-of-00002.safetensors"]["status"] == "damaged"
    assert files["tokenizer.json"]["status"] == "verified"


def test_repair_restores_same_commit_without_touching_original_until_verified(ready_ark, toy_repo, dirs):
    preview, job = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    p = payload(dirs, "acme/toy-llm", commit)
    (p / "model-00002-of-00002.safetensors").unlink()
    original_inode = (p / "model-00001-of-00002.safetensors").stat().st_ino
    v = ready_ark.run_job("verify", "acme/toy-llm", commit)
    assert v["result"]["verify"]["missing"] == 1
    # upstream moved on; repair must still restore the recorded commit, not the new one
    toy_repo.add_commit(tiny_model_files("v9"), ref="main")
    r = ready_ark.run_job("repair", "acme/toy-llm", commit)
    assert r["state"] == "succeeded", r
    assert r["result"]["verify"]["ok"]
    assert (p / "model-00002-of-00002.safetensors").read_bytes() == tiny_model_files("v1")["model-00002-of-00002.safetensors"]
    # intact files were hard-linked, not re-downloaded
    assert (p / "model-00001-of-00002.safetensors").stat().st_ino == original_inode
    detail = ready_ark.get("/api/models/acme/toy-llm").json()
    assert detail["status"] == "intact"
    assert detail["quarantined"] and detail["quarantined"][0]["reason"] == "replaced by repair"
    manifest = json.loads((dirs["archive"] / "snapshots/acme/toy-llm" / commit / "llm-ark.json").read_text())
    assert manifest["history"][0]["event"] == "repaired"
    q = ready_ark.get("/api/quarantine").json()["items"][0]
    bad = ready_ark.post(f"/api/quarantine/{q['id']}/purge", json={"confirm": "nope"})
    assert bad.status_code == 400
    ok = ready_ark.post(f"/api/quarantine/{q['id']}/purge", json={"confirm": f"acme/toy-llm@{commit[:7]}"})
    assert ok.status_code == 200, ok.text
    assert not list((dirs["archive"] / ".llm-ark" / "quarantine").iterdir())
    assert ready_ark.run_job("verify", "acme/toy-llm", commit)["result"]["verify"]["ok"]


def test_failed_repair_leaves_saved_copy_exactly_as_it_was(ready_ark, toy_repo, dirs, monkeypatch):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    p = payload(dirs, "acme/toy-llm", commit)
    (p / "model-00002-of-00002.safetensors").unlink()
    ready_ark.run_job("verify", "acme/toy-llm", commit)
    before = sorted(x.name for x in p.iterdir())
    monkeypatch.setenv("LLM_ARK_FAULTS", "enospc_after:1000")
    r = ready_ark.run_job("repair", "acme/toy-llm", commit)
    assert r["state"] == "failed" and r["error_code"] == "disk_full"
    assert sorted(x.name for x in p.iterdir()) == before


def test_quarantine_and_undo(ready_ark, toy_repo, dirs):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    url = f"/api/models/acme/toy-llm/snapshots/{commit}/quarantine"
    assert ready_ark.post(url, json={"confirm_commit": "0" * 40}).status_code == 400
    r = ready_ark.post(url, json={"confirm_commit": commit})
    assert r.status_code == 200, r.text
    assert r.json()["bytes"] == preview["total_bytes"]
    snap = dirs["archive"] / "snapshots/acme/toy-llm" / commit
    assert not snap.exists()
    qpath = dirs["archive"] / r.json()["path"]
    assert (qpath / "llm-ark.json").exists(), "quarantine stays on the same filesystem, intact"
    assert ready_ark.get("/api/library").json()["models"][0]["revisions"] == 0
    restore = ready_ark.post(f"/api/quarantine/{r.json()['quarantine_id']}/restore")
    assert restore.status_code == 200
    assert (snap / "llm-ark.json").exists()
    assert ready_ark.run_job("verify", "acme/toy-llm", commit)["result"]["verify"]["ok"]


def test_check_upstream_is_read_only(ready_ark, toy_repo, dirs, hub):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    r = ready_ark.post("/api/models/acme/toy-llm/check-upstream").json()
    assert r["state"] == "current"
    new = toy_repo.add_commit(tiny_model_files("v2"), ref="main")
    snapshot_tree = sorted(str(x) for x in (dirs["archive"] / "snapshots").rglob("*"))
    r = ready_ark.post("/api/models/acme/toy-llm/check-upstream").json()
    assert r["state"] == "newer" and r["commit"] == new
    assert sorted(str(x) for x in (dirs["archive"] / "snapshots").rglob("*")) == snapshot_tree
    assert ready_ark.state.db.one("SELECT COUNT(*) n FROM jobs")["n"] == 1
    toy_repo.removed = True
    r = ready_ark.post("/api/models/acme/toy-llm/check-upstream").json()
    assert r["state"] == "gone"
    assert ready_ark.get("/api/library").json()["models"][0]["status"] == "intact_upstream_gone"
    hub.stop()
    r = ready_ark.post("/api/models/acme/toy-llm/check-upstream").json()
    assert r["state"] == "unreachable" and r["message"] == "Archive intact. Hugging Face unreachable."
    assert ready_ark.run_job("verify", "acme/toy-llm", commit)["result"]["verify"]["ok"]


def test_export_to_separate_mount_is_verified(make_ark, toy_repo, dirs):
    ark = make_ark({"LLM_ARK_EXPORT_DIR": str(dirs["export"])})
    ark.setup_admin()
    ark.enroll()
    preview, _ = ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    job = ark.run_job("export", "acme/toy-llm", commit)
    assert job["state"] == "succeeded", job
    out = dirs["export"] / f"acme--toy-llm--{commit[:12]}"
    for name, data in tiny_model_files("v1").items():
        assert (out / name).read_bytes() == data
    assert json.loads((out / "llm-ark-export.json").read_text())["commit"] == commit


def test_offline_restore_into_empty_appdata(make_ark, toy_repo, dirs, hub, tmp_path):
    first = make_ark()
    first.setup_admin()
    first.enroll()
    c1 = first.archive("acme/toy-llm")[0]["resolved_commit"]
    c2 = toy_repo.add_commit(tiny_model_files("v2"), ref="main")
    first.archive("acme/toy-llm")
    first.client.__exit__(None, None, None)
    # Copy the whole archive (hidden metadata included) to a fresh host with empty appdata and no Hub.
    restored = {k: tmp_path / f"restored-{k}" for k in ("config", "archive", "runtime", "export")}
    shutil.copytree(dirs["archive"], restored["archive"], symlinks=True)
    for k in ("config", "runtime", "export"):
        restored[k].mkdir()
    hub.stop()
    second = make_ark(use_hub=False, dirs_override=restored)
    second.setup_admin()
    storage = second.get("/api/storage").json()
    assert storage["state"] == "not_enrolled" and storage["archive_id"] and storage["existing_snapshots"] == 2
    # never adopted implicitly; jobs cannot run yet
    assert second.get("/api/library").json()["models"] == []
    inspect = second.get("/api/storage/inspect").json()
    assert {s["commit"] for s in inspect["snapshots"]} == {c1, c2}
    adopted = second.post("/api/storage/adopt", json={"archive_id": inspect["archive_id"]}).json()
    assert adopted["imported"] == 2
    model = second.get("/api/library").json()["models"][0]
    assert model["revisions"] == 2 and model["status"] == "unverified"
    for commit in (c1, c2):
        files = second.get(f"/api/models/acme/toy-llm/snapshots/{commit}/files").json()["files"]
        assert all(f["status"] == "unchecked" for f in files)
        v = second.run_job("verify", "acme/toy-llm", commit)
        assert v["state"] == "succeeded" and v["result"]["verify"]["ok"], v
    assert second.get("/api/library").json()["models"][0]["status"] == "intact"


def test_purging_old_copy_preserves_new_download_and_siblings(ready_ark, toy_repo, dirs):
    commit = ready_ark.archive("acme/toy-llm")[0]["resolved_commit"]
    url = f"/api/models/acme/toy-llm/snapshots/{commit}"
    q = ready_ark.post(f"{url}/quarantine", json={"confirm_commit": commit}).json()
    sibling = (dirs["archive"] / q["path"]).parent / "unrelated.txt"
    sibling.write_text("keep")
    assert ready_ark.archive("acme/toy-llm")[1]["state"] == "succeeded"
    result = ready_ark.post(f"/api/quarantine/{q['quarantine_id']}/purge",
                            json={"confirm": f"acme/toy-llm@{commit[:7]}"})
    assert result.status_code == 200
    assert sibling.read_text() == "keep"
    assert ready_ark.get("/api/library").json()["models"][0]["revisions"] == 1
    assert ready_ark.run_job("verify", "acme/toy-llm", commit)["result"]["verify"]["ok"]


def test_malformed_or_mismatched_manifest_never_verifies(ready_ark, toy_repo, dirs):
    commit = ready_ark.archive("acme/toy-llm")[0]["resolved_commit"]
    snapshot = dirs["archive"] / "snapshots/acme/toy-llm" / commit
    path = snapshot / "llm-ark.json"
    original = json.loads(path.read_text())
    for bad in ([], {}, {"schema": original["schema"], "version": 1}, {**original, "files": []},
                {**original, "archive_id": "other"}, {**original, "partial": True},
                {**original, "files": original["files"][1:]}):
        path.write_text(json.dumps(bad))
        inspect = ready_ark.get("/api/storage/inspect").json()
        assert inspect["errors"] and not inspect["snapshots"]
    path.write_text(json.dumps({**original, "resolved_commit": "a" * 40}))
    job = ready_ark.run_job("verify", "acme/toy-llm", commit)
    assert job["state"] == "failed" and job["error_code"] == "unsafe_path"
    assert ready_ark.get("/api/library").json()["models"][0]["status"] == "unverified"
    path.write_text(json.dumps(original))
    upstream = payload(dirs, "acme/toy-llm", commit) / ".model-mirror/snapshot.json"
    data = json.loads(upstream.read_text())
    data["files"].pop()
    upstream.write_text(json.dumps(data))
    job = ready_ark.run_job("verify", "acme/toy-llm", commit)
    assert job["state"] == "failed" and job["error_code"] == "manifest_mismatch"


def test_export_preserves_preexisting_partial_folder(make_ark, toy_repo, dirs):
    ark = make_ark({"LLM_ARK_EXPORT_DIR": str(dirs["export"])})
    ark.setup_admin()
    ark.enroll()
    commit = ark.archive("acme/toy-llm")[0]["resolved_commit"]
    partial = dirs["export"] / f".partial-acme--toy-llm--{commit[:12]}"
    partial.mkdir()
    (partial / "keep").write_text("unrelated")
    job = ark.run_job("export", "acme/toy-llm", commit)
    assert job["state"] == "failed" and job["error_code"] == "export_exists"
    assert (partial / "keep").read_text() == "unrelated"


def test_recovery_after_crash_during_repair(ready_ark, toy_repo, dirs, monkeypatch):
    commit = ready_ark.archive("acme/toy-llm")[0]["resolved_commit"]
    root = payload(dirs, "acme/toy-llm", commit)
    (root / "config.json").unlink()
    ready_ark.run_job("verify", "acme/toy-llm", commit)
    monkeypatch.setenv("LLM_ARK_FAULTS", "crash_mid_swap")
    job = ready_ark.run_job("repair", "acme/toy-llm", commit)
    assert job["error_code"] == "repair_interrupted", job
    assert (root / "config.json").is_file()
    assert ready_ark.get("/api/library").json()["models"][0]["status"] == "unverified"
    old = ready_ark.get("/api/quarantine").json()["items"]
    assert len(old) == 1 and old[0]["reason"] == "replaced by repair"
    assert ready_ark.run_job("verify", "acme/toy-llm", commit)["result"]["verify"]["ok"]
