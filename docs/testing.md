# Testing

All tests use local fixtures, temporary directories and a local fake Hugging Face Hub
(`backend/tests/fakehub.py`) that implements the endpoints `huggingface_hub` 1.20 calls
(`repo_info` with blobs, HEAD/GET `resolve` with Range, `whoami-v2`). The real, unpatched
upstream model-mirror download, resume and hash code runs against it. Nothing touches a
real NAS; the only real-network run is the tiny smoke model in `scripts/smoke-*.sh`.

## Backend integration (`cd backend && uv run pytest`)

| Area | Tests |
|---|---|
| Pinned revisions | worker uses the confirmed commit even after `main` moves (`test_archive_flow`) |
| Duplicates / concurrency | idempotent enqueue, single-use previews, 6 simultaneous confirms → 1 job (`test_jobs`) |
| Crash and resume | cancel mid-file then Range-resume with recorded attempts; worker killed + app restart → requeued and completed; crash immediately before publish (not saved, retry publishes); crash immediately after publish (reconciled as saved) |
| Failure isolation | mid-write ENOSPC keeps partial and recovers; fsync EIO never publishes; permission denied names the uid; Hub serves corrupt bytes once; repo removed after confirmation; **previous revision untouched when a new one fails**, two revisions with different contents side by side |
| Integrity | one flipped bit with original size and mtime detected; missing file detected; repair restores the same commit (not the moved branch) via hard links; failed repair leaves the saved copy exactly as it was; quarantine + undo; purge with typed confirmation (`test_integrity`) |
| Upstream | check-upstream is read-only (current → newer → gone → unreachable: "Archive intact. Hugging Face unreachable.") |
| Restore | archive copied to a new host with empty appdata and no Hub: not auto-adopted, read-only inspect, adopt, full offline verify |
| Storage states | share missing (no files written, app stays healthy), not a mount, non-empty folder refused, marker missing after a path change (never silently re-enrolled), wrong archive, identity swapped mid-queue (runner refuses), read-only (verify works, writes paused), second writer refused (`test_storage`) |
| Security | one-time setup code, Argon2id, no takeover after setup, rate limits, unauthenticated 401s, CSRF / Origin / Sec-Fetch-Site, cookie flags and rotation, Secure + HSTS in HTTPS mode, spoofed X-Forwarded-For ignored, security headers, token validated/never returned/0600/absent from DB, logs, archive and argv, write tokens rejected, public models never send a token, gated vs not-found vs bad revision vs unreachable, 10 unsafe inputs, traversal paths in a repo, unsafe API paths and planted symlinks, purge confined to quarantine, outbound host policy, redaction (`test_security`) |
| Taxonomy and Discover | name parsing (Llama 3.3, Qwen3 MoE, DeepSeek R1/V3.1, Kimi K2, Mixtral, bartowski names), quantized uploads folding onto their release, fine-tunes kept separate, manual overrides mirrored to the archive, offline backfill from archived README front matter; Discover channels and ranking reasons, follows, dismissals, anonymous requests (token never sent), cache, honest offline state, opt-out with zero Hub traffic, bad channels rejected (`test_taxonomy_discover`) |
| Recovery and privacy | Interrupted repair swaps, orderly restarts, purging a previous copy, malformed manifests, shared backups without login data, private release filtering and read-only verification |
| Packaging | Unraid template (WebUI port, mappings, hardening flags), Compose, Dockerfile pins, SHA-pinned workflows (`test_packaging`) |
| Units | input parsing, quantization explainer, space preflight, safe paths, consistent SQLite backup, newer schema refused (`test_units`) |

## Browser E2E (`cd frontend && npx playwright test`) — 23 tests

`scripts/e2e-stack.sh` starts the fake Hub and three app instances (fresh, demo, 1,000-model demo).
Playwright uses a fresh temporary directory. Set `E2E_DIR` to an empty directory to choose
its location and `E2E_SHOTS` to redirect screenshots outside the tracked gallery.

- Flows: first-run setup with a bad then good setup code and explicit enrollment; add a public
  model by URL and confirm the pinned commit; gated model guidance; monitor a live transfer
  (bytes, phase, per-file); filter and sort with inspector deep link and focus return; verify
  offline; recover a failed download with Retry download; archive share offline and back.
- Quality: screenshots at 1440/768/390 × light/dark for populated, inspector, empty, download
  active and share offline (`docs/screenshots/`); axe WCAG 2.0/2.1/2.2 A+AA on seven pages in both
  themes; keyboard-only skip link → row → inspector → Escape restores focus; 24 px minimum
  targets; no horizontal scroll at 640 px (200% zoom of 1280) and 320 px; reduced motion; status
  always has words and a shape; 1,016 models in Chromium on macOS (first rows 233 ms, grouped 336 ms, filter 62 ms in one local run).
- Grouping and Discover: lab → family → version → release → builds with collapse and search;
  inspector lineage and sibling builds; Discover channels, reasons, follow a lab, Add… pre-fills
  the Add page; real-app Discover fetched from the fake Hub shows what is already archived.

The new collection tests cover read-only scans, tampered cache digests, independent
revision copies, import without network traffic, matching a partial folder against the
fake Hub, recovery and export. Maintenance tests exercise real queued verification, UTC
windows, pause, notification failures with mocked HTTPS, and a disappearing followed repo.
Browser tests drive local import, all three runtime command options, export, saving
a paused weekly schedule, axe and 320 px reflow with an export path.

## Proof runs

- `scripts/smoke-native.sh` (run 2026-12-11 on macOS, no Docker): archived
  `trl-internal-testing/tiny-Qwen2ForCausalLM-2.5` from the real Hub (`main` →
  `edca82771e1fad8f0b7ce110ffe770c682043fec`, 12 files, 20,757,065 bytes, read-back verified),
  copied the archive into a fresh location, started a second instance with empty appdata under a
  `sandbox-exec` profile that blocks all non-loopback network (self-checked), adopted and verified
  all 12 files offline. On Linux the script uses `unshare -rn` with `ip link set lo up`
  to put the restored server and its test client in one loopback-only network namespace.
  This requires user namespaces and iproute2. The Linux path still needs a proof run.
- `scripts/smoke-compose.sh`: the Docker equivalent. **Not run yet**: no container runtime on the
  build machine.
