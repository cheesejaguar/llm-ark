#!/usr/bin/env bash
# Local development server on loopback. Usage: scripts/dev-server.sh [demo|real] [port]
# Data lives in ./dev-data/<mode>/ (gitignored). Never points at a real NAS.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mode="${1:-real}"
port="${2:-8275}"
data="$here/dev-data/$mode"
mkdir -p "$data/config" "$data/archive" "$data/runtime"
export LLM_ARK_DEV=1
export LLM_ARK_DEV_ALLOW_NON_MOUNT=1
export LLM_ARK_HOST=127.0.0.1
export LLM_ARK_PORT="$port"
export LLM_ARK_CONFIG_DIR="$data/config"
export LLM_ARK_ARCHIVE_DIR="$data/archive"
export LLM_ARK_RUNTIME_DIR="$data/runtime"
export LLM_ARK_STATIC_DIR="$here/frontend/dist"
if [[ "$mode" == "demo" ]]; then export LLM_ARK_DEMO=1; fi
cd "$here/backend"
exec uv run --quiet llm-ark serve
