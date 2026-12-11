#!/usr/bin/env bash
# Proof of done #1 (Docker): build and run Compose from a clean checkout, archive the tiny public
# smoke model, then restore the archive into a fresh offline container (--network none, empty
# appdata) and verify it. Uses only ./dev-data/smoke-compose (gitignored). ~21 MB download.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$here"
data="$here/dev-data/smoke-compose"
rm -rf "$data" && mkdir -p "$data/config" "$data/archive" "$data/restore/config" "$data/restore/archive"
export LLM_ARK_CONFIG="$data/config" LLM_ARK_ARCHIVE="$data/archive" PUID="$(id -u)" PGID="$(id -g)" LLM_ARK_HOST_PORT=18275
docker compose build
docker compose up -d
trap 'docker compose down >/dev/null 2>&1 || true; docker rm -f llm-ark-restore >/dev/null 2>&1 || true' EXIT
for _ in $(seq 1 60); do curl -fsS http://127.0.0.1:18275/api/health >/dev/null && break; sleep 1; done
code="$(docker compose exec -T llm-ark llm-ark setup-code | sed -n 3p | tr -d ' ')"
python3 scripts/smoke.py archive --base http://127.0.0.1:18275 --code "$code" | tee "$data/archive-result.json"
docker compose down

# Offline restore: copy everything (hidden files included) into a new location, empty appdata.
cp -a "$data/archive/." "$data/restore/archive/"
docker run -d --name llm-ark-restore --network none --user "$(id -u):$(id -g)" --read-only \
  --tmpfs /tmp:rw,size=256m --cap-drop=ALL --security-opt no-new-privileges:true \
  -v "$data/restore/config:/config" -v "$data/restore/archive:/archive" llm-ark-llm-ark:latest >/dev/null 2>&1 \
  || docker run -d --name llm-ark-restore --network none --user "$(id -u):$(id -g)" --read-only \
  --tmpfs /tmp:rw,size=256m --cap-drop=ALL --security-opt no-new-privileges:true \
  -v "$data/restore/config:/config" -v "$data/restore/archive:/archive" "$(docker compose images -q llm-ark | head -1)"
for _ in $(seq 1 60); do docker exec llm-ark-restore python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8275/api/health')" 2>/dev/null && break; sleep 1; done
rcode="$(docker exec llm-ark-restore llm-ark setup-code | sed -n 3p | tr -d ' ')"
# With --network none there is no published port; drive the API from inside the container.
docker cp scripts/smoke.py llm-ark-restore:/tmp/smoke.py
docker exec llm-ark-restore python /tmp/smoke.py restore --base http://127.0.0.1:8275 --code "$rcode" | tee "$data/restore-result.json"
echo "smoke OK: $data/archive-result.json and $data/restore-result.json"
