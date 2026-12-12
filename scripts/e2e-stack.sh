#!/usr/bin/env bash
# Starts the browser E2E stack on loopback with throwaway data:
#   fake Hub :8790, real app :8791 (fresh), demo :8792, 1,000-model demo :8793
# Setup codes are written to $E2E_DIR/*.code (LLM_ARK_SETUP_CODE_FILE), never logged.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
umask 077
E2E_DIR="${E2E_DIR:-$(mktemp -d)}"
mkdir -p "$E2E_DIR"
if [[ -n "$(ls -A "$E2E_DIR")" ]]; then
  echo "E2E_DIR must point to an empty test directory" >&2
  exit 1
fi
cd "$here/backend"
uv run --quiet python tests/fakehub_server.py 8790 >"$E2E_DIR/fakehub.log" 2>&1 &
pids=($!)
cleanup() { kill "${pids[@]}" 2>/dev/null || true; }
trap cleanup EXIT INT TERM

start_app() { # name port [extra env...]
  local name="$1" port="$2"; shift 2
  local d="$E2E_DIR/$name"
  mkdir -p "$d/config" "$d/archive" "$d/runtime"
  openssl rand -hex 24 >"$d.code"
  env LLM_ARK_DEV=1 LLM_ARK_DEV_ALLOW_NON_MOUNT=1 LLM_ARK_ENABLE_FAULTS=0 \
    LLM_ARK_HOST=127.0.0.1 LLM_ARK_PORT="$port" \
    LLM_ARK_CONFIG_DIR="$d/config" LLM_ARK_ARCHIVE_DIR="$d/archive" LLM_ARK_RUNTIME_DIR="$d/runtime" \
    LLM_ARK_STATIC_DIR="$here/frontend/dist" LLM_ARK_DEV_HF_ENDPOINT="http://127.0.0.1:8790" \
    LLM_ARK_SETUP_CODE_FILE="$d.code" LLM_ARK_STALL_TIMEOUT=30 "$@" \
    uv run --quiet llm-ark serve >"$E2E_DIR/$name.log" 2>&1 &
  pids+=($!)
}
mkdir -p "$E2E_DIR/import" "$E2E_DIR/export"
printf 'GGUF-test-fixture' > "$E2E_DIR/import/Example weights.gguf"
start_app app 8791 LLM_ARK_IMPORT_DIR="$E2E_DIR/import" LLM_ARK_EXPORT_DIR="$E2E_DIR/export"
start_app demo 8792 LLM_ARK_DEMO=1
start_app demo1000 8793 LLM_ARK_DEMO=1 LLM_ARK_DEMO_COUNT=1000
wait
