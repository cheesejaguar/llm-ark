# Spike: unpatched model-mirror under a per-revision layout

Date: 2026-12-11. Upstream: `vendor/model-mirror` at `3b97778` with
`huggingface-hub 1.20.1`, `hf-xet 1.5.1` (upstream's locked versions).
Script: `backend/spikes/upstream_layout_spike.py`, run with a throwaway `HOME`,
`HF_TOKEN*` unset and `HF_HUB_DISABLE_IMPLICIT_TOKEN=1` (no token used).

Fixture: `trl-internal-testing/tiny-Qwen2ForCausalLM-2.5`
- `main` resolved to **`edca82771e1fad8f0b7ce110ffe770c682043fec`**
- 12 files, 20,757,065 bytes (repo_info sizes)

| Step | Result |
|---|---|
| Resolve `main` with `HfApi.repo_info(files_metadata=True)` | commit above |
| Upstream `mirror(config, repo, revision=<commit>)` in a child process, `Config.directory` = isolated staging root | started |
| Kill child once a non-empty `.incomplete` exists | killed with `added_tokens.json.incomplete` = 605 bytes; upstream `.verification` = `in_progress` |
| Rerun same pinned mirror | exit 0; upstream reused the frozen `snapshot.json`; `.verification` = `clean` |
| `verify_remote(payload, snapshot.files)` (full rehash, no Hub) | ok, 12 files |
| `os.rename(staging, snapshots/<owner>/<repo>/<commit>)` | ok (same filesystem) |
| Re-verify at published path: cached manifest, then full rehash | both ok; mtime-keyed manifest rows survive the rename |

Findings that shape the adapter:
- Upstream's one-canonical-revision contract is in `config.archive_path`
  (`directory/models/<owner>/<repo>`). Giving each revision its own
  `Config.directory` stores revisions side by side with **no upstream patch**.
- `requested_revision` in upstream's `.verification` becomes the commit when
  we pin; LLM Ark records the user's branch/tag in its own `llm-ark.json`.
- Upstream leaves an empty `.model-mirror/tmp/downloads` and a
  `runtime-cache.lock` in the root after success; harmless, kept.
- The kill landed on a small file, so mid-file Range resume is exercised by
  the integration suite against a local fake Hub instead of the real Hub.
- A parent process calling `HfApi` writes under `$HOME/.cache`; the app
  points `HF_HOME` at a tmpfs path so nothing lands on the container root.
