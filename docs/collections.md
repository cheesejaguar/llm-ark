# Local collections, storage and maintenance

## Connect existing models

Keep the archive and appdata on separate dedicated paths. Map a collection of model files
read-only to `/import` and set `LLM_ARK_IMPORT_DIR=/import`. Keep credentials, personal
files and appdata out of that mapping. The container checks the mount and refuses a
writable source. For Hugging Face, mount the **hub** folder containing `models--…`
directories. For Ollama, mount **models** with both `manifests` and `blobs`.
For LM Studio or loose weights, mount the model folder.

Optionally map a separate writable share to `/export` and set `LLM_ARK_EXPORT_DIR=/export`.
Unraid exposes both paths in the advanced template fields. Compose users who want both
can set `LLM_ARK_IMPORT` and `LLM_ARK_EXPORT` to existing host paths in `.env` and run

```bash
docker compose -f compose.yaml -f compose.collections.yaml up -d --build
```

In **Add model → Local collection**, choose **Scan collection**. Scanning reads metadata,
Ollama manifests and file signatures. It leaves the source untouched. A scan examines
up to 50,000 entries at depths up to 16, with up to 500 groups and 5,000 files per group.
If the limit is reached, mount a smaller folder. The scanner skips inaccessible or unsafe
paths. Only relative Hugging Face links that resolve to the same repository's blob store
are eligible. See the [Hub cache layout](https://huggingface.co/docs/huggingface_hub/guides/manage-cache).

- **Import offline** copies a file set into a private local library entry, hashes the original
  bytes during copying, then re-reads the copy. Known blob digests must match. A local
  manifest has `partial: true` and an inventory ID in place of a Hub commit. This ID
  identifies the scanned file metadata. Individual SHA-256 hashes track file integrity.
  A GGUF file or its named shards form a set. An Ollama entry includes its model layer.
  Folder imports include recognized weights and common model metadata. Local sets carry
  no claim that every file needed to run a model is present. Keep the original or an
  independent backup for recovery. Verify offline, export, quarantine and restore work
  without the source mount once the job finishes.
- **Match on Hub** prefills known repository information. Review it before choosing
  **Look up**. Only the lookup contacts the Hub. The preview estimates candidates by
  cache digest or matching filename and size. When you confirm, the mirror checks each
  reused file against the pinned plan and fetches any missing or mismatched files.
  The complete snapshot has a separate identity. Model bytes are never uploaded.

## Space and reuse

When previewing a new Hub revision, LLM Ark searches up to 20 recent revisions of that
repository for matching hashes and sizes. Only snapshots verified locally as intact
qualify. It probes the staging filesystem for copy-on-write support. Linux uses
[FICLONE](https://man7.org/linux/man-pages/man2/ioctl_ficlone.2.html) and macOS uses
`fclonefileat`. An ordinary independent copy still saves network traffic. Revisions
never share writable hard links. Repair uses its existing, separate staging process.

The estimate excludes candidate clone bytes when the probe succeeds. Free space, per-disk
allocation on Unraid, actual clone support across disks, a changed file, or a missing source
can change the result. Leave room for a full copy plus overhead. Filesystem sharing is
local to that filesystem. Copying an archive to another machine can require its full
logical size. Transfers reports bytes cloned or copied to staging.

## Use an archived model

After a successful local verification, open the revision and expand **Use this model**.
Enter the archive root as mounted on the runtime machine. Map the archive read-only.
The path stays in this browser. Inspect the generated POSIX shell command before running
it on the runtime host. LLM Ark does not execute model code. Check model architecture,
license, tokenizer requirements and available memory independently.

- [Ollama](https://docs.ollama.com/import) supports importing a compatible GGUF or
  Safetensors directory through a temporary Modelfile.
- [LM Studio](https://lmstudio.ai/docs/cli/local-models/import) uses `lms import --copy`
  to preserve the archived file.
- [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/cli/README.md)
  uses `llama-cli -m` on the selected GGUF.

The command picker covers single-file GGUF and, for Ollama, top-level Safetensors with
a configuration file. For split weights and other layouts choose **Export verified copy**
and configure the runtime manually. Exports copy the entire file set and rehash the result
before publication. Existing destinations and incomplete export folders are preserved.

## Set a maintenance window

Under **Settings → Integrity checks and alerts**, choose weekly or monthly, a day,
a UTC start hour and the length of the window. Monthly dates are limited to 1–28
so they occur in every month. The default is manual verification. Only one job runs
at a time. Already queued work takes priority. A round tracks its last completed revision
in appdata. A check already running can finish after the window or a pause. The next
revision waits until the next open daily window. An interrupted check starts hashing
that revision again. A missed round can catch up in a later window.

Checks are offline by default. Enabling the optional Hub check looks up saved repositories
from labs you follow in Discover during a sweep. It never downloads a new revision.
An unavailable listing can also mean a rename or an access change. Integrity problems,
disappearing followed models and low space appear under **Recent alerts**. The default
low-space threshold is 10% of the whole share. Choose Off to disable it.

### Optional notifications

External delivery is disabled by default. Put one HTTPS URL on one line in the indicated
private file. Restrict file permissions to the container user. Save the corresponding
checkbox in Settings. Webhook destinations never appear in the API or catalog backups.

| Channel | Private file | Accepted destination |
|---|---|---|
| [Discord](https://docs.discord.com/developers/resources/webhook) | `/config/secrets/discord_url` | `https://discord.com/api/webhooks/<id>/<token>` |
| [ntfy](https://docs.ntfy.sh/publish/) | `/config/secrets/ntfy_url` | `https://ntfy.sh/<private-random-topic>` |

Messages can contain private model names. Use an unguessable ntfy topic, protect the
webhook and avoid third-party delivery for sensitive collections. Failed deliveries
are marked in recent alerts. The app keeps 30 events and does not retry external sends.

For native Unraid messages, select **Unraid notification inbox**. Schedule the following
on the **host** with User Scripts, substituting the actual appdata path and trusted
checkout location. Use a script stored outside any container-writable folder.

```bash
bash /path/to/llm-ark/scripts/unraid-notify.sh /mnt/user/appdata/llm-ark/notifications
```

The helper sends a fixed warning through Unraid's notification command and acknowledges
each delivered file. It never reads or executes message contents. The queue holds 100
pending files. The container needs no host shell access or Docker socket. Shared catalog
backups omit scheduling state, alerts and delivery preferences. Reconfigure them after
recovering from a shared backup.
