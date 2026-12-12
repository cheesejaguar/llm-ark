#!/usr/bin/env bash
# Native (no Docker) proof run on loopback: archive the tiny public smoke model from the real
# Hugging Face Hub, copy the archive (hidden files included) to a fresh location, start a second
# instance with EMPTY appdata whose outbound network is denied, adopt, and verify offline.
# macOS: network denial uses sandbox-exec. Linux: run the restore half under `unshare -rn`.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
umask 077
mkdir -p "$here/dev-data"
data="$(mktemp -d "$here/dev-data/smoke-native-XXXXXXXX")"
echo "Smoke test directory: $data"
mkdir -p "$data"/{a,b}/{config,archive,runtime}
cd "$here/backend"

run_app() { # name port [prefix...]
  local name="$1" port="$2"; shift 2
  local d="$data/$name"
  openssl rand -hex 24 >"$d.code"
  env LLM_ARK_DEV=1 LLM_ARK_DEV_ALLOW_NON_MOUNT=1 LLM_ARK_HOST=127.0.0.1 LLM_ARK_PORT="$port" \
    LLM_ARK_CONFIG_DIR="$d/config" LLM_ARK_ARCHIVE_DIR="$d/archive" LLM_ARK_RUNTIME_DIR="$d/runtime" \
    LLM_ARK_SETUP_CODE_FILE="$d.code" HOME="$d/runtime" "$@" \
    "$here/backend/.venv/bin/llm-ark" serve >"$d.log" 2>&1 &
  app_pid=$!
}

stop_app() {
  kill "$app_pid" 2>/dev/null || true
  wait "$app_pid" 2>/dev/null || true
}

verify_copy() {
  "$here/backend/.venv/bin/python" "$here/scripts/smoke.py" restore --base http://127.0.0.1:18302 --code "$(cat "$data/b.code")" \
    | tee "$data/restore-result.json"
}

run_app a 18301
trap stop_app EXIT
"$here/backend/.venv/bin/python" "$here/scripts/smoke.py" archive --base http://127.0.0.1:18301 --code "$(cat "$data/a.code")" \
  | tee "$data/archive-result.json"
stop_app
trap - EXIT

cp -a "$data/a/archive/." "$data/b/archive/"
if [[ "$(uname)" == "Darwin" ]]; then
  # Deny all network except loopback for the restored instance (it must never reach the Hub).
  profile='(version 1)(allow default)(deny network*)(allow network-bind (local ip "localhost:*"))(allow network-inbound (local ip "localhost:*"))(allow network* (remote ip "localhost:*"))'
  run_app b 18302 sandbox-exec -p "$profile"
  trap stop_app EXIT
  sleep 1
  sandbox-exec -p "$profile" /usr/bin/curl -sS -m 5 https://huggingface.co >/dev/null 2>&1 \
    && { echo "network was NOT blocked; aborting"; exit 1; } || echo "confirmed: outbound network blocked for the restore sandbox"
  verify_copy
else
  # A new network namespace starts with loopback down. Both ends of the test
  # must run inside it, with only loopback enabled.
  export here data
  export -f run_app stop_app verify_copy
  unshare -rn bash -euo pipefail -c '
    ip link set lo up
    run_app b 18302
    trap stop_app EXIT
    verify_copy
  '
fi
echo "native smoke OK"
