#!/usr/bin/env python3
"""Drive a running LLM Ark through the API: admin setup, enrollment or adoption, archive, verify.

    python3 scripts/smoke.py archive  --base http://127.0.0.1:8275 --code CODE --repo owner/name [--revision main]
    python3 scripts/smoke.py restore  --base http://127.0.0.1:8275 --code CODE

Standard library only. Prints a JSON summary (commit, files, bytes, verification) and exits non-zero on failure.
Credentials are generated per run and written next to --state (gitignored dev-data) when given.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import secrets
import sys
import time
import urllib.error
import urllib.request


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf: str | None = None

    def call(self, method: str, path: str, body: dict | None = None, ok=(200, 201)):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("Origin", self.base)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if self.csrf and method != "GET":
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self.opener.open(req, timeout=60) as resp:
                status, payload = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, payload = exc.code, exc.read()
        parsed = json.loads(payload) if payload[:1] in (b"{", b"[") else payload.decode()
        if status not in ok:
            raise SystemExit(f"{method} {path} -> {status}: {parsed}")
        return parsed


def wait_health(c: Client, seconds=60):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if c.call("GET", "/api/health").get("app") == "ok":
                return
        except Exception:  # noqa: BLE001 - server still starting
            pass
        time.sleep(1)
    raise SystemExit("LLM Ark did not become healthy")


def setup(c: Client, code: str) -> dict:
    password = "smoke-" + secrets.token_urlsafe(18)
    boot = c.call("GET", "/api/bootstrap")
    if boot["admin_exists"]:
        raise SystemExit("admin already exists; use a fresh /config for the smoke test")
    r = c.call("POST", "/api/setup/admin", {"setup_code": code, "username": "keeper", "password": password})
    c.csrf = r["csrf_token"]
    return {"username": "keeper"}


def wait_job(c: Client, job_id: int, timeout=1800) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = c.call("GET", f"/api/jobs/{job_id}")
        if job["state"] in {"succeeded", "failed", "canceled"}:
            return job
        time.sleep(1)
    raise SystemExit(f"job {job_id} timed out")


def cmd_archive(args) -> int:
    c = Client(args.base)
    wait_health(c)
    setup(c, args.code)
    storage = c.call("POST", "/api/storage/enroll", {"label": "SmokeArchive"})
    assert storage["state"] == "ready", storage
    preview = c.call("POST", "/api/resolve", {"input": args.repo, "revision": args.revision})
    job = c.call("POST", "/api/jobs", {"kind": "archive", "preview_id": preview["preview_id"]})["job"]
    done = wait_job(c, job["id"])
    if done["state"] != "succeeded":
        raise SystemExit(f"archive failed: {done['error_code']}: {done['error_message']}")
    verify = c.call("POST", "/api/jobs", {"kind": "verify", "repo_id": preview["repo_id"], "commit": preview["resolved_commit"]})
    v = wait_job(c, verify["job"]["id"])
    summary = {
        "repo_id": preview["repo_id"],
        "requested_ref": preview["requested_ref"],
        "resolved_commit": preview["resolved_commit"],
        "files": preview["file_count"],
        "bytes": preview["total_bytes"],
        "license": preview["license"],
        "snapshot": preview["target_path"],
        "archive_job": done["state"],
        "verify": v["result"]["verify"] if v["state"] == "succeeded" else v,
    }
    print(json.dumps(summary, indent=2))
    return 0 if v["state"] == "succeeded" and v["result"]["verify"]["ok"] else 1


def cmd_restore(args) -> int:
    c = Client(args.base)
    wait_health(c)
    setup(c, args.code)
    storage = c.call("GET", "/api/storage")
    if storage["state"] != "not_enrolled" or not storage["archive_id"]:
        raise SystemExit(f"expected an existing, not yet adopted archive; got {storage['state']}")
    inspect = c.call("GET", "/api/storage/inspect")
    adopted = c.call("POST", "/api/storage/adopt", {"archive_id": inspect["archive_id"]})
    results = []
    for snap in inspect["snapshots"]:
        job = c.call("POST", "/api/jobs", {"kind": "verify", "repo_id": snap["repo_id"], "commit": snap["commit"]})
        v = wait_job(c, job["job"]["id"])
        results.append({"repo_id": snap["repo_id"], "commit": snap["commit"],
                        "verify": v["result"]["verify"] if v["state"] == "succeeded" else v.get("error_message")})
    library = c.call("GET", "/api/library")
    out = {"archive_id": inspect["archive_id"], "imported": adopted["imported"], "verifications": results,
           "library": [{"repo_id": m["repo_id"], "status": m["status"], "revisions": m["revisions"]} for m in library["models"]]}
    print(json.dumps(out, indent=2))
    ok = results and all(isinstance(r["verify"], dict) and r["verify"]["ok"] for r in results)
    return 0 if ok else 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["archive", "restore"])
    p.add_argument("--base", default="http://127.0.0.1:8275")
    p.add_argument("--code", required=True)
    p.add_argument("--repo", default="trl-internal-testing/tiny-Qwen2ForCausalLM-2.5")
    p.add_argument("--revision", default=None)
    args = p.parse_args()
    return cmd_archive(args) if args.mode == "archive" else cmd_restore(args)


if __name__ == "__main__":
    sys.exit(main())
