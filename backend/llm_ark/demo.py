"""Explicit demo mode (LLM_ARK_DEMO=1): a separate catalog file seeded with synthetic data.

Demo data never touches the normal catalog, never writes to /archive, and the UI shows a
permanent "Demo data" banner. LLM_ARK_DEMO_COUNT adds generated models for scale testing.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import time

from .db import Database
from .storage import ArchiveStatus

DAY = 86400
GB = 1_000_000_000

MODELS = [
    # owner, name, revisions [(days_ago, bytes)], status, extra
    ("meta-llama", "Llama-3.3-70B-Instruct", [(140, 141_200_000_000), (20, 141_210_000_000)], "intact", {"verified": 12, "gated": True, "license": "llama3.3", "tags": ["chat"]}),
    ("google", "gemma-3-27b-it", [], "downloading", {"progress": 0.38, "bytes": 54_900_000_000, "gated": True, "license": "gemma", "tags": ["chat"]}),
    ("Qwen", "Qwen3-32B", [(30, 65_500_000_000)], "intact", {"verified": 3, "license": "apache-2.0", "tags": ["chat", "reasoning"]}),
    ("deepseek-ai", "DeepSeek-R1-Distill-Qwen-14B", [(27, 29_540_000_000)], "missing", {"verified": 0, "license": "mit", "tags": ["reasoning"]}),
    ("bartowski", "Qwen_Qwen3-30B-A3B-GGUF", [(70, 198_400_000_000), (9, 214_600_000_000)], "intact", {"verified": 21, "license": "apache-2.0", "tags": ["gguf"]}),
    ("mistralai", "Mistral-Small-3.2-24B-Instruct-2506", [(45, 48_000_000_000)], "intact", {"verified": 5, "license": "apache-2.0", "tags": ["chat"]}),
    ("lumen-research", "lumen-13b-chat", [(400, 26_000_000_000), (260, 26_050_000_000), (120, 26_050_000_000)], "upstream_gone", {"verified": 9, "license": "other (lumen-community)", "tags": ["chat"]}),
    ("openai", "gpt-oss-20b", [(110, 13_800_000_000)], "intact", {"verified": 64, "license": "apache-2.0", "tags": ["chat", "reasoning"]}),
    ("allenai", "OLMo-2-1124-13B-Instruct", [], "failed", {"bytes": 27_300_000_000, "license": "apache-2.0", "tags": ["chat"]}),
    ("microsoft", "Phi-4-mini-instruct", [(15, 7_700_000_000)], "intact", {"verified": 1, "license": "mit", "tags": ["small"]}),
    ("ibm-granite", "granite-3.3-8b-instruct", [(2, 16_300_000_000)], "unverified", {"license": "apache-2.0", "tags": ["chat"]}),
    ("nomic-ai", "nomic-embed-text-v1.5", [(60, 547_000_000)], "intact", {"verified": 6, "license": "apache-2.0", "tags": ["embedding"]}),
    ("HuggingFaceTB", "SmolLM3-3B", [(50, 6_150_000_000), (8, 6_160_000_000)], "intact", {"verified": 4, "license": "apache-2.0", "tags": ["small"]}),
]

DEMO_FILES_DEEPSEEK = [
    ("model-00001-of-00004.safetensors", 8_700_000_000, "verified"),
    ("model-00002-of-00004.safetensors", 8_650_000_000, "missing"),
    ("model-00003-of-00004.safetensors", 8_650_000_000, "verified"),
    ("model-00004-of-00004.safetensors", 3_470_000_000, "verified"),
    ("tokenizer.json", 11_422_000, "verified"),
    ("config.json", 664, "verified"),
    ("generation_config.json", 181, "missing"),
    ("tokenizer_config.json", 6_768, "verified"),
    ("model.safetensors.index.json", 31_890, "verified"),
    ("README.md", 18_441, "verified"),
    ("LICENSE", 1_064, "verified"),
    (".gitattributes", 1_519, "verified"),
    ("figures/benchmark.jpg", 777_384, "verified"),
    ("special_tokens_map.json", 485, "verified"),
]


def _commit(seed: str) -> str:
    return hashlib.sha1(seed.encode(), usedforsecurity=False).hexdigest()


def _files_for(total: int, seed: str, status_override: dict | None = None) -> list[dict]:
    if seed.startswith("deepseek-ai/"):
        return [{"path": p, "size": s, "status": st, "sha256": hashlib.sha256(p.encode()).hexdigest(),
                 "hub_hash": hashlib.sha256((p + "hub").encode()).hexdigest(), "hub_hash_kind": "lfs-sha256",
                 "reason": "file is missing" if st == "missing" else None} for p, s, st in DEMO_FILES_DEEPSEEK]
    rng = random.Random(seed)  # noqa: S311 - synthetic demo data
    shards = max(1, min(30, total // 5_000_000_000))
    per = total // shards
    files = [{"path": f"model-{i:05d}-of-{shards:05d}.safetensors", "size": per} for i in range(1, shards + 1)]
    files += [{"path": n, "size": rng.randint(200, 12_000_000)} for n in
              ("config.json", "generation_config.json", "tokenizer.json", "tokenizer_config.json", "README.md",
               "LICENSE", ".gitattributes", "special_tokens_map.json")]
    for f in files:
        f["status"] = "verified"
        f["sha256"] = hashlib.sha256((seed + f["path"]).encode()).hexdigest()
        f["hub_hash"] = f["sha256"] if f["path"].endswith(".safetensors") else hashlib.sha1(f["path"].encode(), usedforsecurity=False).hexdigest()
        f["hub_hash_kind"] = "lfs-sha256" if f["path"].endswith(".safetensors") else "git-blob-sha1"
        f["reason"] = None
    return files


def seed_demo(db: Database) -> None:
    if db.get_setting("demo_seeded"):
        return
    now = time.time()
    db.set_setting("archive_id", "d3m0d3m0-0000-4000-8000-000000000000")
    entries = list(MODELS)
    extra = int(os.environ.get("LLM_ARK_DEMO_COUNT", "0") or 0)
    rng = random.Random(7)  # noqa: S311 - synthetic demo data
    owners = ["acme-ai", "northwind", "tidal-labs", "basalt", "kestrel", "fjord-ml", "copperhead", "lattice"]
    families = ["Atlas", "Wren", "Tern", "Quill", "Mosaic", "Harbor", "Vale", "Cinder", "Ridge", "Ember"]
    for i in range(extra):
        size = int(rng.lognormvariate(23.3, 1.2))
        status = rng.choices(["intact", "unverified", "missing", "intact_old"], [0.86, 0.08, 0.02, 0.04])[0]
        entries.append((rng.choice(owners), f"{rng.choice(families)}-{rng.choice([1, 2, 3, 7, 8, 13, 34, 70])}B-"
                        f"{rng.choice(['Instruct', 'Chat', 'Base', 'GGUF', 'AWQ'])}-v{i}",
                        [(rng.randint(5, 600), size)], "intact" if status == "intact_old" else status,
                        {"verified": rng.randint(0, 200), "license": rng.choice(["apache-2.0", "mit", None]),
                         "tags": rng.sample(["chat", "small", "gguf", "reasoning", "code", "vision"], 2)}))
    with db.tx() as conn:
        for owner, name, revisions, status, extra_info in entries:
            repo_id = f"{owner}/{name}"
            added = now - (max([r[0] for r in revisions]) if revisions else 1) * DAY
            upstream_state = "gone" if status == "upstream_gone" else "current"
            cur = conn.execute(
                "INSERT INTO models(repo_id, owner, name, tags, license, gated, private, added_at, upstream_checked_at, "
                "upstream_state, upstream_message) VALUES (?,?,?,?,?,?,0,?,?,?,?)",
                (repo_id, owner, name, json.dumps(extra_info.get("tags", [])), extra_info.get("license"),
                 int(extra_info.get("gated", False)), added, now - 2 * DAY, upstream_state,
                 "Hugging Face no longer lists this repository. Your saved copies are unaffected."
                 if upstream_state == "gone" else "No newer revision on main."),
            )
            model_id = cur.lastrowid
            for index, (days, size) in enumerate(revisions):
                commit = _commit(f"{repo_id}:{index}")
                files = _files_for(size, repo_id)
                size = sum(f["size"] for f in files)
                verified_days = extra_info.get("verified")
                verify_origin = "local"
                verify_result = "intact"
                counts = (len(files), 0, 0)
                verified_at = now - (verified_days or 0) * DAY - 3600 * index
                if status == "missing" and index == len(revisions) - 1:
                    verify_result = "missing"
                    missing = sum(1 for f in files if f["status"] == "missing") or 2
                    counts = (len(files) - missing, missing, 0)
                    verified_at = now - 5 * 3600
                if status == "unverified":
                    verify_origin = "recorded"
                details = {"files": [{"path": f["path"], "status": f["status"], "reason": f["reason"]} for f in files],
                           "problems": [{"path": f["path"], "status": f["status"], "reason": f["reason"]}
                                        for f in files if f["status"] != "verified"],
                           "demo_files": files}
                conn.execute(
                    "INSERT INTO snapshots(model_id, commit_sha, requested_ref, state, rel_path, bytes, file_count, "
                    "license, published_at, resolved_at, verified_at, verify_method, verify_origin, verify_result, "
                    "verify_ok, verify_missing, verify_damaged, verify_details) VALUES "
                    "(?,?,?,'complete',?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (model_id, commit, "main", f"snapshots/{repo_id}/{commit}", size, len(files),
                     extra_info.get("license"), now - days * DAY, now - days * DAY - 60,
                     None if status == "unverified" else verified_at, "full-rehash", verify_origin, verify_result,
                     *counts, json.dumps(details)),
                )
            if status in {"downloading", "failed"}:
                commit = _commit(f"{repo_id}:pending")
                total = extra_info["bytes"]
                files = _files_for(total, repo_id)
                progress = extra_info.get("progress", 0.61)
                done_bytes = int(total * progress)
                acc = 0
                for f in files:
                    if acc + f["size"] <= done_bytes:
                        f["bytes_done"], f["state"] = f["size"], "done"
                    elif acc < done_bytes:
                        f["bytes_done"], f["state"] = done_bytes - acc, "partial"
                    else:
                        f["bytes_done"], f["state"] = 0, "waiting"
                    acc += f["size"]
                plan = {"files": files, "total_bytes": total, "file_count": len(files), "license": extra_info.get("license"),
                        "requested_ref": "main", "resolved_commit": commit,
                        "largest_file": max(files, key=lambda f: f["size"])}
                if status == "downloading":
                    conn.execute(
                        "INSERT INTO jobs(kind, repo_id, commit_sha, requested_ref, state, phase, plan, bytes_total, "
                        "bytes_done, files_total, files_done, rate_bps, eta_seconds, created_at, started_at, updated_at) "
                        "VALUES ('archive',?,?,'main','running','downloading',?,?,?,?,?,?,?,?,?,?)",
                        (repo_id, commit, json.dumps(plan), total, done_bytes, len(files),
                         sum(1 for f in files if f["state"] == "done"), 84_000_000, (total - done_bytes) / 84_000_000,
                         now - 3 * 3600, now - 3 * 3600, now),
                    )
                else:
                    conn.execute(
                        "INSERT INTO jobs(kind, repo_id, commit_sha, requested_ref, state, plan, bytes_total, bytes_done, "
                        "files_total, error_code, error_message, created_at, started_at, finished_at, updated_at) "
                        "VALUES ('archive',?,?,'main','failed',?,?,?,?,?,?,?,?,?,?)",
                        (repo_id, commit, json.dumps(plan), total, int(total * 0.61), len(files), "disk_full",
                         "The archive disk filled up while downloading. The partial download is kept so it can resume; "
                         "free space, then choose Retry download.", now - DAY, now - DAY, now - DAY + 5400, now - DAY + 5400),
                    )
        conn.execute("INSERT INTO settings(key, value) VALUES ('demo_seeded', 'true')")


def demo_storage() -> ArchiveStatus:
    return ArchiveStatus(
        state="ready", headline="Archive ready.", detail="Demo data: nothing here is on disk.", path="/archive",
        mounted=True, writable=True, readable=True, fs_type="fuse.shfs", mount_point="/archive",
        total_bytes=40_000_000_000_000, free_bytes=18_400_000_000_000,
        archive_id="d3m0d3m0-0000-4000-8000-000000000000", expected_id="d3m0d3m0-0000-4000-8000-000000000000",
        label="ModelArchive (demo)", existing_snapshots=None, unraid_user_share=True,
    )
