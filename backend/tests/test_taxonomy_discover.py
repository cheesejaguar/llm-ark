"""Lab → family → version → release → quantization grouping, and the Discover feed."""

from __future__ import annotations

import json
import time

import pytest

from fakehub import tiny_model_files
from llm_ark.taxonomy import classify, parse_name

GOOD_TOKEN = "hf_" + "D" * 34


@pytest.mark.parametrize("name,expected", [
    ("Llama-3.3-70B-Instruct", ("Llama", "3.3", "70B Instruct")),
    ("Qwen3-30B-A3B", ("Qwen", "3", "30B A3B")),
    ("gemma-3-27b-it", ("Gemma", "3", "27B it")),
    ("Mistral-Small-3.2-24B-Instruct-2506", ("Mistral Small", "3.2", "24B Instruct 2506")),
    ("DeepSeek-V3.1", ("DeepSeek", "V3.1", "base")),
    ("Kimi-K2-Instruct", ("Kimi", "K2", "Instruct")),
    ("Qwen_Qwen3-30B-A3B-GGUF", ("Qwen", "3", "30B A3B")),
    ("Llama-3.1-8B-Instruct-GGUF", ("Llama", "3.1", "8B Instruct")),
    ("Mixtral-8x7B-Instruct-v0.1", ("Mixtral", "0.1", "8x7B Instruct")),
])
def test_parse_names(name, expected):
    assert parse_name(name) == expected


def test_quantized_upload_folds_onto_its_release():
    t = classify("bartowski/Qwen_Qwen3-30B-A3B-GGUF", tags=["gguf", "base_model:quantized:Qwen/Qwen3-30B-A3B"],
                 files=[{"path": "Qwen3-30B-A3B-Q4_K_M.gguf", "size": 18}, {"path": "Qwen3-30B-A3B-Q8_0.gguf", "size": 32}])
    assert (t.lab, t.lab_name, t.family, t.version, t.release_id) == ("Qwen", "Qwen (Alibaba)", "Qwen", "3", "Qwen/Qwen3-30B-A3B")
    assert t.quant_kind == "GGUF" and set(t.quant_levels) == {"Q4_K_M", "Q8_0"} and t.base_relation == "quantized"
    finetune = classify("someone/Qwen3-32B-roleplay", tags=["base_model:finetune:Qwen/Qwen3-32B"])
    assert finetune.release_id == "someone/Qwen3-32B-roleplay" and finetune.base_relation == "finetune"
    original = classify("Qwen/Qwen3-32B", torch_dtype="bfloat16")
    assert original.quant_kind == "original" and original.quant_levels == ["BF16"]
    manual = classify("Qwen/Qwen3-32B", override={"family": "Qwen Max"})
    assert manual.family == "Qwen Max" and manual.source == "manual"


def _add_family(hub):
    base = hub.add_repo("acme/Atlas-3-8B", downloads=50_000, likes=300, trending=20, created_at="2026-10-01T00:00:00Z")
    base.add_commit(tiny_model_files("atlas3"))
    gguf_files = dict(tiny_model_files("atlas3-gguf"))
    for name in [k for k in gguf_files if k.endswith(".safetensors")]:
        gguf_files.pop(name)
    gguf_files["Atlas-3-8B-Q4_K_M.gguf"] = b"q4" * 1000
    gguf_files["Atlas-3-8B-Q8_0.gguf"] = b"q8" * 2000
    gguf_files["README.md"] = b"---\nbase_model: acme/Atlas-3-8B\nlibrary_name: gguf\n---\n# GGUF build\n"
    quant = hub.add_repo("quantco/Atlas-3-8B-GGUF", extra_tags=["gguf", "base_model:quantized:acme/Atlas-3-8B"],
                         downloads=9_000, created_at="2026-11-20T00:00:00Z")
    quant.add_commit(gguf_files)
    return base, quant


