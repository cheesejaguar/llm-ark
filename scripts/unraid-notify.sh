#!/bin/bash
# Run on the Unraid host. The container only writes an inbox in private appdata.
set -euo pipefail
inbox="${1:-/mnt/user/appdata/llm-ark/notifications}"
notify=/usr/local/emhttp/webGui/scripts/notify
[[ -x "$notify" ]] || { echo "Unraid notification command unavailable" >&2; exit 1; }
[[ -d "$inbox" && ! -L "$inbox" ]] || exit 0
cd -- "$inbox"
for file in [0-9]*.txt; do
  [[ "$file" =~ ^[0-9]{15,21}\.txt$ && -f "$file" && ! -L "$file" ]] || continue
  # Use a fixed host message. Never read, execute or render container-provided text as root.
  "$notify" -e "LLM Ark" -i warning -s "Archive needs attention" -d "Check recent alerts in LLM Ark Settings."
  unlink -- "$file"
done
