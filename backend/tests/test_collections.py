import hashlib
import json

import pytest

from fakehub import tiny_model_files
from llm_ark import collections_local
from llm_ark.layout import read_manifest


@pytest.fixture
def collection(make_ark, tmp_path, dirs):
    root = tmp_path / "imports"
    root.mkdir()
    ark = make_ark({"LLM_ARK_IMPORT_DIR": str(root), "LLM_ARK_EXPORT_DIR": str(dirs["export"])})
    ark.setup_admin()
    ark.enroll()
    return ark, root


def test_local_gguf_offline_import_verify_export(collection, hub, dirs):
    ark, root = collection
    (root / "Sample.gguf").write_bytes(b"GGUF-model")
    (root / "secret").symlink_to(dirs["config"])
    (root / "bad.gguf").symlink_to(dirs["config"] / "llm-ark.sqlite3")
    items = ark.post("/api/imports/scan").json()["items"]
    assert len(items) == 1
    key, repo = items[0]["id"], items[0]["local_repo"]
    resp = ark.post("/api/imports", json={"id": key})
    assert resp.status_code == 200, resp.text
    job = ark.wait_job(resp.json()["job"]["id"])
    assert job["state"] == "succeeded", job
    path = dirs["archive"] / "snapshots" / repo / key
    assert read_manifest(path).partial
    (root / "Sample.gguf").write_bytes(b"changed")
    assert ark.run_job("verify", repo, key)["result"]["verify"]["ok"]
    assert ark.get("/api/library").json()["models"][0]["local_only"]
    assert ark.post(f"/api/models/{repo}/check-upstream").status_code == 409
    assert ark.post("/api/jobs", json={"kind": "repair", "repo_id": repo, "commit": key}).status_code == 409
    assert not hub.requests
    job = ark.run_job("export", repo, key)
    assert job["state"] == "succeeded", job
    assert (dirs["export"] / job["result"]["export_name"] / "Sample.gguf").read_bytes() == b"GGUF-model"


def test_cache_and_ollama_inventory(collection, dirs):
    ark, root = collection
    base = root / "models--acme--toy"
    (base / "blobs").mkdir(parents=True)
    snap = base / "snapshots" / ("e" * 40)
    snap.mkdir(parents=True)
    content = b"GGUF-data"
    digest = hashlib.sha256(content).hexdigest()
    (base / "blobs" / digest).write_bytes(content)
    (snap / "sample.gguf").symlink_to(f"../../blobs/{digest}")
    (snap / "escape.bin").symlink_to(dirs["config"] / "llm-ark.sqlite3")
    folder = root / "manifests/registry.ollama.ai/library/model"
    folder.mkdir(parents=True)
    (folder / "latest").write_text(json.dumps({"layers": [
        {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + digest}]}))
    (root / "blobs").mkdir()
    (root / "blobs" / ("sha256-" + digest)).write_bytes(content)
    items = ark.post("/api/imports/scan").json()["items"]
    assert {i["format"] for i in items} == {"Hugging Face", "Ollama"}
    for item in items:
        assert item["total_bytes"] == len(content) and item["file_count"] == 1
        job = ark.post("/api/imports", json={"id": item["id"]}).json()["job"]
        assert ark.wait_job(job["id"])["state"] == "succeeded"


