# Installing on Unraid

> Status: written from Unraid's documentation and the Community Applications starter
> template. **Not yet validated on a real Unraid server**, and the template has not been
> submitted to or accepted by Community Applications.

Save a private pre-upgrade appdata backup before changing images.
See [the collections guide](collections.md) for optional import, export and alert setup.

## 1. Create a dedicated archive share

Shares → Add Share:

| Setting | Value | Why |
|---|---|---|
| Name | `ModelArchive` | Becomes `/mnt/user/ModelArchive` |
| Primary storage | Array | Long-lived bulk data; parity protected |
| Secondary storage | None | Downloads go straight to the array; no mover shuffling multi-GB files |
| Allocation method | High-water (default) or Fill-up | Either works |
| Split level | Automatically split any directory as required | A snapshot folder may span disks; files are never split |
| Minimum free space | Larger than the largest single file you expect, plus headroom (e.g. **100 GB** for 70B-class models with ~50 GB shards) | Unraid checks free space per disk when a file is created. A share can show terabytes free while no single disk can hold one 50 GB shard; Minimum Free Space makes Unraid pick a disk that can. |
| Export (SMB) | Off or read-only | LLM Ark is the only writer; browsing is fine, writing from elsewhere is not |

Use one LLM Ark container per share. File locks do not coordinate two writers across
machines.

## 2. Install the container

Until the template is listed in Community Applications, add it manually. On the Unraid
console:

```bash
curl -fsSL -o /boot/config/plugins/dockerMan/templates-user/my-llm-ark.xml \
  https://raw.githubusercontent.com/cheesejaguar/llm-ark/main/unraid/llm-ark.xml
```

Then Docker → Add Container → Template → **llm-ark**. The image is
`ghcr.io/cheesejaguar/llm-ark:0.2.0`.

Mappings (defaults in the template):

| Container | Host | Notes |
|---|---|---|
| `/config` | `/mnt/user/appdata/llm-ark` | Catalog DB, sessions, token. Keep on the cache pool. If your appdata share is not exclusive, prefer `/mnt/cache/appdata/llm-ark` so SQLite bypasses the FUSE layer. **Never a network share.** |
| `/archive` | `/mnt/user/ModelArchive` | The models |
| `/export` | *(optional)* | A separate folder for verified copies; also set `LLM_ARK_EXPORT_DIR=/export` |
| Port 8275 | 8275 | WebUI |

The template's Extra Parameters run the container as `99:100` (nobody:users) with a
read-only root, a 512 MB `/tmp`, all capabilities dropped and no new privileges. Bridge
networking only.

## 3. Permissions

The container user (UID 99, GID 100 by default) needs read and write access to
`/mnt/user/appdata/llm-ark` and to `/mnt/user/ModelArchive`. New Unraid shares already
belong to `nobody:users`. LLM Ark never changes ownership of existing files. If you see
"Permission denied … uid 99", fix the share's ownership with *Tools → New Permissions* on
that share only, or set a different `--user` that owns it.

## 4. First run

1. Start the container. Open its **Console** (Docker tab → icon → Console) and run
   `llm-ark setup-code`. Copy the code (valid 30 minutes, single use).
2. Open the WebUI, enter the code, choose an admin username and a passphrase.
3. LLM Ark checks `/archive`: mounted, readable, writable, free space, filesystem. If the
   folder is empty, choose **Use /archive as the archive**. This writes a random identity
   marker into `.llm-ark/identity.json`; from then on LLM Ark refuses to write if the share
   is missing, swapped, or replaced by an empty folder (for example after a typo in the
   host path).
4. Add a public model, e.g. `trl-internal-testing/tiny-Qwen2ForCausalLM-2.5`, to check
   the whole path end to end.

Private or gated models: request access on the model's Hugging Face page first, then in
Settings save a **read-only** (or fine-grained read) token from that account.

## 5. Remote access

Publishing port 8275 makes LLM Ark reachable by every device that can reach your server's
IP; it does not limit access to your LAN. For access away from home use Tailscale (Serve
gives you HTTPS) or an HTTPS reverse proxy, and set `LLM_ARK_COOKIE_SECURE=true`,
`LLM_ARK_PUBLIC_ORIGINS=https://your-name`, and `LLM_ARK_TRUSTED_PROXIES=<proxy IP>`.
Never port-forward 8275 to the internet. See `docs/access.md`.

## Upgrades and rollback

- Pin a version tag in the template (`ghcr.io/cheesejaguar/llm-ark:0.2.0`), not `latest`.
- Before upgrading: Settings → **Back up catalog now** (writes a consistent SQLite copy to
  `ModelArchive/.llm-ark/catalog-backups/`). New shared backups omit admin accounts,
  sessions, setup codes, rate limits, token metadata, previews and cached Discover listings.
  Earlier backups can contain password hashes and session records. Restrict access to
  those copies, including backups stored off the server.
- Change the tag and apply. Catalog migrations run at start-up and only move forward.
- To roll back: stop the container, restore the pre-upgrade catalog backup into
  `/mnt/user/appdata/llm-ark/llm-ark.sqlite3` (delete the `-wal`/`-shm` files next to it),
  set the old tag and start. If prompted for setup, run `llm-ark setup-code` in the
  container and create the admin again. Only restore trusted backups. Older versions
  refuse newer catalog schemas. If no backup exists, empty appdata plus **Adopt existing archive** rebuilds
  the library from the snapshots.

## Uninstall without losing models

Remove the container and, if you like, `/mnt/user/appdata/llm-ark`. **The models stay**
in `/mnt/user/ModelArchive`: each snapshot is a normal folder you can use or copy
directly, and a later install can adopt the archive. Only delete the share itself if you
mean to delete the models.

## Validate a test installation

From a checkout on the Unraid host, run `bash scripts/check-unraid.sh llm-ark`.
Pass a different container name if needed. It prints the mappings, isolation checks,
appdata access, optional collection permissions, API health and free bytes. It makes
no changes to the archive. Confirm that the printed host paths match your intended shares.

On a disposable share, use the WebUI test model, run **Verify offline**, and check the
read-only collection and independent export with a small non-sensitive fixture. Restart
the container and verify again. Use a fresh appdata folder and a copy of the archive for
a recovery drill. For a real upgrade, preserve a private pre-upgrade backup until the
new version has passed these checks.

## Community Applications submission

The [submission portal](https://ca.unraid.net/submit/help) uses the public repository,
root `LICENSE`, [repository profile](../ca_profile.xml) and [application template](../unraid/llm-ark.xml).
The template keeps its existing raw URL. Confirm the pinned image is publicly pullable
and matches the tested version. Run Validate and Scan on the published repository after
XML changes. The repository owner must review the submission terms and submit for review.
