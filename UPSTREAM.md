# Upstream: model-mirror

LLM Ark is a deliberate fork-in-place of
[xlr8harder/model-mirror](https://github.com/xlr8harder/model-mirror), which does the
downloading, resuming and Hub-hash verification. LLM Ark adds the web app, revision
history, enrollment, jobs and packaging around it.

| | |
|---|---|
| Location | `vendor/model-mirror/` (git subtree, upstream history preserved) |
| Pinned commit | `3b97778627abfb01e4542ecfe01b79d59ea3159e` (0.3.2 + test vectors, 2026-10-08) |
| License | MIT, © 2026 xlr8harder (`vendor/model-mirror/LICENSE`, kept verbatim) |
| Patches | **None.** `git diff 3b97778 -- vendor/model-mirror` is empty by policy. |
| Dependency pins | `huggingface-hub 1.20.1`, `hf-xet 1.5.1`, `httpx 0.28.1`, `pyyaml 6.0.3` (upstream's own lock) |

## Contract we rely on (verified against the pinned code)

- `config.archive_path(config, repo_id)` = `<directory>/models/<owner>/<repo>`: exactly
  one canonical revision per repo per archive root.
- `mirror(config, repo_id, revision=<commit>)` resolves, freezes `snapshot.json`, streams
  into `NAME.incomplete`, verifies each file against the Hub's LFS SHA-256 / git blob ID
  and atomically renames; rerunning resumes from the frozen plan.
- `verify_remote(root, files)` with no manifest shortcut rehashes every byte.

## How LLM Ark uses it without patches

Each revision gets its own upstream root. Downloads run in
`/archive/.llm-ark/staging/<key>/` (an upstream root); after LLM Ark's own read-back
rehash it writes `llm-ark.json` and renames the whole root to
`/archive/snapshots/<owner>/<repo>/<commit>/`. The model files therefore live at
`snapshots/<owner>/<repo>/<commit>/models/<owner>/<repo>/` together with upstream's
`.manifest`, `.verification` and `.model-mirror/snapshot.json`.

We never call `repair --update` on a saved copy. Same-commit repair hard-links the intact
files into a fresh staging root, lets upstream fetch only what is missing, verifies, and
swaps folders. See `docs/spikes/upstream-layout.md` for the proof run.

## Taking an upstream update

```bash
git fetch https://github.com/xlr8harder/model-mirror.git main
git log --oneline 3b97778..FETCH_HEAD           # review every commit
git subtree pull --prefix vendor/model-mirror https://github.com/xlr8harder/model-mirror.git <new-commit>
# then: update the pin in this file, Settings → About (app.py UPSTREAM_PIN), and re-run
cd backend && uv lock && uv run pytest
```

If upstream changes its locked `huggingface-hub`, move LLM Ark's pins with it only after
the integration suite passes.

## Changes versus upstream

The application code in `backend/llm_ark/` is new. Nothing under `vendor/model-mirror/`
is modified. Torrent features from upstream are present in the vendored code but not used
or exposed by LLM Ark v1 (no publishing or seeding).