def test_match_existing_folder_and_download_only_remainder(collection, toy_repo, hub):
    ark, root = collection
    folder = root / "acme/toy-llm"
    folder.mkdir(parents=True)
    weight = "model-00001-of-00002.safetensors"
    (folder / weight).write_bytes(tiny_model_files("v1")[weight])
    item = ark.post("/api/imports/scan").json()["items"][0]
    assert item["repo"] == "acme/toy-llm"
    preview = ark.post("/api/resolve", json={"input": item["repo"], "import_id": item["id"]}).json()
    assert preview["reuse"]["import_bytes"] == (folder / weight).stat().st_size
    job = ark.wait_job(ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "succeeded" and job["result"]["verify"]["ok"], job
    assert not any(weight in str(r) and "GET" in str(r) for r in hub.requests)
    (folder / weight).unlink()
    assert ark.post("/api/imports", json={"id": item["id"]}).status_code >= 400


def test_import_mount_required(ready_ark, dirs):
    assert ready_ark.post("/api/imports/scan").status_code >= 400
    from dataclasses import replace

    assert not collections_local.available(replace(ready_ark.state.settings, import_dir=dirs["config"]))


def test_identical_files_reused_independently(ready_ark, toy_repo, dirs, hub):
    first, job = ready_ark.archive("acme/toy-llm")
    assert job["state"] == "succeeded"
    updated = tiny_model_files("v1")
    updated["README.md"] = b"revised description"
    toy_repo.add_commit(updated, ref="main")
    hub.requests.clear()
    second, job = ready_ark.archive("acme/toy-llm")
    assert job["state"] == "succeeded", job
    reused = second["reuse"]
    assert reused["bytes"] == second["total_bytes"] - len(updated["README.md"])
    assert reused["additional_bytes"] == second["total_bytes"] - (reused["bytes"] if reused["clone"] else 0)
    assert job["result"]["cloned_bytes"] + job["result"]["copied_bytes"] == reused["bytes"]
    weight = "model-00001-of-00002.safetensors"
    assert not any(weight in str(r) and "GET" in str(r) for r in hub.requests)
    base = dirs["archive"] / "snapshots/acme/toy-llm"
    new = base / second["resolved_commit"] / "models/acme/toy-llm" / weight
    old = base / first["resolved_commit"] / "models/acme/toy-llm" / weight
    assert not new.samefile(old)
    new.write_bytes(b"broken")
    assert old.read_bytes() == updated[weight]


def test_changed_cache_digest_never_published(collection, dirs):
    ark, root = collection
    repo = root / "models--acme--model"
    (repo / "blobs").mkdir(parents=True)
    (repo / "blobs" / ("f" * 64)).write_bytes(b"tampered")
    snap = repo / "snapshots" / ("a" * 40)
    snap.mkdir(parents=True)
    (snap / "model.gguf").symlink_to("../../blobs/" + "f" * 64)
    item = ark.post("/api/imports/scan").json()["items"][0]
    job = ark.post("/api/imports", json={"id": item["id"]}).json()["job"]
    assert ark.wait_job(job["id"])["state"] == "failed"
    assert not list((dirs["archive"] / "snapshots").iterdir())


def test_local_restore_keeps_provenance(collection, dirs, tmp_path):
    from llm_ark import catalog
    from llm_ark.db import Database

    ark, root = collection
    (root / "item.gguf").write_bytes(b"GGUF")
    item = ark.post("/api/imports/scan").json()["items"][0]
    job = ark.post("/api/imports", json={"id": item["id"]}).json()["job"]
    assert ark.wait_job(job["id"])["state"] == "succeeded"
    fresh = Database(tmp_path / "fresh/catalog.sqlite3")
    try:
        restored = catalog.rebuild_from_disk(fresh, dirs["archive"], local_archive_id=ark.state.db.get_setting("archive_id"))
        assert restored["imported"] == 1
        summary = catalog.library(fresh)[0]
        assert summary["local_only"] and summary["status"] == "unverified"
    finally:
        fresh.close()


def test_copy_fallback_with_no_clone(ready_ark, toy_repo, monkeypatch):
    monkeypatch.setattr("llm_ark.reuse.supports_clone", lambda _: False)
    ready_ark.archive("acme/toy-llm")
    files = tiny_model_files("v1")
    files["README.md"] = b"new card"
    toy_repo.add_commit(files, ref="main")
    preview, job = ready_ark.archive("acme/toy-llm")
    assert preview["reuse"]["additional_bytes"] == preview["total_bytes"]
    assert job["result"]["cloned_bytes"] == 0
    assert job["result"]["copied_bytes"] == preview["reuse"]["bytes"] > 0
