<p align="center">
  <img src="unraid/icon.png" width="96" height="96" alt="LLM Ark icon: a copper hull carrying an ink cabin">
</p>

<h1 align="center">LLM Ark</h1>

<p align="center"><b>Keep the weights when the cloud goes dark.</b><br>
A self-hosted seed vault for Hugging Face models, built for Unraid.</p>

<p align="center">
  <a href="https://github.com/cheesejaguar/llm-ark/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/cheesejaguar/llm-ark/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/cheesejaguar/llm-ark/actions/workflows/release.yml"><img alt="Release image" src="https://github.com/cheesejaguar/llm-ark/actions/workflows/release.yml/badge.svg"></a>
  <a href="https://github.com/cheesejaguar/llm-ark/pkgs/container/llm-ark"><img alt="Image: ghcr.io/cheesejaguar/llm-ark" src="https://img.shields.io/badge/ghcr.io-cheesejaguar%2Fllm--ark-1d1e1b?logo=docker&logoColor=white"></a>
  <img alt="Platform linux/amd64" src="https://img.shields.io/badge/platform-linux%2Famd64-9a5530">
  <a href="unraid/llm-ark.xml"><img alt="Unraid template" src="https://img.shields.io/badge/Unraid-template-f15a2c?logo=unraid&logoColor=white"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-2f6a55"></a>
  <br>
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776ab?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-SQLite-009688?logo=fastapi&logoColor=white">
  <img alt="React 19 + TypeScript" src="https://img.shields.io/badge/React_19-TypeScript-3178c6?logo=react&logoColor=white">
  <img alt="Tests: 129 backend, 23 browser" src="https://img.shields.io/badge/tests-129_backend_%C2%B7_23_browser-2f6a55">
  <img alt="WCAG 2.2 AA (axe clean)" src="https://img.shields.io/badge/a11y-WCAG_2.2_AA-474842">
  <img alt="No telemetry" src="https://img.shields.io/badge/telemetry-none-474842">
</p>

---

LLM Ark keeps an exact, usable copy of the models you care about on your own disks. It pins every
model to an immutable commit, downloads the whole repository, re-reads and hashes every byte
before calling it saved, and lets you verify it again at any time with no internet connection.
If a publisher changes or deletes a model, or the network goes away, your copy is still there and
works straight from disk.

![Library grouped by lab with the inspector open on a revision that has two missing files](docs/screenshots/inspector-1440-light.png)

<sub>Real screenshot from demo mode (synthetic catalog data). More in the <a href="#-screenshots">gallery</a>.</sub>

## ✨ Highlights

| | |
|---|---|
| 📌 **Pinned, complete snapshots** | A branch or tag resolves to one commit before anything downloads. Every file in the repo is kept: weights, config, tokenizer, model card, license. |
| 🔁 **Every revision side by side** | Each saved revision is its own folder. Archiving a newer one never touches an older one. |
| 🔬 **Verified means re-read** | Hashes are checked against the Hub while downloading, then every byte is read back from disk before an atomic publish. **Verify offline** repeats that whenever you like. |
| 🧩 **Integrity strip** | Every file of a revision drawn by size: verified, missing or damaged, with counts, the check date and method, and a jump to the problem files. |
| 🗂️ **Lab → family → version → builds** | The Library groups models the way you think about them. All quantizations of one release (original BF16, GGUF Q4_K_M…Q8_0, AWQ, MLX) sit together. |
| 🔭 **Discover** | An Overseerr-style feed of what is trending and popular on Hugging Face, with labs as channels you follow and picks that explain why they are there. |
| 🩹 **Repair without risk** | Missing or damaged files are fetched again for the same commit into a side copy; the copy you have only moves once the repaired one verifies. |
| 🧯 **Undoable removal** | Removing a revision moves it to quarantine on the same share. Permanent purge is a separate, typed confirmation. |
| 🧱 **Survives crashes and lost appdata** | Interrupted downloads resume. The library can be rebuilt from the archive alone, offline. |
| 🔒 **Locked down** | Admin sign-in, one-time setup code, Argon2id, CSRF and origin checks, read-only Hub tokens, non-root container with a read-only root filesystem. |

### Bring your existing collection

Use **Add model → Local collection** to preserve files from Hugging Face caches, Ollama,
LM Studio or GGUF folders. Local file sets stay separate from complete Hub revisions.
When adding a new revision, LLM Ark reuses matching weights with copy-on-write clones
where supported, or makes independent copies to save bandwidth.

