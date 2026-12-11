"""End-to-end archive flow against the fake Hub using real upstream model-mirror code."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fakehub import tiny_model_files


def test_archive_pinned_commit_layout_and_manifest(ready_ark, toy_repo, dirs, hub):
    commit = toy_repo.refs["main"]
    preview = ready_ark.resolve("https://huggingface.co/acme/toy-llm")
    assert preview["resolved_commit"] == commit
    assert preview["requested_ref"] == "main"
    assert preview["license"] == "apache-2.0"
    assert preview["access"] == "public"
    assert preview["duplicate"] == "new"
    assert preview["file_count"] == 6
    assert preview["complete_repo"] is True
    # Upstream moves after confirmation: the worker must still use the confirmed commit.
    toy_repo.add_commit(tiny_model_files("v2"), ref="main")
    job = ready_ark.wait_job(ready_ark.confirm(preview["preview_id"])["job"]["id"])
    assert job["state"] == "succeeded", job
    snap = dirs["archive"] / "snapshots" / "acme" / "toy-llm" / commit
    manifest = json.loads((snap / "llm-ark.json").read_text())
    assert manifest["schema"] == "llm-ark-snapshot" and manifest["version"] == 1
    assert manifest["resolved_commit"] == commit
    assert manifest["requested_revision"] == "main"
    assert manifest["evidence"]["local_method"] == "full-rehash"
    assert {f["path"] for f in manifest["files"]} == set(tiny_model_files("v1"))
    payload = snap / "models" / "acme" / "toy-llm"
    for name, data in tiny_model_files("v1").items():
        assert (payload / name).read_bytes() == data
    # upstream's full per-repo state is preserved inside the snapshot
    assert (payload / ".manifest").exists()
    assert (payload / ".verification").exists()
    assert (payload / ".model-mirror" / "snapshot.json").exists()
    # provenance of the download attempts travels with the snapshot
    attempts = json.loads((snap / "llm-ark-job.json").read_text())["attempts"]
    assert len(attempts) == 1
    # staging is empty after publish
    assert not any((dirs["archive"] / ".llm-ark" / "staging").iterdir())
    lib = ready_ark.get("/api/library").json()
    model = lib["models"][0]
    assert model["repo_id"] == "acme/toy-llm" and model["revisions"] == 1 and model["status"] == "intact"
    assert model["last_verified_at"] is not None
    detail = ready_ark.get("/api/models/acme/toy-llm").json()
    assert detail["snapshots"][0]["commit"] == commit
    assert detail["snapshots"][0]["verify_method"] == "full-rehash"
    files = ready_ark.get(f"/api/models/acme/toy-llm/snapshots/{commit}/files").json()["files"]
    assert all(f["status"] == "verified" for f in files)
    readme = ready_ark.get(f"/api/models/acme/toy-llm/snapshots/{commit}/readme")
    assert readme.status_code == 200 and readme.text.startswith("# Toy model v1")
    assert "sandbox" in readme.headers["content-security-policy"]
