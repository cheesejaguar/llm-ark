"""Standalone fake Hub for browser end-to-end tests (loopback only).

    python tests/fakehub_server.py <port>

Fixture repos:
  acme/toy-llm      small, fast
  acme/slow-llm     24 MB shard throttled to ~2 MB/s so a transfer can be watched
  acme/flaky-llm    serves corrupt weight bytes until POST /__admin/heal
  meta/gated-llm    gated; no token has access
Admin (POST): /__admin/heal, /__admin/break, /__admin/new-revision
"""

from __future__ import annotations

import sys
import time

from fakehub import FakeHub, tiny_model_files

FLAKY = ("acme/flaky-llm", "model-00001-of-00002.safetensors")


def main() -> None:
    port = int(sys.argv[1])
    hub = FakeHub()
    hub.add_repo("acme/toy-llm").add_commit(tiny_model_files("toy"))
    hub.add_repo("acme/slow-llm").add_commit(tiny_model_files("slow", big=24_000_000))
    hub.add_repo("acme/flaky-llm").add_commit(tiny_model_files("flaky"))
    hub.add_repo("meta/gated-llm", gated=True).add_commit(tiny_model_files("gated"))
    state = {"broken": True}

    def before(handler, path: str) -> bool:
        if handler.command == "POST" and path.startswith("/__admin/"):
            action = path.rsplit("/", 1)[-1]
            if action == "heal":
                state["broken"] = False
            elif action == "break":
                state["broken"] = True
            elif action == "new-revision":
                hub.repos["acme/toy-llm"].add_commit(tiny_model_files(f"toy-{time.time()}"), ref="main")
            handler._send(200, b"ok")
            return True
        parts = path.strip("/").split("/")
        if len(parts) > 4 and parts[2] == "resolve":
            repo, file_path = "/".join(parts[:2]), "/".join(parts[4:])
            if state["broken"] and (repo, file_path) == FLAKY:
                hub.corrupt_once.add(FLAKY)
            hub.throttle_bps = 2_000_000 if repo == "acme/slow-llm" else None
        return False

    hub.before_route = before
    hub.start(port)
    print(f"fake hub on http://127.0.0.1:{port}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
