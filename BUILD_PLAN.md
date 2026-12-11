# LLM Ark build plan

Working log for the v1 build. Boxes are checked only when the work exists in
this repository and was exercised; anything unverified says so.

## Decisions taken up front

- **Upstream:** `xlr8harder/model-mirror` imported with full history via
  `git subtree` at `vendor/model-mirror`, pinned to
  `3b97778627abfb01e4542ecfe01b79d59ea3159e` (0.3.2 + test vectors, 2026-10-08).
  No patches to upstream unless a limitation forces one (see `UPSTREAM.md`).
- **Revision history without patching upstream:** upstream keeps exactly one
  canonical revision per repo per archive root (`root/models/<owner>/<repo>`).
  LLM Ark gives every revision its own upstream root:
  `snapshots/<owner>/<repo>/<commit>/` contains `llm-ark.json` (portable
  manifest) and upstream's untouched workspace `models/<owner>/<repo>/`.
  Downloads run in a same-filesystem staging root and are published with one
  atomic directory rename only after LLM Ark's own full rehash.
- **Stack:** Python 3.12 + FastAPI + SQLite (WAL, on /config only) with a
  supervised worker that runs each job in a child process (argv-only, fixed
  module); React + TypeScript + Vite built at image-build time; same-origin JSON
  and SSE with a bounded polling fallback. One multi-stage Docker image.
- **Design process:** Impeccable 4.10.0 (installed, global) for init/shape and
  critique/audit/polish; Taste Skill `design-taste-frontend` reviewed at
  `Leonxlnx/taste-skill@952435f` and applied as a review checklist (it targets
  marketing sites; app-relevant checks only). Interviews were simulated from the
  brief because the brief said to proceed without waiting; assumptions are
  labeled in PRODUCT.md.

## Phase 0: Inspect
- [x] Repo state (empty: LICENSE, README), toolchain (uv, Node 22, no Docker runtime)
- [x] Read upstream README, archive-operations, configuration-and-storage, core modules
- [x] Confirm one-canonical-revision contract in pinned code (`config.archive_path`)

## Phase 1: Product and design definition
- [ ] PRODUCT.md (Impeccable init, simulated interview, assumptions labeled)
- [ ] Two distinct visual concepts for a populated Library (HTML sketches, desktop + phone)
- [ ] Choose one; mock Library, Add model, Inspector (desktop + phone)
- [ ] DESIGN.md with tokens, type, color, components, integrity strip spec

## Phase 2: Upstream adapter spike
- [ ] Vendor upstream with history, UPSTREAM.md (pin, license, patch policy)
- [ ] Spike: resolve + download + verify tiny public model under per-revision root
- [ ] Spike: kill mid-transfer, resume in staging, verify, atomic publish
- [ ] Record exact revision of smoke model

## Phase 3: Backend
- [ ] Settings, paths, SQLite migrations, consistent backup (sqlite backup API)
- [ ] Auth: bootstrap secret, Argon2id, sessions, CSRF + Origin, rate limit
- [ ] Storage: enrollment marker, identity check, mount/RO/space/identity states
- [ ] Hub input parsing, resolution preview, error classification, token handling
- [ ] Jobs: durable queue, per-repo/revision idempotency, supervisor, child runner
- [ ] Publish/reconcile: staging, atomic rename, restart reconciliation
- [ ] Verify offline (full rehash), repair (same commit, staged), check upstream
- [ ] Quarantine remove + undo, explicit purge, catalog rebuild / re-adoption
- [ ] Export to separately configured export mount (verified copy)
- [ ] SSE events + polling fallback, redacted logs, log retention
- [ ] Demo mode seed (separate, explicit)

## Phase 4: Frontend
- [ ] Tokens, fonts (self-hosted), ark icon, light/dark
- [ ] Setup flow (admin bootstrap, storage enrollment, optional token)
- [ ] Library (table desktop, list mobile), search/sort/filter, deep-linked inspector
- [ ] Add model flow (resolve, confirm, queue)
- [ ] Jobs view (progress, phase, per-file, logs, cancel/retry)
- [ ] Model detail: revisions, integrity strip, files, provenance, actions
- [ ] Settings (storage, token, export, sessions), failure states

## Phase 5: Tests and packaging
- [ ] Integration tests (list in README "Testing")
- [ ] Dockerfile, compose.yaml, .env.example, Unraid XML + icon
- [ ] CI with SHA-pinned actions, SBOM, scanning, release workflow
- [ ] SECURITY.md, threat model, docs

## Phase 6: QA and design pass
- [ ] Playwright flows + screenshots (1440/768/390, light/dark, 4 states)
- [ ] axe + keyboard + zoom + reduced motion + 1,000-model fixture
- [ ] Impeccable critique / audit / polish; Taste checklist; before/after

## Phase 7: Proof
- [ ] Docker Compose from clean checkout, tiny model archived
- [ ] Offline restore into empty appdata with network disabled, full verify
- [ ] README with real screenshot, handoff with acceptance checklist
