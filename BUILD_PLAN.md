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
- [x] PRODUCT.md (Impeccable init, simulated interview, assumptions labeled)
- [x] Two distinct visual concepts for a populated Library (HTML sketches, desktop + phone)
- [x] Choose one; mock Library, Add model, Inspector (desktop + phone)
- [x] DESIGN.md with tokens, type, color, components, integrity strip spec

## Phase 2: Upstream adapter spike
- [x] Vendor upstream with history, UPSTREAM.md (pin, license, patch policy)
- [x] Spike: resolve + download + verify tiny public model under per-revision root
- [x] Spike: kill mid-transfer, resume in staging, verify, atomic publish
- [x] Record exact revision of smoke model

## Phase 3: Backend
- [x] Settings, paths, SQLite migrations, consistent backup (sqlite backup API)
- [x] Auth: bootstrap secret, Argon2id, sessions, CSRF + Origin, rate limit
- [x] Storage: enrollment marker, identity check, mount/RO/space/identity states
- [x] Hub input parsing, resolution preview, error classification, token handling
- [x] Jobs: durable queue, per-repo/revision idempotency, supervisor, child runner
- [x] Publish/reconcile: staging, atomic rename, restart reconciliation
- [x] Verify offline (full rehash), repair (same commit, staged), check upstream
- [x] Quarantine remove + undo, explicit purge, catalog rebuild / re-adoption
- [x] Export to separately configured export mount (verified copy)
- [x] SSE events + polling fallback, redacted logs, log retention
- [x] Demo mode seed (separate, explicit)

## Phase 4: Frontend
- [x] Tokens, fonts (self-hosted), ark icon, light/dark
- [x] Setup flow (admin bootstrap, storage enrollment, optional token)
- [x] Library (table desktop, list mobile), search/sort/filter, deep-linked inspector
- [x] Add model flow (resolve, confirm, queue)
- [x] Jobs view (progress, phase, per-file, logs, cancel/retry)
- [x] Model detail: revisions, integrity strip, files, provenance, actions
- [x] Settings (storage, token, export, sessions), failure states

## Phase 5: Tests and packaging
- [x] Integration tests (69, inventory in docs/testing.md)
- [x] Dockerfile, compose.yaml, .env.example, Unraid XML + icon
- [x] CI with SHA-pinned actions, SBOM, scanning, release workflow
- [x] SECURITY.md, threat model, docs

## Phase 6: QA and design pass
- [x] Playwright flows + screenshots (1440/768/390, light/dark, 4 states)
- [x] axe + keyboard + zoom + reduced motion + 1,000-model fixture
- [x] Impeccable critique / audit / polish; Taste checklist; before/after (docs/design-review/)

## Phase 7: Proof
- [ ] Docker Compose from clean checkout, tiny model archived — not run locally (no container runtime on this Mac); image built and smoke-tested in CI; native equivalent passed (scripts/smoke-native.sh)
- [x] Offline restore into empty appdata with network disabled, full verify (native, sandbox-exec; Docker variant scripted, not run)
- [x] README with real screenshot, handoff with acceptance checklist (docs/HANDOFF.md)

## Phase 8: Hierarchy and Discover (requested 2026-12-11)
- [x] Taxonomy: lab → family → version → release → builds; quantized uploads fold onto their
      release via Hub `base_model` tags, card front matter, quantizer naming, or the name
- [x] Manual grouping overrides, mirrored to the archive; offline backfill from disk
- [x] Library "By lab" view (default) with collapsible groups; inspector lineage and sibling builds
- [x] Discover: channels (For you, Trending, Most downloaded, New builds of your models, labs),
      explainable ranking, follows, dismissals, anonymous cached fetches, opt-out
- [x] Tests: 14 backend, 4 browser; axe on new pages; screenshots
- [x] Concept seed for the Discover surface (`seed` dealt 3/1/5; lab-channels structure built)

## Phase 9: Publish
- [x] README with badges, Mermaid diagrams, gallery
- [x] Pushed to github.com/cheesejaguar/llm-ark (public); tag v0.1.0
- [x] Image published to ghcr.io/cheesejaguar/llm-ark (0.1.0, 0.1, latest; linux/amd64; public, pulled anonymously)
