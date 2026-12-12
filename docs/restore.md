# Archive, restore and verify offline

## What is on the share

```
ModelArchive/
  README-LLM-ARK.txt                     plain-text explanation for whoever finds this later
  .llm-ark/identity.json                 archive identity (random UUID)
  .llm-ark/verifications/*.jsonl         verification history when the archive is writable
  .llm-ark/catalog-backups/*.sqlite3     consistent copies of the app's catalog
  snapshots/<owner>/<repo>/<commit>/
    llm-ark.json                         portable manifest: repo, commit, requested ref,
                                         license, every file's size, SHA-256, git blob ID,
                                         and the Hub's own hash for it
    llm-ark-job.json                     download provenance (attempts, resumed bytes)
    models/<owner>/<repo>/               the model, usable directly
      .manifest .verification .model-mirror/snapshot.json   model-mirror's records
```

Everything needed to verify and use a model is inside its snapshot folder. Nothing in
`/config` is required to read the archive.

Local imports have `partial: true`, source kind `local` and their own inventory ID.
Their manifest covers only the collected files. Verify the saved copy against its recorded
hashes. Restore damaged imports from a known-good backup or the original collection.
Hub repair is only available for complete published revisions.

## Catalog backup privacy

Automatic and WebUI backups are prepared in private appdata before the catalog is
copied to the share. Allow space on appdata for the working database and a temporary
copy during compaction. Restoring one of these backups requires creating the admin again.
Schedule settings and alerts are also omitted. Model identifiers, job logs and local paths remain in the catalog. Restrict access to
the share, especially to older backups that can also contain authentication records.

For a full database backup including login records, use
`llm-ark backup-db --to /config/private-backup.sqlite3` inside the container and
protect that file like appdata. The Hugging Face token lives separately in the
secrets folder or the configured secret mount.

## A preserved copy is not a backup

LLM Ark keeps an exact copy of what the publisher released, on your storage. That protects
you from the publisher or the internet. It does **not** protect you from losing the array,
a fire, a bad command, or ransomware. For that you need a second, independent copy:
another machine, an external disk you unplug, or off-site storage. Copy the whole share
(including hidden files) and verify it there.

## Copy the archive to another machine

```bash
# On the source (Unraid console or any machine with the share mounted):
rsync -a --info=progress2 /mnt/user/ModelArchive/ /mnt/disks/external/ModelArchive/
# -a keeps hidden files, permissions and timestamps; do not use a tool that skips dotfiles.
```

## Restore with no internet access

1. On the new host, start LLM Ark with **empty** appdata and the copied folder mapped to
   `/archive`. It can run with networking disabled (`docker run --network none …`).
2. Create the admin with `llm-ark setup-code`.
3. LLM Ark reports *Existing archive found. Not adopted yet.* It never adopts on its own.
4. **Inspect read-only** lists every snapshot with size and last recorded verification;
   nothing is written.
5. **Adopt this archive** rebuilds the library from the manifests (no payload is read or
   changed). Models show *Not verified on this server*.
6. Open each model → **Verify offline**. The worker re-reads every byte and compares the
   SHA-256 and git blob ID against both the archived manifest and the Hub's recorded hash.
   No Hugging Face access is needed.

`scripts/smoke-compose.sh` automates this with Docker (archive, copy, restore into a
`--network none` container with empty appdata, adopt, verify); `scripts/smoke-native.sh`
does the same without Docker, blocking the restored instance's network with
`sandbox-exec` (macOS) or `unshare -rn` (Linux).

## Without LLM Ark at all

```bash
cd ModelArchive/snapshots/<owner>/<repo>/<commit>
python3 - <<'EOF'
import hashlib, json, pathlib
m = json.load(open("llm-ark.json")); root = pathlib.Path(m["payload_dir"])
bad = 0
for f in m["files"]:
    h = hashlib.sha256()
    with open(root / f["path"], "rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            h.update(chunk)
    ok = h.hexdigest() == f["sha256"]
    bad += not ok
    print("ok " if ok else "BAD", f["path"])
print("all files intact" if not bad else f"{bad} file(s) differ")
EOF
```

A checksum match proves the bytes are exactly what was archived at that commit. It says
nothing about whether the model works in your software or is safe to run.
