#!/bin/bash
# Read-only checks on a running LLM Ark container. Defaults match the Unraid template.
set -euo pipefail
container="${1:-llm-ark}"
[[ "$container" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]] || exit 2
docker inspect --format '{{range .Mounts}}{{println .Destination .Source "writable=" .RW}}{{end}}' "$container"
docker exec -i "$container" python - <<'PY'
import json
import os
from pathlib import Path
from urllib.request import urlopen

from llm_ark.collections_local import available
from llm_ark.settings import load_settings
from llm_ark.storage import is_distinct_mount, valid_export_dir

s = load_settings()
status = Path("/proc/self/status").read_text().splitlines()
flags = dict(line.split(":", 1) for line in status if ":" in line)
checks = {
    "Non-root user": os.getuid() != 0,
    "Read-only root": bool(os.statvfs("/").f_flag & os.ST_RDONLY),
    "No effective capabilities": int(flags["CapEff"], 16) == 0,
    "No new privileges": int(flags["NoNewPrivs"]) == 1,
    "No Docker socket": not Path("/var/run/docker.sock").exists(),
    "Dedicated archive mount": is_distinct_mount(s.archive_dir),
    "Private appdata mount": is_distinct_mount(s.config_dir),
    "Distinct storage": not s.archive_dir.samefile(s.config_dir),
    "Can read and write appdata": os.access(s.config_dir, os.R_OK | os.W_OK | os.X_OK),
    "Can read and write archive": os.access(s.archive_dir, os.R_OK | os.W_OK | os.X_OK),
}
if s.import_dir:
    checks["Separate read-only collection"] = available(s)
if s.export_dir:
    checks["Separate writable export"] = valid_export_dir(s)
with urlopen(f"http://127.0.0.1:{s.port}/api/health", timeout=5) as resp:
    checks["Web service healthy"] = json.load(resp)["app"] == "ok"
for label, ok in checks.items():
    print("PASS" if ok else "FAIL", label)
stats = os.statvfs(s.archive_dir)
print("Archive bytes free", stats.f_bavail * stats.f_frsize)
raise SystemExit(0 if all(checks.values()) else 1)
PY
