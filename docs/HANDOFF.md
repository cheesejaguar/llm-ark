# Handoff — LLM Ark v0.1.0 (2026-12-11)

## Commands run and results

| Command | Result |
|---|---|
| `backend/spikes/upstream_layout_spike.py` (real Hub, no token) | Pass: resolve → kill mid-transfer → resume → offline rehash → atomic publish → re-verify (`docs/spikes/upstream-layout.md`) |
| `cd backend && uv run pytest` | **73 passed** (integration, security, storage, integrity, restore, packaging) |
| `cd backend && uv run ruff check llm_ark tests` | Pass |
| `cd vendor/model-mirror && uv run --frozen pytest` | **482 passed, 1 skipped** (upstream's own suite at the pinned commit) |
| `cd frontend && npm run build` (tsc + vite) | Pass; main JS 342 kB (105 kB gzip) |
| `cd frontend && npx playwright test` | **18 passed** across the last two full runs (flows + quality); axe WCAG 2.2 AA clean in both themes |
| `scripts/check-licenses.py npm` / `python` | Pass (0 disallowed) |
| `scripts/smoke-native.sh` (real Hub, then network-blocked restore) | **Pass**: tiny model `edca82771e1fad8f0b7ce110ffe770c682043fec`, 12 files, 20,757,065 bytes; restore into empty appdata with outbound network denied by `sandbox-exec` (self-checked); adopt; 12/12 verified offline |
| Taste `copy-lint.mjs --kind software` on 8 rendered pages | 0 FAIL; one waived WARN (false positive) |
| Impeccable `concept-seed`, critique (dual sub-agent), detector, audit | Ran; reports in `docs/design-review/` |
| `scripts/smoke-compose.sh` (Docker build + Compose + `--network none` restore) | **Not run: no container runtime on this machine** |
| `npm audit`, `pip-audit`, image scan, SBOM | Wired into CI; `npm audit` passes locally (0 vulnerabilities at install); pip-audit and image scan not run locally |

## Screenshots (real app)

- After the design pass: `docs/screenshots/` — `populated-*`, `inspector-*`, `empty-*`,
  `download-active-*`, `demo-download-active-*`, `share-offline-*` at 1440/768/390 × light/dark,
  plus `reflow-320-inspector.png`.
- Before: `docs/design-review/before/`. Concepts: `design/concepts/shots/`.

## Not verified on real Unraid

- The Community Applications template has never been loaded by Unraid's Docker manager; only parsed
  and statically checked (`tests/test_packaging.py`). It has not been submitted to or accepted by CA.
- Running as 99:100 against real `/mnt/user` shares, shfs (FUSE) rename behaviour for the atomic
  publish on a multi-disk share, hard links for repair on user shares, Minimum Free Space behaviour
  with large shards, SQLite on `/mnt/user/appdata` vs `/mnt/cache/appdata`.
- The Docker image itself has not been built here; GHCR publishing, signing and attestation are
  configured but have not run. `OWNER` placeholders in `unraid/llm-ark.xml`, `compose.yaml` and the
  Dockerfile label must be replaced with the publishing account.
- Real gated/private models with a real token (tests use a fake Hub with fake tokens).
- Large models (multi-GB, Xet transport) — only the 21 MB smoke model and local fixtures were used.

## Exact next steps

1. Install a container runtime on this Mac (for example `brew install colima docker docker-compose`
   then `colima start`), or use any Linux host with Docker.
2. `scripts/smoke-compose.sh` — builds the image, runs Compose, archives the tiny model, restores into
   a `--network none` container with empty appdata, verifies.
3. Push to GitHub, let CI run (`.github/workflows/ci.yml`), replace `OWNER`, tag `v0.1.0` to run the
   release workflow (requires a `release` environment with approval).
4. On Unraid: follow `docs/install-unraid.md` with a throwaway share first.

## 5-minute acceptance checklist

1. `rm -rf dev-data/demo && scripts/dev-server.sh demo 8276`, then in another shell `cd backend && LLM_ARK_DEV=1 LLM_ARK_DEMO=1 LLM_ARK_CONFIG_DIR=../dev-data/demo/config uv run llm-ark setup-code`;
   open <http://127.0.0.1:8276>, create the admin. Expect a "Demo data" banner and a populated Library.
2. Click **DeepSeek-R1-Distill-Qwen-14B**: the URL changes, the inspector opens beside the table, the
   strip shows 12 verified / 2 missing / 0 damaged with a date and method; **Show the 2 problem files**
   jumps to the Files tab filtered to them. Press Escape: focus returns to the row.
3. Type `qwen` in search, sort by Size, open a model, close it: the filter and scroll position remain.
4. Resize to phone width: list view, bottom tab bar, full-screen inspector with a Back control.
5. Settings → Appearance → Dark: both themes look intentional.
6. Stop the demo. `rm -rf dev-data/real && scripts/dev-server.sh real 8275`, get a code the same way (`LLM_ARK_CONFIG_DIR=../dev-data/real/config`, no `LLM_ARK_DEMO`), create the admin, **Use … as the archive**, then
   **Add model** → **Try a 21 MB test model first** → **Look up**: the preview shows a 40-hex commit,
   12 files, "Unknown" license, Public. **Archive** → watch the transfer finish "Saved and verified."
7. Inspector → **Verify offline** → Transfers shows "Archive intact. 12 files match…".
8. Rename `dev-data/real/archive` while the app runs and reload: "Archive share missing. No files written."
   and rows read "Unreachable · share offline". Rename it back → **Check again** → ready.
