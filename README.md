# LLM Ark

**Keep the weights when the cloud goes dark.**

LLM Ark is a self-hosted Hugging Face model archive for Unraid (and any Docker host). It
pins every model to an exact commit, downloads the complete repository, re-reads and hashes
every byte before calling it saved, and lets you verify the copy offline at any time. If a
publisher changes or removes a model, or the internet goes down, your copy is still there,
usable straight from disk.

![LLM Ark library with the model inspector open on a revision that has two missing files](docs/screenshots/inspector-1440-light.png)

*Real app screenshot, demo mode (synthetic catalog data).*

## What it does

- **Add model** by repo ID or `huggingface.co` model URL. LLM Ark resolves the branch or tag
  to an immutable commit and shows files, size, declared license, access, duplicates, free
  space, and why a repo with many quantizations is larger than one model file. Nothing
  downloads until you confirm, and the download uses exactly that commit.
- **Complete snapshots side by side.** Each revision lives in its own folder
  (`snapshots/<owner>/<repo>/<commit>/`). Archiving a new revision never touches an older one.
- **Verified means re-read.** Files are checked against the Hub's own hashes while
  downloading, then read back from disk and hashed again before an atomic publish.
- **Verify offline** rehashes every byte against the archived manifest and the Hub's recorded
  hash. The inspector's integrity strip shows each file, with counts and the date and method of
  the last check.
- **Repair** a damaged or incomplete revision from the same commit without touching the copy
  you have until the repaired one verifies. **Check for new revision** is read-only.
- **Remove** moves a revision to a quarantine folder on the same share with undo; permanent
  purge is a separate, typed confirmation.
- **Survives restarts and lost appdata.** Jobs resume after a crash; the library can be rebuilt
  from the snapshots themselves.

Not in v1: no cloud account, telemetry, model registry, inference server, partial archives,
torrent publishing or seeding.

## Install

### Unraid

Status: template written from Unraid's Community Applications starter; **not yet validated on
real Unraid hardware and not submitted to Community Applications**. Walkthrough with share
settings, permissions, upgrades and uninstall: [docs/install-unraid.md](docs/install-unraid.md).

1. Create a share `ModelArchive` (primary storage: Array, no secondary) with **Minimum Free
   Space** above the largest file you expect (e.g. 100 GB).
2. Add the container from [`unraid/llm-ark.xml`](unraid/llm-ark.xml): `/config` →
   `/mnt/user/appdata/llm-ark`, `/archive` → `/mnt/user/ModelArchive`, port 8275.
3. In the container's Console run `llm-ark setup-code`, open the WebUI, create the admin,
   then set up `/archive`.

### Docker Compose

```bash
cp .env.example .env        # set LLM_ARK_CONFIG and LLM_ARK_ARCHIVE host paths
docker compose up -d --build
docker compose exec llm-ark llm-ark setup-code
```

Open <http://127.0.0.1:8275>. Compose publishes on loopback only; for LAN or remote access put
HTTPS in front ([docs/access.md](docs/access.md)). The image is not published yet; Compose
builds it locally.

## Archive and restore

Every snapshot carries its own `llm-ark.json` manifest (repo, commit, requested branch, declared
license, each file's size, SHA-256, git blob ID and the Hub's hash) next to model-mirror's
integrity records. To restore on another machine, copy the **whole** archive folder including
hidden files, start LLM Ark with empty appdata, choose **Inspect read-only**, then **Adopt this
archive**, then **Verify offline**. No internet is needed.
Details and a no-app verification script: [docs/restore.md](docs/restore.md).

### A preserved copy is not a backup

LLM Ark protects you from the publisher and the network. It does not protect you from losing
the array, a fire, or a mistaken command. Keep a second, independent copy of the archive share
elsewhere (another machine, an unplugged disk, off-site) and verify it there.

A checksum match proves the files are exactly what was published at that commit. It does not
prove a model works, is safe, or runs in your software.

## How it works

- **Engine:** an unmodified, pinned fork of
  [xlr8harder/model-mirror](https://github.com/xlr8harder/model-mirror) (MIT) in
  `vendor/model-mirror`, history preserved. It keeps one revision per archive root, so LLM Ark
  gives each revision its own root and publishes it by atomic rename. See
  [UPSTREAM.md](UPSTREAM.md) and the [layout spike](docs/spikes/upstream-layout.md).
- **App:** Python 3.12, FastAPI, SQLite (WAL, on appdata only), one supervised worker that runs
  each job in a child process, React + TypeScript + Vite built into the image, same-origin JSON
  and Server-Sent Events.
- **Security:** admin login on every request (one-time setup code, Argon2id, server-side
  sessions, CSRF + Origin checks), Hub-only outbound traffic, the token never leaves the server,
  non-root read-only container. See [SECURITY.md](SECURITY.md) and the
  [threat model](docs/threat-model.md).
- **Design:** [PRODUCT.md](PRODUCT.md), [DESIGN.md](DESIGN.md),
  [design/DECISION.md](design/DECISION.md), [docs/design-process.md](docs/design-process.md).

## Development

```bash
cd backend && uv sync && uv run pytest          # 69 integration tests, fake Hub, real upstream code
cd frontend && npm ci && npm run build && npx playwright test   # browser E2E, axe, screenshots
scripts/dev-server.sh demo 8276                  # loopback demo with synthetic data
scripts/smoke-native.sh                          # real-Hub tiny-model archive + offline restore
scripts/smoke-compose.sh                         # same, in Docker
```

Test inventory: [docs/testing.md](docs/testing.md).

## License

LLM Ark is MIT licensed ([LICENSE](LICENSE)); third-party notices in [NOTICE.md](NOTICE.md).
The MIT license covers this app only: **every archived model keeps its own license.** LLM Ark is
independent and not affiliated with Hugging Face or the model-mirror author.
