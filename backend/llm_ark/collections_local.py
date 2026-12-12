"""Read-only inventory of local weights. Only server-generated plans reach the worker."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections import defaultdict
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .layout import LayoutError, _validate_rel, directory_fd, validate_repo_id
from .storage import is_distinct_mount

LOCAL_REF = ":local:"
MAX_ENTRIES = 50000
MAX_GROUPS = 500
MAX_FILES = 5000
WEIGHTS = (".gguf", ".safetensors", ".bin", ".onnx", ".pt", ".pth")
METADATA = {"tokenizer.json", "tokenizer_config.json", "config.json", "tokenizer.model", "readme.md",
            "generation_config.json", "special_tokens_map.json", "vocab.json", "merges.txt", "license",
            "model.safetensors.index.json", "chat_template.jinja", "license.md", "license.txt"}


def available(settings) -> bool:
    root = settings.import_dir
    try:
        if not root or not root.is_absolute() or root.is_symlink() or not root.is_dir():
            return False
        for other in (settings.archive_dir, settings.config_dir, settings.export_dir):
            if other and (root.resolve().is_relative_to(other.resolve()) or other.resolve().is_relative_to(root.resolve())
                          or (other.exists() and root.samefile(other))):
                return False
        return os.access(root, os.R_OK | os.X_OK) and (
            settings.allow_non_mount_archive or
            (is_distinct_mount(root) and bool(os.statvfs(root).f_flag & os.ST_RDONLY)))
    except OSError:
        return False


@contextmanager
def source_file(root: Path, rel: str):
    """Anchor all components, including cached blob paths, to the approved read-only tree."""
    safe_parts = rel.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in safe_parts):
        raise LayoutError("Invalid import path")
    with ExitStack() as stack:
        folder = stack.enter_context(directory_fd(root))
        for part in safe_parts[:-1]:
            folder = stack.enter_context(directory_fd(Path(part), parent=folder))
        fd = os.open(safe_parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        handle = stack.enter_context(os.fdopen(fd, "rb"))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise LayoutError("Only regular files can be imported.")
        yield handle


def _id(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:40]


def inventory(root: Path) -> tuple[list[dict], bool]:
    groups = defaultdict(list)
    found = {}
    seen = 0
    limited = False

    def visit(folder, prefix):
        nonlocal seen, limited
        with os.scandir(folder) as entries:
            for entry in entries:
                seen += 1
                if seen > MAX_ENTRIES or len(groups) > MAX_GROUPS:
                    limited = True
                    return
                name = entry.name
                if any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in name) or "\\" in name:
                    continue
                parts = [*prefix, name]
                if name.startswith(".") and name != ".gitattributes":
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if name == "blobs":
                            continue
                        if len(parts) >= 16:
                            limited = True
                            continue
                        with directory_fd(Path(name), parent=folder) as sub:
                            visit(sub, parts)
                        continue
                    rel = "/".join(parts)
                    hf = re.fullmatch(r"(.*?models--([^/]+)--([^/]+))/snapshots/([0-9a-f]{40})/(.+)", rel)
                    if hf:
                        base, owner, model, commit, path = hf.groups()
                        repo = f"{owner}/{model}"
                        validate_repo_id(repo)
                        digest = None
                        if entry.is_symlink():
                            # HF caches use relative links into this repository's own blobs directory.
                            link = os.readlink(name, dir_fd=folder)
                            blob = link.split("/")[-1]
                            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", blob):
                                continue
                            rel = f"{base}/blobs/{blob}"
                            if os.path.normpath(os.path.join(*prefix, link)) != rel:
                                continue
                            digest = blob
                        record(("Hugging Face", f"{repo} @ {commit[:12]}", repo, commit), path, rel, digest)
                    elif entry.is_file(follow_symlinks=False) and "manifests" in prefix:
                        index = prefix.index("manifests")
                        with source_file(root, rel) as f:
                            doc = json.loads(f.read(1024 * 1024))
                        if not isinstance(doc, dict) or not isinstance(doc.get("layers"), list):
                            continue
                        label = "/".join(parts[index + 1:])
                        for layer in doc["layers"][:128]:
                            if not isinstance(layer, dict) or layer.get("mediaType") != "application/vnd.ollama.image.model":
                                continue
                            match = re.fullmatch(r"sha256:([0-9a-f]{64})", str(layer.get("digest")))
                            if match:
                                digest = match[1]
                                src = "/".join([*parts[:index], "blobs", "sha256-" + digest])
                                with source_file(root, src) as f:
                                    ext = "gguf" if f.read(4) == b"GGUF" else "bin"
                                record(("Ollama", label, None, None), f"model-{digest[:12]}.{ext}", src, digest)
                    elif entry.is_file(follow_symlinks=False) and (name.lower().endswith(WEIGHTS) or name.lower() in METADATA):
                        loose = name.lower().endswith(".gguf")
                        label = rel if loose else "/".join(prefix) or "Weights"
                        # Keep split GGUF shards in one local set.
                        label = re.sub(r"-\d{5}-of-(\d{5})\.gguf$", r"-of-\1.gguf", label, flags=re.I)
                        repo = "/".join(prefix[-2:]) if len(prefix) >= 2 else None
                        if repo:
                            try:
                                validate_repo_id(repo)
                            except LayoutError:
                                repo = None
                        record(("GGUF" if loose else "Model folder", label, repo, None), name, rel)
                except (OSError, ValueError, RecursionError):
                    continue

    def record(key, path, rel, digest=None):
        _validate_rel(path)
        with source_file(root, rel) as f:
            info = os.fstat(f.fileno())
        groups[key].append({"path": path, "source": rel, "size": info.st_size, "mtime_ns": info.st_mtime_ns,
                            "expected": digest})

    with directory_fd(root) as folder:
        visit(folder, [])
    for (kind, label, repo, commit), files in groups.items():
        if len(found) >= MAX_GROUPS or len(files) > MAX_FILES:
            limited = True
            continue
        if not any(f["path"].lower().endswith(WEIGHTS) for f in files):
            continue
        files.sort(key=lambda f: f["path"])
        if len({f["path"].casefold() for f in files}) != len(files):
            continue
        ident = _id([kind, label, files])
        slug = re.sub("[^a-zA-Z0-9]+", "-", label).strip("-")[-70:].strip("-") or "weights"
        found[ident] = {"id": ident, "format": kind, "label": label, "repo": repo, "commit": commit,
                        "local_repo": f"local-ark/{slug}-{_id([kind, label])[:8]}", "files": files,
                        "file_count": len(files), "total_bytes": sum(f["size"] for f in files)}
    return sorted(found.values(), key=lambda item: item["label"].casefold()), limited


def select(settings, ident=None):
    if not available(settings):
        raise LayoutError("Map a separate read-only collection to /import before scanning.")
    try:
        entries, limited = inventory(settings.import_dir)
    except OSError as exc:
        raise LayoutError("The collection is not readable.") from exc
    if ident is None:
        return [{k: v for k, v in item.items() if k != "files"} for item in entries], limited
    for entry in entries:
        if entry["id"] == ident:
            return entry
    raise LayoutError("The collection changed. Scan it again.")


def match_files(plan, item):
    """Select candidate files. The mirror independently verifies content before accepting it."""
    named = {f["path"]: f for f in item["files"]}
    hashed = {f["expected"]: f for f in item["files"] if f["expected"]}
    sources = {}
    for target in plan["files"]:
        key = target.get("hub_lfs_sha256") or target.get("hub_blob_id")
        if not key:
            continue
        src = hashed.get(key) or named.get(target["path"])
        if src and src["size"] == target["size"] and src["expected"] in (None, key):
            sources[target["path"]] = src
    return sources