Open **Use this model** on a verified revision for runtime commands and export. Configure
weekly or monthly offline checks and optional Unraid, Discord or ntfy alerts in **Settings**.
See [collections, space estimates and maintenance](docs/collections.md).

## 🚀 Install

### Unraid

**Upgrading from 0.1.0?** Back up private appdata before starting 0.2.0. The new
catalog schema requires a pre-upgrade copy for rollback. Read the
[upgrade and rollback guide](docs/install-unraid.md) before switching images.

> The template follows Unraid's Community Applications starter but has **not been submitted to
> Community Applications yet**, and LLM Ark has **not been validated on real Unraid hardware**.
> Start with a throwaway share. Full walkthrough: [docs/install-unraid.md](docs/install-unraid.md).

1. **Create a share** `ModelArchive`: primary storage Array, no secondary, and a **Minimum Free
   Space** larger than the largest single file you expect (for example 100 GB). A share can show
   terabytes free while no single disk can hold one 50 GB shard.
2. **Add the template.** On the Unraid console:
   ```bash
   curl -fsSL -o /boot/config/plugins/dockerMan/templates-user/my-llm-ark.xml \
     https://raw.githubusercontent.com/cheesejaguar/llm-ark/main/unraid/llm-ark.xml
   ```
   Then Docker → Add Container → Template → **llm-ark**. Defaults: `/config` →
   `/mnt/user/appdata/llm-ark`, `/archive` → `/mnt/user/ModelArchive`, WebUI port 8275, image
   `ghcr.io/cheesejaguar/llm-ark:0.2.0`.
3. **First run.** Open the container's Console and run `llm-ark setup-code`, open the WebUI,
   enter the code, and create your admin. Then choose **Use /archive as the archive**.
4. **Try it** with the 21 MB test model the empty Library suggests.

### Docker Compose

```bash
git clone https://github.com/cheesejaguar/llm-ark.git && cd llm-ark
cp .env.example .env                 # set LLM_ARK_CONFIG and LLM_ARK_ARCHIVE host paths
docker compose pull && docker compose up -d     # or build locally with docker compose up -d --build
docker compose exec llm-ark llm-ark setup-code
```

Open <http://127.0.0.1:8275>. Compose binds to loopback; for LAN or remote access put HTTPS in
front (Tailscale Serve or a reverse proxy, see [docs/access.md](docs/access.md)). Never forward
the port to the internet.

## 📸 Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/populated-1440-light.png" alt="Library grouped by lab, family, version and release, light theme"><br><sub>Library, grouped by lab · light</sub></td>
    <td width="50%"><img src="docs/screenshots/populated-1440-dark.png" alt="Library grouped by lab, dark theme"><br><sub>Library, grouped by lab · dark</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/discover-1440-light.png" alt="Discover For you channel with ranked picks and reasons"><br><sub>Discover · For you</sub></td>
    <td><img src="docs/screenshots/populated-list-1440-dark.png" alt="Flat sortable list view"><br><sub>List view · dark</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/download-active-1440-light.png" alt="A live transfer with bytes, rate, estimate and per-file progress"><br><sub>A transfer in progress</sub></td>
    <td><img src="docs/screenshots/share-offline-1440-light.png" alt="Archive share missing banner; rows read Unreachable · share offline"><br><sub>Share offline: nothing written, nothing claimed</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/inspector-390-dark.png" width="30%" alt="Phone: full-screen inspector with integrity strip, dark">
  <img src="docs/screenshots/discover-390-light.png" width="30%" alt="Phone: Discover feed">
  <img src="docs/screenshots/populated-390-light.png" width="30%" alt="Phone: grouped Library">
</p>

All screenshots are captured by the Playwright suite at 1440, 768 and 390 px in both themes:
[`docs/screenshots/`](docs/screenshots/).

## 🧭 How it works

```mermaid
flowchart LR
  subgraph Browser
    UI["React app<br/>Library · Discover · Transfers"]
  end
  subgraph Container["LLM Ark container (non-root, read-only root)"]
    API["FastAPI<br/>auth · CSRF · SSE"]
    SUP["Supervisor<br/>one job at a time"]
    RUN["Runner (child process)<br/>model-mirror engine"]
    DB[("SQLite catalog<br/>/config")]
  end
  HF["huggingface.co<br/>+ its CDNs"]
  AR[("/archive share<br/>snapshots + manifests")]
  UI <-- "same-origin JSON + SSE" --> API
  API --> DB
  API --> SUP --> RUN
  RUN -- "pinned commit, resumable" --> HF
  RUN -- "stage → verify → atomic publish" --> AR
  API -. "Discover: anonymous listings, cached" .-> HF
```

