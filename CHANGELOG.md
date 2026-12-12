# Changelog

## 0.2.0 — 2026-12-11

- Import file sets offline from read-only collections or reuse them when saving a complete Hub revision.
- Reuse matching bytes with independent copy-on-write clones where supported.
- Schedule verification and opt into alerts, followed-lab checks and external notifications.
- Generate local runtime commands, export verified copies and check Unraid storage permissions.
- Harden filesystem writes, improve interruption recovery and reduce catalog and idle disk overhead.
- Shared catalog backups omit login records and notification settings. Protect previous backups.
  Save a private pre-upgrade backup before the schema migration.

## 0.1.0 — 2026-12-11

First release candidate. Not yet validated on real Unraid hardware.

### Archive
- Add a model by repo ID or Hugging Face URL; branch or tag resolved to an exact commit and
  previewed (files, size, declared license, access, duplicates, free space, quantization
  explainer) before anything downloads.
- Complete snapshots per revision in `snapshots/<owner>/<repo>/<commit>/`, each with a portable
  `llm-ark.json` manifest and model-mirror's integrity records.
- Downloads run in staging on the same share, are re-read and hashed, then published by one
  atomic rename. Interrupted downloads resume; restarts are reconciled.
- Verify offline (full rehash), same-commit repair that never mutates the saved copy until the
  repaired one verifies, quarantine with undo, typed-confirmation purge, verified export.
- Explicit archive enrollment with an identity marker; fail closed when the share is missing,
  swapped or read-only. Adopt an existing archive and rebuild the library from disk, offline.

### Library and Discover
- Library grouped by lab → family → version → release → builds, so every quantization of a
  release sits together; flat sortable list view; deep-linked inspector with the integrity strip.
- Discover: trending, most downloaded, new builds of your models, followable labs, and an
  explainable "For you" ranking. Anonymous, cached, opt-out.

### Platform
- One multi-stage image (`ghcr.io/cheesejaguar/llm-ark`), non-root, read-only root, no
  capabilities; Unraid template; loopback Compose.
- Admin login with one-time setup code, Argon2id, server-side sessions, CSRF and Origin checks,
  Hub-only outbound traffic, token never returned.
- Download engine: xlr8harder/model-mirror at `3b97778`, unmodified.