def test_library_groups_quantizations_and_supports_overrides(ready_ark, hub, dirs):
    _add_family(hub)
    for repo in ("acme/Atlas-3-8B", "quantco/Atlas-3-8B-GGUF"):
        _, job = ready_ark.archive(repo)
        assert job["state"] == "succeeded", job
    models = {m["repo_id"]: m for m in ready_ark.get("/api/library").json()["models"]}
    base, quant = models["acme/Atlas-3-8B"]["taxonomy"], models["quantco/Atlas-3-8B-GGUF"]["taxonomy"]
    assert base["release_id"] == quant["release_id"] == "acme/Atlas-3-8B"
    assert (quant["lab"], quant["family"], quant["version"], quant["release_label"]) == ("acme", "Atlas", "3", "8B")
    assert quant["quant_kind"] == "GGUF" and set(quant["quant_levels"]) == {"Q4_K_M", "Q8_0"}
    detail = ready_ark.get("/api/models/acme/Atlas-3-8B").json()
    assert [s["repo_id"] for s in detail["siblings"]] == ["quantco/Atlas-3-8B-GGUF"]
    r = ready_ark.req("PUT", "/api/models/acme/Atlas-3-8B/grouping", json={"family": "Atlas Pro", "version": "3"})
    assert r.status_code == 200 and r.json()["taxonomy"]["family"] == "Atlas Pro"
    assert r.json()["taxonomy"]["source"] == "manual"
    mirrored = json.loads((dirs["archive"] / ".llm-ark" / "grouping-overrides.json").read_text())
    assert mirrored["overrides"]["acme/Atlas-3-8B"]["family"] == "Atlas Pro"
    assert ready_ark.req("DELETE", "/api/models/acme/Atlas-3-8B/grouping").json()["taxonomy"]["family"] == "Atlas"
    # appdata lost: grouping is rebuilt from the archived README front matter, offline
    from llm_ark import catalog

    ready_ark.state.db.execute("UPDATE models SET taxonomy = NULL")
    catalog.backfill_taxonomy(ready_ark.state.db, dirs["archive"])
    models = {m["repo_id"]: m for m in ready_ark.get("/api/library").json()["models"]}
    assert models["quantco/Atlas-3-8B-GGUF"]["taxonomy"]["release_id"] == "acme/Atlas-3-8B"
    assert models["quantco/Atlas-3-8B-GGUF"]["taxonomy"]["source"] == "card"


def _discover_hub(hub):
    hub.add_repo("acme/Atlas-4-8B", downloads=400_000, likes=900, trending=95,
                 created_at=time.strftime("%Y-%m-%dT00:00:00Z", time.gmtime(time.time() - 3 * 86400)), params=8_000_000_000)
    hub.add_repo("blue/Wren-2-14B", downloads=2_000_000, likes=2000, trending=80, created_at="2026-09-01T00:00:00Z")
    hub.add_repo("blue/Wren-2-14B-GGUF", extra_tags=["gguf", "base_model:quantized:blue/Wren-2-14B"], downloads=800_000,
                 trending=70)
    hub.add_repo("acme/Atlas-3-8B-AWQ", extra_tags=["awq", "base_model:quantized:acme/Atlas-3-8B"], downloads=1_000,
                 created_at="2026-12-01T00:00:00Z")
    hub.add_repo("vision/Lens-1-7B", pipeline="image-text-to-text", trending=60, downloads=50_000)
    hub.add_repo("big/Titan-1-400B", trending=40, downloads=10_000, params=400_000_000_000, gated=True)


