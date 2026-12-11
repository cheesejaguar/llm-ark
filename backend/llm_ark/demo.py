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
    ("Qwen", "Qwen3-32B-AWQ", [(28, 19_300_000_000)], "intact", {"verified": 3, "license": "apache-2.0", "tags": ["awq"], "hub_tags": ["awq", "base_model:quantized:Qwen/Qwen3-32B"]}),
    ("unsloth", "Llama-3.3-70B-Instruct-GGUF", [(18, 151_000_000_000)], "intact", {"verified": 11, "license": "llama3.3", "tags": ["gguf"], "hub_tags": ["gguf", "base_model:quantized:meta-llama/Llama-3.3-70B-Instruct"], "quants": ["Q4_K_M", "Q5_K_M", "Q8_0"]}),
    ("meta-llama", "Llama-3.1-8B-Instruct", [(300, 16_100_000_000)], "intact", {"verified": 30, "license": "llama3.1", "gated": True, "tags": ["chat"]}),
]

DEMO_DISCOVER_LABS = {"northwind": "Northwind Labs", "tidal-labs": "Tidal Labs", "kestrel": "Kestrel AI"}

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


def _files_for(total: int, seed: str, status_override: list | None = None) -> list[dict]:
    if seed.endswith("-GGUF"):
        quants = status_override or ["Q4_K_M", "Q8_0"]
        stem = seed.split("/")[-1][: -len("-GGUF")]
        share = total // max(len(quants), 1)
        files = [{"path": f"{stem}-{q}.gguf", "size": share} for q in quants]
        files += [{"path": "README.md", "size": 9_000}, {"path": ".gitattributes", "size": 1_600}]
        for f in files:
            f.update(status="verified", sha256=hashlib.sha256((seed + f["path"]).encode()).hexdigest(),
                     hub_hash=hashlib.sha256((seed + f["path"]).encode()).hexdigest(), hub_hash_kind="lfs-sha256",
                     reason=None)
        return files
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
                files = _files_for(size, repo_id, extra_info.get("quants"))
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
    _seed_taxonomy(db, entries)
    _seed_discover(db, now)


def _seed_taxonomy(db: Database, entries) -> None:
    from .taxonomy import classify

    for owner, name, _revisions, _status, extra_info in entries:
        repo_id = f"{owner}/{name}"
        files = [{"path": f["path"], "size": f["size"]} for f in _files_for(10_000_000_000, repo_id, extra_info.get("quants"))]
        dtype = None if extra_info.get("hub_tags") else "bfloat16"
        taxon = classify(repo_id, tags=extra_info.get("hub_tags"), files=files, torch_dtype=dtype).to_json()
        db.execute("UPDATE models SET taxonomy = ? WHERE repo_id = ?", (json.dumps(taxon), repo_id))


def _item(repo_id, days, downloads, likes, trending, params, *, pipeline="text-generation", tags=(), gated=False):
    now = time.time()
    return {"repo_id": repo_id, "author": repo_id.split("/")[0], "created_at": now - days * DAY,
            "last_modified": now - days * DAY / 2, "downloads": downloads, "likes": likes, "trending": trending,
            "pipeline": pipeline, "library": "transformers", "gated": gated, "params": params, "license": "apache-2.0",
            "tags": list(tags)}


def _seed_discover(db: Database, now: float) -> None:
    """Synthetic Discover lists (fictional labs), shown under the Demo data banner."""
    trending = [
        _item("northwind/Tern-2-32B-Instruct", 4, 1_400_000, 2100, 310.0, 32_500_000_000),
        _item("tidal-labs/Ebb-4-8B", 9, 860_000, 1300, 240.0, 8_000_000_000),
        _item("kestrel/Kestrel-V2-70B", 2, 210_000, 900, 220.0, 70_600_000_000, gated=True),
        _item("northwind/Tern-2-32B-Instruct-GGUF", 3, 520_000, 400, 180.0, None,
              tags=["gguf", "base_model:quantized:northwind/Tern-2-32B-Instruct"]),
        _item("tidal-labs/Ebb-4-VL-12B", 6, 150_000, 640, 160.0, 12_200_000_000, pipeline="image-text-to-text"),
        _item("basalt/Basalt-Coder-3-14B", 20, 330_000, 520, 120.0, 14_700_000_000),
        _item("fjord-ml/Qwen3-32B-Abliterated", 12, 90_000, 300, 95.0, 32_800_000_000,
              tags=["base_model:finetune:Qwen/Qwen3-32B"]),
        _item("kestrel/Kestrel-V2-405B", 2, 40_000, 610, 90.0, 405_000_000_000, gated=True),
        _item("copperhead/Viper-1-3B", 30, 1_100_000, 880, 70.0, 3_100_000_000),
    ]
    popular = sorted(trending, key=lambda i: i["downloads"], reverse=True) + [
        _item("basalt/Basalt-2-7B-Instruct", 200, 4_800_000, 3100, 20.0, 7_200_000_000)]
    quant = [
        _item("fjord-ml/Qwen3-32B-GGUF", 5, 120_000, 210, 40.0, None, tags=["gguf", "base_model:quantized:Qwen/Qwen3-32B"]),
        _item("mosaic-quants/Qwen3-32B-EXL2", 11, 8_000, 40, 6.0, None, tags=["exl2", "base_model:quantized:Qwen/Qwen3-32B"]),
        _item("fjord-ml/Llama-3.1-8B-Instruct-MLX", 25, 30_000, 80, 3.0, None,
              tags=["mlx", "base_model:quantized:meta-llama/Llama-3.1-8B-Instruct"]),
    ]
    lists = {"trending:text-generation": [i for i in trending if i["pipeline"] == "text-generation"],
             "trending:image-text-to-text": [i for i in trending if i["pipeline"] != "text-generation"],
             "popular:text-generation": [i for i in popular if i["pipeline"] == "text-generation"],
             "popular:image-text-to-text": [i for i in popular if i["pipeline"] != "text-generation"],
             "quant:Qwen/Qwen3-32B": quant[:2], "quant:meta-llama/Llama-3.1-8B-Instruct": quant[2:]}
    for owner in ("northwind", "tidal-labs", "kestrel"):
        items = [i for i in trending + popular if i["author"] == owner]
        lists[f"lab-new:{owner}"] = items
        lists[f"lab-top:{owner}"] = items
    for key, items in lists.items():
        db.execute("INSERT OR REPLACE INTO discover_cache(key, fetched_at, payload) VALUES (?, ?, ?)",
                   (key, now - 2 * 3600, json.dumps(items)))
    for owner in ("northwind", "Qwen"):
        db.execute("INSERT OR IGNORE INTO lab_follows(owner, followed_at) VALUES (?, ?)", (owner, now))


def demo_storage() -> ArchiveStatus:
    return ArchiveStatus(
        state="ready", headline="Archive ready.", detail="Demo data: nothing here is on disk.", path="/archive",
        mounted=True, writable=True, readable=True, fs_type="fuse.shfs", mount_point="/archive",
        total_bytes=40_000_000_000_000, free_bytes=18_400_000_000_000,
        archive_id="d3m0d3m0-0000-4000-8000-000000000000", expected_id="d3m0d3m0-0000-4000-8000-000000000000",
        label="ModelArchive (demo)", existing_snapshots=None, unraid_user_share=True,
    )
