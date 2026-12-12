#!/usr/bin/env bash
# Proof of done #1 (Docker): build and run Compose from a clean checkout, archive the tiny public
# smoke model, then restore the archive into a fresh offline container (--network none, empty
# appdata) and verify it. Uses a fresh directory under dev-data (gitignored). ~21 MB download.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$here"
mkdir -p "$here/dev-data"
data="$(mktemp -d "$here/dev-data/smoke-compose-XXXXXXXX")"
mkdir -p "$data/config" "$data/archive" "$data/restore/config" "$data/restore/archive"
project="ark-smoke-$(basename "$data" | tr '[:upper:]' '[:lower:]')"
export LLM_ARK_CONFIG="$data/config" LLM_ARK_ARCHIVE="$data/archive" PUID="$(id -u)" PGID="$(id -g)" LLM_ARK_HOST_PORT=18275
export LLM_ARK_COOKIE_SECURE=false LLM_ARK_TRUSTED_PROXIES="" LLM_ARK_PUBLIC_ORIGINS=""
# Isolate the smoke test from an existing Compose deployment and its release image.
cat >"$data/override.yaml" <<EOF
services:
  llm-ark:
    container_name: $project
    image: $project:local
EOF
smoke_compose() {
  docker compose -p "$project" -f compose.yaml -f "$data/override.yaml" "$@"
}
cleanup() {
  smoke_compose down >/dev/null 2>&1 || true
  if [[ -n "${restore_id:-}" ]]; then docker rm -f "$restore_id" >/dev/null 2>&1 || true; fi
}
smoke_compose build
trap cleanup EXIT
smoke_compose up -d --pull never
for _ in $(seq 1 60); do curl -fsS http://127.0.0.1:18275/api/health >/dev/null && break; sleep 1; done
code="$(smoke_compose exec -T llm-ark llm-ark setup-code | sed -n 3p | tr -d ' ')"
python3 scripts/smoke.py archive --base http://127.0.0.1:18275 --code "$code" | tee "$data/archive-result.json"
image_id="$(docker inspect --format '{{.Image}}' "$project")"
smoke_compose down

# Offline restore: copy everything (hidden files included) into a new location, empty appdata.
cp -a "$data/archive/." "$data/restore/archive/"
restore_id="$(docker run -d --network none --user "$(id -u):$(id -g)" --read-only \
  --tmpfs /tmp:rw,size=256m,mode=1777 --cap-drop=ALL --security-opt no-new-privileges:true \
  -v "$data/restore/config:/config" -v "$data/restore/archive:/archive" "$image_id")"
for _ in $(seq 1 60); do docker exec "$restore_id" python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8275/api/health')" 2>/dev/null && break; sleep 1; done
rcode="$(docker exec "$restore_id" llm-ark setup-code | sed -n 3p | tr -d ' ')"
# With --network none there is no published port; drive the API from inside the container.
docker exec -i "$restore_id" python - restore --base http://127.0.0.1:8275 --code "$rcode" \
  <scripts/smoke.py | tee "$data/restore-result.json"
echo "smoke OK: $data/archive-result.json and $data/restore-result.json"