def wait_discover(ark, channel, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = ark.get(f"/api/discover?channel={channel}").json()
        if not body["refreshing"] and body["fetched_at"]:
            return body
        time.sleep(0.1)
    raise AssertionError(f"discover {channel} did not refresh: {body}")


def test_discover_channels_rank_and_explain(ready_ark, hub):
    _add_family(hub)
    _discover_hub(hub)
    ready_ark.archive("acme/Atlas-3-8B")
    trending = wait_discover(ready_ark, "trending")
    ids = [i["repo_id"] for i in trending["items"]]
    assert ids[0] == "acme/Atlas-4-8B" and "vision/Lens-1-7B" in ids
    saved = next(i for i in trending["items"] if i["repo_id"] == "acme/Atlas-3-8B")
    assert saved["archive_state"] == "saved"
    popular = wait_discover(ready_ark, "popular")
    assert popular["items"][0]["repo_id"] == "blue/Wren-2-14B"
    assert ready_ark.req("PUT", "/api/labs/acme/follow").status_code == 200
    labs = {lab["owner"]: lab for lab in ready_ark.get("/api/discover/labs").json()["labs"]}
    assert labs["acme"]["followed"] and labs["acme"]["in_archive"] == 1 and labs["meta-llama"]["name"] == "Meta"
    ready_ark.post("/api/discover/refresh", json={"channel": "for-you"})
    foryou = wait_discover(ready_ark, "for-you")
    by_id = {i["repo_id"]: i for i in foryou["items"]}
    assert "acme/Atlas-3-8B" not in by_id, "already archived"
    assert "blue/Wren-2-14B-GGUF" not in by_id, "quantized uploads fold under their release"
    atlas4 = by_id["acme/Atlas-4-8B"]
    assert foryou["items"][0]["repo_id"] == "acme/Atlas-4-8B"
    assert any("Trending #1" in r for r in atlas4["reasons"])
    assert any("a lab you follow" in r for r in atlas4["reasons"]) or any("Newer than Atlas 3" in r for r in atlas4["reasons"])
    assert atlas4["size_estimate"] == 16_000_000_000
    assert any("Gated" in r for r in by_id["big/Titan-1-400B"]["reasons"])
    quants = wait_discover(ready_ark, "quantizations")
    assert [i["repo_id"] for i in quants["items"]] == ["acme/Atlas-3-8B-AWQ", "quantco/Atlas-3-8B-GGUF"]
    assert "which you keep" in quants["items"][0]["reasons"][0]
    lab = wait_discover(ready_ark, "lab:blue")
    assert {i["repo_id"] for i in lab["items"]} == {"blue/Wren-2-14B", "blue/Wren-2-14B-GGUF"}
    ready_ark.post("/api/discover/dismiss", json={"repo_id": "acme/Atlas-4-8B"})
    assert "acme/Atlas-4-8B" not in [i["repo_id"] for i in ready_ark.get("/api/discover?channel=for-you").json()["items"]]
    ready_ark.req("DELETE", "/api/discover/dismiss/acme/Atlas-4-8B")
    assert "acme/Atlas-4-8B" in [i["repo_id"] for i in ready_ark.get("/api/discover?channel=for-you").json()["items"]]


def test_discover_is_anonymous_cached_and_honest_offline(ready_ark, hub):
    _discover_hub(hub)
    hub.tokens[GOOD_TOKEN] = {"name": "alice", "auth": {"accessToken": {"role": "read"}}}
    ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
    first = wait_discover(ready_ark, "trending")
    assert first["items"]
    listing = [(m, p, authed) for (m, p, authed) in hub.requests if p.startswith("/api/models?")]
    assert listing and not any(authed for (_, _, authed) in listing), "Discover never sends the saved token"
    count = len(listing)
    again = ready_ark.get("/api/discover?channel=trending").json()
    assert again["fetched_at"] == first["fetched_at"]
    assert len([1 for (_, p, _) in hub.requests if p.startswith("/api/models?")]) == count, "served from cache"
    hub.stop()
    ready_ark.post("/api/discover/refresh", json={"channel": "trending"})
    deadline = time.time() + 10
    while time.time() < deadline:
        body = ready_ark.get("/api/discover?channel=trending").json()
        if not body["refreshing"] and body["error"]:
            break
        time.sleep(0.1)
    assert body["error"]["code"] == "hub_unreachable"
    assert body["items"], "the last good list stays visible while Hugging Face is unreachable"


def test_discover_can_be_turned_off_and_rejects_bad_channels(ready_ark, hub):
    _discover_hub(hub)
    assert ready_ark.req("PUT", "/api/settings/discover", json={"enabled": False}).status_code == 200
    before = len(hub.requests)
    body = ready_ark.get("/api/discover?channel=trending").json()
    assert body["enabled"] is False and body["items"] == []
    time.sleep(0.3)
    assert len(hub.requests) == before, "no Hub traffic while Discover is off"
    assert ready_ark.get("/api/discover?channel=evil").status_code == 404
    assert ready_ark.get("/api/discover?channel=lab:..").status_code == 404
    assert ready_ark.req("PUT", "/api/labs/..%2Fetc/follow").status_code in (400, 404)
