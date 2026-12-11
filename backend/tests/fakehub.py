"""A small local stand-in for the Hugging Face Hub endpoints huggingface_hub 1.20 uses.

Implements: GET /api/models/<repo>/revision/<rev>?blobs=true, HEAD/GET /<repo>/resolve/<commit>/<path>
(with Range), GET /api/whoami-v2. Supports gated/private/removed repos, tokens, throttling and
one-shot corruption so real upstream download, resume and integrity code runs offline.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(f"blob {len(data)}\0".encode())
    h.update(data)
    return h.hexdigest()


@dataclass
class FakeRepo:
    repo_id: str
    commits: dict[str, dict[str, bytes]] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    gated: bool = False
    private: bool = False
    removed: bool = False
    license: str | None = "apache-2.0"
    allowed_tokens: set[str] = field(default_factory=set)
    downloads: int = 0
    likes: int = 0
    trending: float = 0.0
    created_at: str = "2026-11-01T00:00:00.000Z"
    pipeline: str = "text-generation"
    params: int | None = None
    extra_tags: list[str] = field(default_factory=list)
    listed: bool = True

    def add_commit(self, files: dict[str, bytes], ref: str | None = "main") -> str:
        digest = hashlib.sha1(json.dumps(sorted((k, hashlib.sha256(v).hexdigest()) for k, v in files.items())).encode())
        commit = digest.hexdigest()
        self.commits[commit] = dict(files)
        if ref:
            self.refs[ref] = commit
        return commit


def is_lfs(path: str, data: bytes) -> bool:
    return path.endswith((".safetensors", ".bin", ".gguf")) or len(data) > 200_000


class FakeHub:
    def __init__(self):
        self.repos: dict[str, FakeRepo] = {}
        self.tokens: dict[str, dict] = {}
        self.throttle_bps: int | None = None
        self.corrupt_once: set[tuple[str, str]] = set()
        self.requests: list[tuple[str, str, bool]] = []
        self.down = False
        self.before_route = None  # optional hook(handler, path) -> bool (True = handled)
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://127.0.0.1:{port}"

    def add_repo(self, repo_id: str, **kwargs) -> FakeRepo:
        repo = FakeRepo(repo_id, **kwargs)
        self.repos[repo_id] = repo
        return repo

    def start(self, port: int = 0) -> FakeHub:
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _token(self):
                auth = self.headers.get("Authorization", "")
                return auth[7:] if auth.startswith("Bearer ") else None

            def _send(self, status, body=b"", headers=None, head=False):
                self.send_response(status)
                headers = headers or {}
                headers.setdefault("Content-Length", str(len(body)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                if not head and body:
                    self.wfile.write(body)

            def _error(self, status, code, head=False):
                body = json.dumps({"error": code}).encode()
                self._send(status, body, {"X-Error-Code": code, "Content-Type": "application/json"}, head)

            def _access(self, repo: FakeRepo | None, head=False) -> bool:
                token = self._token()
                if repo is None or repo.removed:
                    self._error(401 if not token else 404, "RepoNotFound", head)
                    return False
                if repo.private and token not in repo.allowed_tokens:
                    self._error(401 if not token else 404, "RepoNotFound", head)
                    return False
                if repo.gated and token not in repo.allowed_tokens:
                    self._error(401 if not token else 403, "GatedRepo", head)
                    return False
                return True

            def _route(self, head=False):
                hub.requests.append((self.command, self.path, bool(self._token())))
                if hub.down:
                    self.close_connection = True
                    self.connection.close()
                    return
                if hub.before_route is not None and hub.before_route(self, urlparse(self.path).path):
                    return
                parsed = urlparse(self.path)
                parts = [unquote(p) for p in parsed.path.split("/") if p]
                if parts[:2] == ["api", "whoami-v2"]:
                    token = self._token()
                    info = hub.tokens.get(token or "")
                    if info is None:
                        return self._error(401, "Unauthorized")
                    return self._send(200, json.dumps(info).encode(), {"Content-Type": "application/json"})
                if parts == ["api", "models"]:
                    query = parse_qs(parsed.query)
                    if any(self._token() for _ in [0]):
                        hub.requests.append(("LIST-WITH-TOKEN", self.path, True))
                    items = [r for r in hub.repos.values() if r.listed and not r.removed and not r.private]
                    if query.get("author"):
                        items = [r for r in items if r.repo_id.split("/")[0] == query["author"][0]]
                    if query.get("pipeline_tag"):
                        items = [r for r in items if r.pipeline == query["pipeline_tag"][0]]
                    for f in query.get("filter", []):
                        items = [r for r in items if f in r.extra_tags]
                    key = {"trendingScore": lambda r: r.trending, "downloads": lambda r: r.downloads,
                           "likes": lambda r: r.likes, "createdAt": lambda r: r.created_at}.get(
                               (query.get("sort") or ["downloads"])[0], lambda r: r.downloads)
                    items.sort(key=key, reverse=True)
                    limit = int((query.get("limit") or ["50"])[0])
                    body = [{
                        "id": r.repo_id, "modelId": r.repo_id, "author": r.repo_id.split("/")[0],
                        "downloads": r.downloads, "likes": r.likes, "trendingScore": r.trending,
                        "createdAt": r.created_at, "lastModified": r.created_at, "pipeline_tag": r.pipeline,
                        "gated": "manual" if r.gated else False, "library_name": "transformers",
                        "tags": [*r.extra_tags, *([f"license:{r.license}"] if r.license else [])],
                        **({"safetensors": {"parameters": {"BF16": r.params}, "total": r.params}} if r.params else {}),
                    } for r in items[:limit]]
                    return self._send(200, json.dumps(body).encode(), {"Content-Type": "application/json"})
                if len(parts) >= 6 and parts[0] == "api" and parts[1] == "models" and parts[4] == "revision":
                    repo_id = f"{parts[2]}/{parts[3]}"
                    revision = "/".join(parts[5:])
                    repo = hub.repos.get(repo_id)
                    if not self._access(repo):
                        return
                    commit = repo.refs.get(revision, revision if revision in repo.commits else None)
                    if commit is None:
                        return self._error(404, "RevisionNotFound")
                    files = repo.commits[commit]
                    siblings = []
                    for path, data in sorted(files.items()):
                        entry = {"rfilename": path, "size": len(data), "blobId": git_blob_sha1(data)}
                        if is_lfs(path, data):
                            entry["lfs"] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                                            "pointerSize": 134}
                        siblings.append(entry)
                    body = {
                        "id": repo_id, "modelId": repo_id, "sha": commit, "private": repo.private,
                        "gated": "manual" if repo.gated else False, "disabled": False, "downloads": 0, "likes": 0,
                        "tags": ["transformers", *repo.extra_tags, *([f"license:{repo.license}"] if repo.license else [])],
                        "cardData": {**({"license": repo.license} if repo.license else {}),
                                     **({"base_model": next(t.split(":")[-1] for t in repo.extra_tags
                                                            if t.startswith("base_model:"))}
                                        if any(t.startswith("base_model:") for t in repo.extra_tags) else {})},
                        "lastModified": "2026-11-30T12:00:00.000Z", "siblings": siblings,
                    }
                    return self._send(200, json.dumps(body).encode(), {"Content-Type": "application/json"})
                if len(parts) >= 5 and parts[2] == "resolve":
                    repo_id = f"{parts[0]}/{parts[1]}"
                    commit = parts[3]
                    path = "/".join(parts[4:])
                    repo = hub.repos.get(repo_id)
                    if not self._access(repo, head):
                        return
                    commit = repo.refs.get(commit, commit)
                    files = repo.commits.get(commit)
                    if files is None:
                        return self._error(404, "RevisionNotFound", head)
                    if path not in files:
                        return self._error(404, "EntryNotFound", head)
                    data = files[path]
                    etag = hashlib.sha256(data).hexdigest() if is_lfs(path, data) else git_blob_sha1(data)
                    headers = {"X-Repo-Commit": commit, "ETag": f'"{etag}"', "Accept-Ranges": "bytes",
                               "Content-Type": "application/octet-stream"}
                    if head:
                        headers["Content-Length"] = str(len(data))
                        return self._send(200, b"", headers, head=True)
                    start = 0
                    rng = self.headers.get("Range")
                    status = 200
                    if rng and rng.startswith("bytes="):
                        start = int(rng[6:].split("-")[0] or 0)
                        status = 206
                        headers["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
                    body = data[start:]
                    if (repo_id, path) in hub.corrupt_once:
                        hub.corrupt_once.discard((repo_id, path))
                        body = bytes([body[0] ^ 0xFF]) + body[1:] if body else body
                    headers["Content-Length"] = str(len(body))
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                    chunk = 16 * 1024
                    try:
                        for offset in range(0, len(body), chunk):
                            self.wfile.write(body[offset:offset + chunk])
                            if hub.throttle_bps:
                                time.sleep(chunk / hub.throttle_bps)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self._error(404, "NotFound", head)

            def do_GET(self):
                self._route()

            def do_HEAD(self):
                self._route(head=True)

            def do_POST(self):
                self._route()

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self.down = True  # also refuse requests on already-open keep-alive connections
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def tiny_model_files(seed: str = "a", big: int = 600_000) -> dict[str, bytes]:
    """A small but realistically shaped repo: config, tokenizer, card, license, two weight shards."""
    rnd = hashlib.sha256(seed.encode()).digest()
    weights = (rnd * (big // len(rnd) + 1))[:big]
    weights2 = (hashlib.sha256((seed + "2").encode()).digest() * (big // 32 + 1))[: big // 2]
    return {
        "config.json": json.dumps({"model_type": "toy", "hidden_size": 8, "seed": seed}).encode(),
        "tokenizer.json": json.dumps({"version": "1.0", "vocab": {"a": 0, "b": 1}}).encode(),
        "README.md": f"---\nlicense: apache-2.0\n---\n# Toy model {seed}\n\n<script>alert(1)</script>\n".encode(),
        "LICENSE": b"Apache License 2.0 (test fixture)\n",
        "model-00001-of-00002.safetensors": weights,
        "model-00002-of-00002.safetensors": weights2,
    }
