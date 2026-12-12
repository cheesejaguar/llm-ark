"""Discover: what is new and popular on Hugging Face, ranked for this archive.

Channels (like an Overseerr for models):
  for-you        explainable recommendations built from the channels below and your archive
  trending       Hub trending score (text and vision-language models)
  popular        most downloaded in the last 30 days
  quantizations  new quantized uploads of releases you keep
  lab:<owner>    one publisher's most popular and newest models

Privacy and safety: requests are anonymous (the saved token is never sent), go only to the
configured Hub through the outbound policy, happen when Discover is opened or refreshed (no
background polling), and are cached for six hours. Listing data is untrusted: repo IDs are
validated and only names, numbers and tags are shown; nothing remote is rendered as HTML or
loaded as an image.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass

from .db import Database
from .layout import LayoutError, validate_repo_id
from .taxonomy import LABS, classify, lab_name

log = logging.getLogger("llm_ark.discover")

TTL = 6 * 3600
EXPAND = ["downloads", "likes", "trendingScore", "createdAt", "lastModified", "pipeline_tag", "tags", "gated",
          "safetensors", "library_name"]
PIPELINES = ("text-generation", "image-text-to-text")
MAX_LAB_CHANNELS = 12
MAX_QUANT_RELEASES = 10


class DiscoverError(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _epoch(value) -> float | None:
    if value is None:
        return None
    if hasattr(value, "timestamp"):
        return value.timestamp()
    from .layout import parse_iso

    return parse_iso(str(value))


def normalize(info) -> dict | None:
    repo_id = getattr(info, "id", None) or getattr(info, "modelId", None)
    try:
        validate_repo_id(str(repo_id))
    except LayoutError:
        return None
    tags = [t for t in (getattr(info, "tags", None) or []) if isinstance(t, str)][:80]
    st = getattr(info, "safetensors", None)
    params = getattr(st, "total", None) if st is not None else None
    license_ = next((t.split(":", 1)[1] for t in tags if t.startswith("license:")), None)
    gated = getattr(info, "gated", False)
    return {
        "repo_id": str(repo_id),
        "author": str(repo_id).split("/")[0],
        "created_at": _epoch(getattr(info, "created_at", None)),
        "last_modified": _epoch(getattr(info, "last_modified", None)),
        "downloads": int(getattr(info, "downloads", 0) or 0),
        "likes": int(getattr(info, "likes", 0) or 0),
        "trending": float(getattr(info, "trending_score", 0) or 0),
        "pipeline": getattr(info, "pipeline_tag", None),
        "library": getattr(info, "library_name", None),
        "gated": bool(gated) and gated is not False,
        "params": int(params) if isinstance(params, (int, float)) and params > 0 else None,
        "license": license_[:60] if license_ else None,
        "tags": tags,
    }


@dataclass
class Fetch:
    key: str
    kwargs: dict
    limit: int


def channel_fetches(db: Database, channel: str) -> list[Fetch]:
    if channel == "trending":
        return [Fetch(f"trending:{p}", {"sort": "trendingScore", "pipeline_tag": p}, 60 if p == PIPELINES[0] else 30)
                for p in PIPELINES]
    if channel == "popular":
        return [Fetch(f"popular:{p}", {"sort": "downloads", "pipeline_tag": p}, 60 if p == PIPELINES[0] else 30)
                for p in PIPELINES]
    if channel.startswith("lab:"):
        owner = channel[4:]
        return [Fetch(f"lab-new:{owner}", {"author": owner, "sort": "createdAt"}, 30),
                Fetch(f"lab-top:{owner}", {"author": owner, "sort": "downloads"}, 30)]
    if channel == "quantizations":
        return [Fetch(f"quant:{rid}", {"filter": f"base_model:quantized:{rid}", "sort": "downloads"}, 10)
                for rid in kept_releases(db)[:MAX_QUANT_RELEASES]]
    if channel == "for-you":
        fetches = channel_fetches(db, "trending") + channel_fetches(db, "popular")
        for owner in follows(db)[:MAX_LAB_CHANNELS]:
            fetches.append(Fetch(f"lab-new:{owner}", {"author": owner, "sort": "createdAt"}, 30))
        return fetches
    raise DiscoverError("unknown_channel", "Unknown channel.", 404)


def kept_releases(db: Database) -> list[str]:
    from .catalog import taxonomy_of

    rows = db.query("SELECT m.* FROM models m WHERE m.private=0 AND EXISTS (SELECT 1 FROM snapshots s WHERE s.model_id = m.id "
                    "AND s.state = 'complete') ORDER BY m.added_at DESC")
    private = {r["repo_id"].casefold() for r in db.query("SELECT repo_id FROM models WHERE private=1")}
    seen: dict[str, None] = {}
    for row in rows:
        rid = taxonomy_of(row)["release_id"]
        try:
            validate_repo_id(rid)
        except LayoutError:
            continue
        if rid.casefold() not in private:
            seen[rid] = None
    return list(seen)


def follows(db: Database) -> list[str]:
    return [r["owner"] for r in db.query("SELECT owner FROM lab_follows ORDER BY followed_at")]


# Cache and refresh ----------------------------------------------------------------------------------------


class Discover:
    def __init__(self, db: Database, broker, hub_endpoint: str, demo: bool = False):
        self.db = db
        self.broker = broker
        self.endpoint = hub_endpoint
        self.demo = demo
        self._lock = threading.Lock()
        self._refreshing: set[str] = set()
        self._failed_at: dict[str, float] = {}
        self.last_error: dict | None = None

    def enabled(self) -> bool:
        return bool(self.db.get_setting("discover_enabled", True))

    def cached(self, key: str) -> tuple[list[dict] | None, float | None]:
        row = self.db.one("SELECT fetched_at, payload FROM discover_cache WHERE key = ?", (key,))
        if row is None:
            return None, None
        try:
            return json.loads(row["payload"]), row["fetched_at"]
        except json.JSONDecodeError:
            return None, None

    def _fetch(self, f: Fetch) -> list[dict]:
        from huggingface_hub import HfApi

        api = HfApi(endpoint=self.endpoint)
        out = []
        iterator = api.list_models(**f.kwargs, limit=f.limit, expand=EXPAND, token=False)
        for info in iterator:
            item = normalize(info)
            if item:
                out.append(item)
            if len(out) >= f.limit:
                break
        return out

    def refresh(self, fetches: list[Fetch], *, wait: bool = False) -> None:
        if self.demo or not fetches:
            return
        with self._lock:
            todo = [f for f in fetches if f.key not in self._refreshing]
            self._refreshing.update(f.key for f in todo)
        if not todo:
            return

        def work():
            failed = None
            try:
                for f in todo:
                    try:
                        items = self._fetch(f)
                    except Exception as exc:  # noqa: BLE001 - classified below, cache kept
                        from .hub import _classify

                        err = _classify(exc, None, False)
                        failed = {"code": err.code, "message": err.message, "at": time.time()}
                        log.info("discover fetch %s failed: %s", f.key, err.code)
                        for g in todo:
                            self._failed_at[g.key] = time.time()
                        if err.code in {"hub_unreachable", "blocked_destination"}:
                            break
                        continue
                    self._failed_at.pop(f.key, None)
                    self.db.execute(
                        "INSERT INTO discover_cache(key, fetched_at, payload) VALUES (?, ?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET fetched_at = excluded.fetched_at, payload = excluded.payload",
                        (f.key, time.time(), json.dumps(items)),
                    )
            finally:
                self.last_error = failed
                with self._lock:
                    self._refreshing.difference_update(f.key for f in todo)
                self.broker.publish("discover", ok=failed is None)

        if wait:
            work()
        else:
            threading.Thread(target=work, name="llm-ark-discover", daemon=True).start()

    def gather(self, channel: str, *, force: bool = False) -> dict:
        if not self.enabled():
            return {"channel": channel, "items": [], "enabled": False, "fetched_at": None, "stale": False,
                    "refreshing": False, "error": None}
        fetches = channel_fetches(self.db, channel)
        lists, times = {}, []
        stale = []
        expired_any = False
        for f in fetches:
            items, at = self.cached(f.key)
            lists[f.key] = items or []
            if at:
                times.append(at)
            expired = at is None or time.time() - at > TTL
            expired_any |= expired
            backing_off = time.time() - self._failed_at.get(f.key, 0) < 60
            if force or (expired and not backing_off):
                stale.append(f)
        if stale and not self.demo:
            self.refresh(stale)
        with self._lock:
            refreshing = any(f.key in self._refreshing for f in fetches)
        return {"lists": lists, "fetched_at": min(times) if times else None,
                "stale": expired_any, "refreshing": refreshing, "error": self.last_error}


# Annotation and ranking -----------------------------------------------------------------------------------


def _version_tuple(v: str) -> tuple:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums[:3]) if nums else ()


def archive_context(db: Database) -> dict:
    from .catalog import taxonomy_of

    saved, queued, releases, families = set(), set(), {}, {}
    for row in db.query("SELECT m.*, (SELECT COUNT(*) FROM snapshots s WHERE s.model_id = m.id AND s.state = 'complete') n "
                        "FROM models m"):
        t = taxonomy_of(row)
        if row["n"]:
            saved.add(row["repo_id"])
            releases.setdefault(t["release_id"], []).append(row["repo_id"])
            families.setdefault((t["lab"], t["family"]), []).append(t["version"])
    for row in db.query("SELECT repo_id FROM jobs WHERE kind='archive' AND state IN ('queued','running')"):
        queued.add(row["repo_id"])
    dismissed = {r["repo_id"] for r in db.query("SELECT repo_id FROM discover_dismissed")}
    return {"saved": saved, "queued": queued, "releases": releases, "families": families, "dismissed": dismissed,
            "follows": set(follows(db))}


def annotate(item: dict, ctx: dict) -> dict:
    t = classify(item["repo_id"], tags=item["tags"])
    out = {k: v for k, v in item.items() if k != "tags"}
    out["taxonomy"] = {"lab": t.lab, "lab_name": t.lab_name, "family": t.family, "version": t.version,
                       "release_id": t.release_id, "release_label": t.release_label, "quant_kind": t.quant_kind,
                       "base_relation": t.base_relation, "base_model": t.base_model}
    if item["repo_id"] in ctx["saved"]:
        state = "saved"
    elif item["repo_id"] in ctx["queued"]:
        state = "queued"
    elif t.release_id in ctx["releases"]:
        state = "release_saved"
    else:
        state = "new"
    out["archive_state"] = state
    out["release_saved_as"] = ctx["releases"].get(t.release_id, [])[:3]
    out["size_estimate"] = int(item["params"] * 2) if item.get("params") else None  # BF16 bytes, an estimate
    out["followed"] = t.lab in ctx["follows"]
    return out


def rank_for_you(lists: dict[str, list[dict]], ctx: dict, free_bytes: int | None, limit: int = 30) -> list[dict]:
    trending = [i for k, v in lists.items() if k.startswith("trending:") for i in v]
    trending.sort(key=lambda i: i["trending"], reverse=True)
    trend_rank = {i["repo_id"]: n for n, i in enumerate(trending)}
    pool: dict[str, dict] = {}
    for items in lists.values():
        for i in items:
            pool.setdefault(i["repo_id"], i)
    now = time.time()
    scored = []
    for repo_id, item in pool.items():
        if repo_id in ctx["saved"] or repo_id in ctx["queued"] or repo_id in ctx["dismissed"]:
            continue
        a = annotate(item, ctx)
        tax = a["taxonomy"]
        if tax["base_relation"] == "quantized":
            continue  # quantized uploads are surfaced under their release, not as new models
        if a["archive_state"] == "release_saved":
            continue
        reasons: list[tuple[float, str]] = []
        score = 0.0
        if repo_id in trend_rank:
            pos = trend_rank[repo_id]
            w = 3.0 * (1 - pos / max(len(trending), 1))
            score += w
            reasons.append((w, f"Trending #{pos + 1} on Hugging Face"))
        if item["downloads"]:
            w = min(1.2, math.log10(item["downloads"] + 1) / 6)
            score += w
            if item["downloads"] >= 100_000:
                reasons.append((w, f"{_compact(item['downloads'])} downloads this month"))
        score += min(0.6, math.log10(item["likes"] + 1) / 6)
        age_days = (now - item["created_at"]) / 86400 if item.get("created_at") else None
        if age_days is not None and age_days <= 14:
            score += 0.8
            reasons.append((0.8, "Released in the last two weeks"))
        elif age_days is not None and age_days <= 60:
            score += 0.3
        if a["followed"]:
            score += 1.2
            reasons.append((1.2, f"From {tax['lab_name']}, a lab you follow"))
        if tax["base_relation"] in ("finetune", "adapter", "merge") and tax["base_model"] in ctx["releases"]:
            score += 0.4
            reasons.append((0.4, f"Fine-tune of {tax['base_model']}, which you keep"))
        kept_versions = ctx["families"].get((tax["lab"], tax["family"]))
        if kept_versions:
            newer = [v for v in kept_versions if _version_tuple(v) and _version_tuple(tax["version"]) > _version_tuple(v)]
            if newer:
                score += 1.0
                reasons.append((1.0, f"Newer than {tax['family']} {max(newer, key=_version_tuple)} in your archive"))
            else:
                score += 0.5
                reasons.append((0.5, f"You keep other {tax['family']} models"))
        if a["size_estimate"] and free_bytes is not None and a["size_estimate"] > free_bytes:
            score -= 0.6
            reasons.append((0.1, "Probably larger than your free space"))
        if item.get("gated"):
            reasons.append((0.05, "Gated: request access on Hugging Face first"))
        a["score"] = round(score, 3)
        a["reasons"] = [r for _, r in sorted(reasons, key=lambda x: -x[0])][:3]
        scored.append(a)
    scored.sort(key=lambda a: a["score"], reverse=True)
    return scored[:limit]


def _compact(n: int) -> str:
    for unit, div in (("M", 1_000_000), ("k", 1_000)):
        if n >= div:
            value = n / div
            return f"{value:.1f}{unit}" if value < 10 else f"{value:.0f}{unit}"
    return str(n)


def channel_items(channel: str, lists: dict[str, list[dict]], ctx: dict, free_bytes: int | None) -> list[dict]:
    if channel == "for-you":
        return rank_for_you(lists, ctx, free_bytes)
    merged: dict[str, dict] = {}
    for items in lists.values():
        for i in items:
            merged.setdefault(i["repo_id"], i)
    items = [i for i in merged.values() if i["repo_id"] not in ctx["dismissed"]]
    if channel == "trending":
        items.sort(key=lambda i: i["trending"], reverse=True)
    elif channel == "popular":
        items.sort(key=lambda i: i["downloads"], reverse=True)
    elif channel == "quantizations":
        items = [i for i in items if i["repo_id"] not in ctx["saved"]]
        items.sort(key=lambda i: (i.get("created_at") or 0), reverse=True)
    elif channel.startswith("lab:"):
        items.sort(key=lambda i: (i.get("created_at") or 0), reverse=True)
    out = [annotate(i, ctx) for i in items[:60]]
    for a in out:
        reasons = []
        if channel == "quantizations" and a["release_saved_as"]:
            reasons.append(f"{a['taxonomy']['quant_kind']} build of {a['taxonomy']['release_id']}, which you keep")
        a["reasons"] = reasons
    return out


def labs_directory(db: Database) -> list[dict]:
    from .catalog import taxonomy_of

    counts: dict[str, int] = {}
    for row in db.query("SELECT m.* FROM models m WHERE EXISTS (SELECT 1 FROM snapshots s WHERE s.model_id = m.id "
                        "AND s.state = 'complete')"):
        lab = taxonomy_of(row)["lab"]
        counts[lab] = counts.get(lab, 0) + 1
    followed = set(follows(db))
    seen: list[str] = []  # publishers of originals currently trending or popular (from the cache only)
    for row in db.query("SELECT payload FROM discover_cache WHERE key LIKE 'trending:%' OR key LIKE 'popular:%'"):
        try:
            items = json.loads(row["payload"])
        except json.JSONDecodeError:
            continue
        for item in items:
            t = classify(item["repo_id"], tags=item.get("tags"))
            if t.base_relation != "quantized":
                seen.append(t.lab)
    curated = [o for o in LABS if o not in {"facebook", "THUDM", "CohereForAI"}]
    owners = list(dict.fromkeys([*followed, *counts, *curated, *seen]))
    return [{"owner": o, "name": lab_name(o), "followed": o in followed, "in_archive": counts.get(o, 0)} for o in owners]