What happens when you add a model:

```mermaid
sequenceDiagram
  actor You
  participant App as LLM Ark
  participant Hub as Hugging Face
  participant Disk as /archive
  You->>App: Add model (owner/name or URL)
  App->>Hub: Resolve branch → commit, file list, hashes
  App-->>You: Preview: commit, size, license, access, quantizations, space
  You->>App: Archive
  App->>Hub: Download exactly that commit (resumable)
  App->>Disk: Write into staging on the same share
  App->>Disk: Read every byte back, compare SHA-256 / git blob IDs
  App->>Disk: Write llm-ark.json, rename staging → snapshots/…/commit
  App-->>You: Saved and verified
```

Jobs survive restarts and never count as done just because a process exited:

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: storage ready
  running --> succeeded: published and read-back verified
  running --> failed: Hub error · disk full · I/O · mismatch
  running --> canceled: Stop (partial kept)
  running --> queued: container restarted (reconciled)
  failed --> queued: Retry download (resumes)
  canceled --> queued: Retry
  succeeded --> [*]
```

On disk, every snapshot describes itself and works without the app:

```text
/mnt/user/ModelArchive/
├── README-LLM-ARK.txt                    plain-text guide for whoever finds this later
├── .llm-ark/identity.json                archive identity (explicit enrollment)
├── .llm-ark/verifications/*.jsonl        every offline check, append-only
├── .llm-ark/catalog-backups/             consistent SQLite copies of the catalog
└── snapshots/<owner>/<repo>/<commit>/
    ├── llm-ark.json                      repo, commit, branch, license, every file's size and hashes
    └── models/<owner>/<repo>/            the model folder: point your runtime here
```

The download engine is an unmodified, pinned fork of
[xlr8harder/model-mirror](https://github.com/xlr8harder/model-mirror) (MIT). It keeps one revision
per archive root, so LLM Ark gives each revision its own root and publishes it with one atomic
rename. See [UPSTREAM.md](UPSTREAM.md) and the [layout spike](docs/spikes/upstream-layout.md).

## 🗂️ The Library hierarchy

Models are grouped by **lab → family → version → release → builds**. Quantized uploads are filed
under the release they were made from, using the base model the uploader declared on Hugging Face
(or, failing that, the archived model card or the repo's name). You can correct any grouping by
hand; corrections are saved on the archive share too.

```mermaid
flowchart LR
  L[Meta] --> F1[Llama 3.3] --> R1["70B Instruct"]
  R1 --> B1["Original · BF16<br/>meta-llama/Llama-3.3-70B-Instruct"]
  R1 --> B2["GGUF · Q4_K_M, Q5_K_M, Q8_0<br/>unsloth/Llama-3.3-70B-Instruct-GGUF"]
  L --> F2[Llama 3.1] --> R2["8B Instruct"] --> B3["Original · BF16"]
  Q[Qwen] --> F3[Qwen 3] --> R3["32B"]
  R3 --> B4["Original · BF16<br/>Qwen/Qwen3-32B"]
  R3 --> B5["AWQ<br/>Qwen/Qwen3-32B-AWQ"]
```

## 🔭 Discover

Discover treats labs like channels: follow Meta, Qwen, Mistral AI or anyone else and their new
models appear in **For you**, alongside what is trending and most downloaded. Every pick says why
it is there.

| Signal | Effect on For you |
|---|---|
| 📈 Hugging Face trending rank | strongest boost, scaled by rank |
| ⬇️ Downloads in the last 30 days, ❤️ likes | moderate boost |
| 🆕 Released in the last two weeks | boost |
| ⭐ From a lab you follow | boost |
| 🧬 Newer version of a family you keep, or a fine-tune of a release you keep | boost |
| 📦 Already saved, queued, dismissed, or just a quantized upload | left out (new quantizations get their own channel) |
| 💾 Probably larger than your free space | gentle penalty, said out loud |

Privacy: listings are fetched **anonymously** (your token is never sent and nothing about your
archive leaves the server), only when you open or refresh Discover, and cached for six hours. When
Hugging Face is unreachable you see the last list and how old it is. Turn Discover off in Settings
and LLM Ark contacts Hugging Face only for downloads and checks you start.

## 🛡️ Integrity and safety model

- **Bytes on disk are the truth.** The database is an index that can be rebuilt from the
  snapshots.
- **Nothing is implied.** "Intact" always comes with when and how it was checked. When the share
  is offline, rows say so instead.
- **Nothing changes a saved copy silently.** New revisions are new folders; repairs swap only
  after verifying; removals are undoable until you purge.
- **Model files are opaque bytes.** Nothing is imported, unpickled or executed. Model cards render
  without HTML, remote images or non-HTTPS links.

> [!WARNING]
> **A preserved copy is not a backup.** LLM Ark protects you from the publisher and the network.
> It does not protect you from losing the array, a fire, or a mistaken command. Keep a second,
> independent copy of the archive share somewhere else and verify it there.
> See [docs/restore.md](docs/restore.md).

Offline verification checks the files against the saved manifest. Keep an independent copy of
the manifest if other people can write to the share. Checksums cannot tell you whether a model
is safe or compatible with your software.

## 🔐 Security

Create the admin with a one-time setup code. The app protects the library with Argon2id
password hashing, expiring server-side sessions, CSRF and origin checks, and rate limits.
It accepts read-only Hub tokens and keeps the token file in private appdata by default.
The container defaults to UID 99 and GID 100. The supplied Compose and Unraid configurations
drop capabilities, disable privilege escalation and mount the root filesystem read-only.

New automatic and WebUI catalog backups exclude sign-in records. Protect older backups and
full CLI backups like appdata. See [backup privacy and restore](docs/restore.md#catalog-backup-privacy).

Details: [SECURITY.md](SECURITY.md) · [threat model](docs/threat-model.md).

## 📊 Quality

```mermaid
pie showData
  title Automated tests (152)
  "Archive, resume, crash recovery" : 16
  "Integrity, repair, restore" : 11
  "Storage states" : 17
  "Security" : 36
  "Taxonomy and Discover" : 14
  "Collections and reuse" : 8
  "Maintenance" : 7
  "Packaging and units" : 20
  "Browser E2E (Playwright)" : 23
```

| Check | Result |
|---|---|
| Backend integration suite (real model-mirror code against a local fake Hub) | 129 passed |
| Upstream model-mirror's own suite at the pinned commit | 482 passed, 1 skipped |
| Browser E2E: flows, axe WCAG 2.2 AA in both themes, keyboard, 320 px reflow, reduced motion | 23 passed |
| 1,016-model demo in Chromium, first rows / filter / grouped view | 233 ms / 62 ms / 336 ms |
| Real Hub proof: tiny model archived, then restored and verified with the network blocked | passed ([details](docs/testing.md#proof-runs)) |

Design process, critique and audit: [docs/design-process.md](docs/design-process.md),
[docs/design-review/](docs/design-review/).

## 🧰 Development

```bash
(cd backend && uv sync && uv run pytest)                    # integration + security suites
(cd frontend && npm ci && npm run build && npx playwright test)   # browser E2E, axe, screenshots
scripts/dev-server.sh demo 8276                           # loopback demo with synthetic data
scripts/smoke-native.sh                                   # real Hub tiny model + offline restore
scripts/smoke-compose.sh                                  # the same in Docker
```

Stack: Python 3.12, FastAPI, SQLite (WAL, appdata only), a supervised worker that runs each job in
a child process, React 19 + TypeScript + Vite built into one multi-stage image, same-origin JSON
and Server-Sent Events. Base images and CI actions are pinned by digest and SHA; releases publish
to GHCR with an SBOM and provenance attestation. Test inventory: [docs/testing.md](docs/testing.md).

## 🗺️ Not in v1

Selective downloads from the Hub, datasets and Spaces, torrent publishing or seeding,
multi-user accounts, an inference server, a cloud account, telemetry.

## 🙏 Credits and license

LLM Ark is MIT licensed ([LICENSE](LICENSE)); third-party notices in [NOTICE.md](NOTICE.md). The
MIT license covers this app only: **every archived model keeps its own license.** Download engine:
[model-mirror](https://github.com/xlr8harder/model-mirror) by xlr8harder (MIT). Fonts: Archivo and
JetBrains Mono (OFL). LLM Ark is independent and not affiliated with Hugging Face or the
model-mirror author.
