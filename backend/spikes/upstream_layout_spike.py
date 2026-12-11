"""Spike: can unpatched model-mirror resolve, resume and verify under LLM Ark's per-revision layout?

Usage (network, tiny public fixture only):
    HOME=$(mktemp -d) uv run python spikes/upstream_layout_spike.py <sandbox-dir> [repo_id]

Steps, each asserted:
  1. Resolve `main` to an immutable commit with HfApi (no token).
  2. Start upstream `mirror()` in a child process inside an isolated staging root
     (<sandbox>/archive/.llm-ark/staging/<key>/), pinned to that commit.
  3. Kill the child as soon as a partial `.incomplete` payload exists.
  4. Rerun the same pinned mirror; upstream resumes from the frozen snapshot plan.
  5. Rehash every payload byte with upstream's verify_remote against the on-disk
     snapshot plan (no Hub access) and require a clean result.
  6. Atomically rename staging -> <sandbox>/archive/snapshots/<owner>/<repo>/<commit>/.
  7. Re-verify at the published path (cached manifest + full rehash).
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import shutil
import sys
import time
from pathlib import Path


def _child(staging: str, repo_id: str, commit: str) -> None:
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    from model_mirror.config import Config
    from model_mirror.mirror import mirror

    config = Config(
        directory=Path(staging),
        checksum_workers=1,
        download_workers=1,
        stall_timeout_seconds=60,
        hf_xet_reconstruct_write_sequentially=True,
    )
    result = mirror(config, repo_id, revision=commit)
    print(json.dumps({"status": result.status, "files": result.files, "path": str(result.path)}))


def main() -> int:
    sandbox = Path(sys.argv[1]).resolve()
    repo_id = sys.argv[2] if len(sys.argv) > 2 else "trl-internal-testing/tiny-Qwen2ForCausalLM-2.5"
    owner, name = repo_id.split("/")
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    from huggingface_hub import HfApi

    log: dict = {"repo_id": repo_id, "steps": []}
    t0 = time.monotonic()
    info = HfApi().repo_info(repo_id, revision="main", files_metadata=True)
    commit = info.sha
    total = sum((s.size or 0) for s in info.siblings)
    log["resolved_commit"] = commit
    log["files"] = len(info.siblings)
    log["bytes"] = total
    log["steps"].append(f"resolved main -> {commit} ({len(info.siblings)} files, {total} bytes)")

    archive = sandbox / "archive"
    staging = archive / ".llm-ark" / "staging" / f"{owner}--{name}--{commit[:12]}"
    staging.mkdir(parents=True, exist_ok=True)
    payload = staging / "models" / owner / name

    ctx = mp.get_context("spawn")
    proc = ctx.Process(target=_child, args=(str(staging), repo_id, commit))
    proc.start()
    killed_with_partial = None
    deadline = time.monotonic() + 120
    while proc.is_alive() and time.monotonic() < deadline:
        partials = list(payload.rglob("*.incomplete")) if payload.exists() else []
        sized = [p for p in partials if p.exists() and p.stat().st_size > 0]
        if sized:
            killed_with_partial = {p.relative_to(payload).as_posix(): p.stat().st_size for p in sized}
            proc.kill()
            break
        time.sleep(0.005)
    proc.join()
    if killed_with_partial:
        log["steps"].append(f"killed child mid-transfer with partials {killed_with_partial}")
    else:
        log["steps"].append(f"child finished before a partial was observed (exit {proc.exitcode}); resume path not exercised")
    log["killed_with_partial"] = killed_with_partial

    from model_mirror.state import read_verification_state

    state_after_kill = read_verification_state(payload)
    log["state_after_kill"] = state_after_kill.status if state_after_kill else None

    proc = ctx.Process(target=_child, args=(str(staging), repo_id, commit))
    proc.start()
    proc.join()
    assert proc.exitcode == 0, f"resume run failed: {proc.exitcode}"
    state = read_verification_state(payload)
    assert state is not None and state.clean, f"upstream state not clean: {state}"
    assert state.resolved_commit == commit
    log["steps"].append(f"resumed run exit 0, upstream .verification status={state.status} commit={state.resolved_commit}")

    from model_mirror.hub import read_snapshot_plan
    from model_mirror.verify import verify_remote

    plan = read_snapshot_plan(payload)
    assert plan is not None and plan.resolved_commit == commit
    result = verify_remote(payload, plan.files)  # full rehash, no manifest shortcut, no Hub
    assert result.ok, result
    assert result.bytes_hashed > 0
    log["steps"].append(
        f"offline full rehash in staging ok: {result.files_checked} files, {result.bytes_hashed} bytes hashed"
    )
    leftovers = [p.relative_to(staging).as_posix() for p in staging.rglob("*") if "tmp" in p.parts and p.is_file()]
    log["staging_tmp_leftovers"] = leftovers

    manifest = {
        "schema": "llm-ark-snapshot",
        "version": 1,
        "repo_id": repo_id,
        "resolved_commit": commit,
        "requested_revision": "main",
        "payload_path": f"models/{owner}/{name}",
    }
    (staging / "llm-ark.json").write_text(json.dumps(manifest, indent=2) + "\n")
    published = archive / "snapshots" / owner / name / commit
    published.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging, published)
    log["steps"].append(f"atomic rename staging -> {published.relative_to(archive)}")

    pub_payload = published / "models" / owner / name
    cached = verify_remote(pub_payload, plan.files, cached=True)
    assert cached.ok, cached
    full = verify_remote(pub_payload, plan.files)
    assert full.ok and full.bytes_hashed == result.bytes_hashed
    log["steps"].append(
        f"published copy verifies: cached ok, full rehash ok ({full.bytes_hashed} bytes)"
    )
    tree = sorted(p.relative_to(published).as_posix() for p in published.rglob("*"))
    log["published_tree"] = tree
    log["elapsed_seconds"] = round(time.monotonic() - t0, 2)
    print(json.dumps(log, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
