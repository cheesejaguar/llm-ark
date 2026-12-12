# Threat model (v1)

## Assets

1. Archived model bytes and their integrity evidence on `/archive`.
2. The Hugging Face token (read-only by policy) under `/config/secrets`.
3. The admin account and sessions; the catalog database on `/config`.
4. The host: disks, other shares, the Docker daemon.

## Trust boundaries and actors

| Boundary | Untrusted side | What crosses |
|---|---|---|
| Browser ↔ app | Other tabs and pages in the owner's browser; other LAN devices; anything that can reach the published port | HTTP requests, cookies |
| App ↔ Hugging Face | Repo metadata, README text, file contents, redirects | HTTPS responses |
| App ↔ archive share | Files placed by other software or people on the share | Directory entries, file bytes |
| Container ↔ host | — | Private appdata and the archive, plus optional read-only import and separate writable export |

Assumed hostile: a page open in the owner's browser (CSRF, DNS rebinding), a malicious or
compromised model repository (paths, README, oversized metadata), other devices on the LAN.
Assumed trusted: the Unraid host and its root user, the Docker daemon, whoever can run
`docker exec` into the container (they can mint a setup code or reset the password).

## Defenses

| Threat | Defense | Where |
|---|---|---|
| First-visitor takeover | Admin creation needs a one-time code from inside the container or a mounted secret file; codes are hashed, single-use, expire in 30 min, rate-limited | `auth.py`, `app.py` |
| Password guessing | Argon2id (64 MiB, t=3); per-IP and per-user lockout; constant-time dummy verify for unknown users | `auth.py` |
| Session theft / fixation | 256-bit random tokens stored as SHA-256; server-side expiry (idle 7 d, absolute 30 d); rotation at login and password change; `HttpOnly` + `SameSite=Strict` (+ `Secure` in HTTPS mode) | `auth.py`, `app.py` |
| CSRF / cross-site writes | Per-session CSRF header on every write; `Origin`/`Referer` must equal the server's own origin or a configured public origin; `Sec-Fetch-Site: cross-site` refused | `app.py` |
| DNS rebinding | SameSite=Strict cookies are not sent to a rebinding hostname; writes need same-origin + CSRF; optional `LLM_ARK_ALLOWED_HOSTS` | `app.py` |
| Spoofed client IPs | `X-Forwarded-*` ignored unless the peer is in `LLM_ARK_TRUSTED_PROXIES` | `app.py` |
| SSRF via model input | Only repo IDs / huggingface.co model URLs accepted; URLs built server-side; httpx hook allows https to `huggingface.co`/`hf.co` and subdomains only, blocks private/loopback/link-local addresses, strips `Authorization` off non-Hub hosts | `hub.py`, `netguard.py` |
| Token leakage | Token never in argv, env (path only), API responses, logs or the archive; redaction filter on logs and job output; write-capable tokens rejected | `hub.py`, `redact.py`, `supervisor.py` |
| Malicious repo paths | Upstream payload-path validation (no absolute, `..`, backslash, reserved names) at preview time and again in the worker; symlinked parents refused | `hub.py`, `layout.py`, upstream `payload.py` |
| Malicious README | Rendered client-side with raw HTML skipped, images replaced by text, only `https:` links with `noopener noreferrer`; served with a sandbox CSP | `SafeMarkdown.tsx`, `app.py` |
| Code execution from models | Payloads are bytes: no `transformers`, no pickle, no `trust_remote_code`; the worker hashes and copies only | `runner.py` |
| Writing to the wrong place | Explicit enrollment of an empty, distinct mount; identity marker checked by the API and again by the worker right before writing and publishing; fail closed when missing or different | `storage.py`, `runner.py` |
| Destroying good copies | New revisions are new folders; repair builds a hard-linked staging copy and swaps only after full verification; removal is a same-filesystem move with undo; purge only inside quarantine, path- and manifest-checked, typed confirmation | `runner.py`, `app.py` |
| Discover data | Listing responses are untrusted: repo IDs validated, only names, numbers and tags rendered as text, no remote images or HTML, no token sent, bounded list sizes, 6 h cache, fetched only when the page is opened or refreshed, switch in Settings | `discover.py`, `Discover.tsx` |
| Container escape impact | Non-root (99:100), read-only root, `cap-drop ALL`, `no-new-privileges`, bounded tmpfs, no Docker socket, no host network, no GPU | `Dockerfile`, `compose.yaml`, `unraid/llm-ark.xml` |
| Supply chain | Locked Python and npm dependencies; base images pinned by digest; CI actions pinned by commit SHA; dependency, license and image scanning; SBOM; attested GHCR release from tags only | `.github/workflows/` |

New shared catalog backups exclude authentication records and token account metadata.
LLM Ark compacts the filtered database on appdata before writing it to the archive.
The explicit `backup-db --to` command makes a full private copy.

## Collections and alerts

The importer scans a separate, operator-selected read-only mount. API requests identify
inventory entries by ID. The scanner opens path components relative to directory handles
and accepts cache links only to a blob inside that same repository. Imported file sets
do not trigger network requests. Matching a collection to a Hub revision is an explicit
online action. Runtime commands are text for the operator to review.

Notifications use a separate opt-in HTTPS client restricted to the configured Discord
webhook or ntfy.sh topic. Redirects are refused. Keep the URL files in trusted private
appdata. Model names can appear in messages. The optional Unraid helper emits a fixed
warning and never runs code supplied by the app. See [configuration](collections.md).

## Trade-offs

- **Read-back verification doubles disk reads** for each download. We accept the time cost
  so "verified" means the bytes on disk were re-read, not just hashed while streaming.
- **No HTTPS inside the container.** TLS belongs to a reverse proxy or Tailscale Serve; the
  app supports `Secure` cookies and trusted-proxy headers for that setup.
- **Single admin account.** No roles or multi-user model in v1.
- **Setup code via container console.** Anyone with Docker access on the host can create
  the admin or reset the password; that person already controls the server.

## Residual risks

- Xet chunk transfers run inside the Rust `hf_xet` library and bypass the httpx host
  policy; their endpoints come from Hub-signed metadata. Files are still hash-checked
  against the Hub's recorded hashes before publishing.
- A compromised Hugging Face (or TLS interception with a trusted CA) could serve a
  consistent fake repository at resolve time. Integrity then proves faithfulness to what
  the Hub claimed at that moment, not authenticity of the publisher.
- Kernel `flock` does not coordinate writers on different hosts over SMB/NFS. Run one
  LLM Ark per archive share.
- An attacker with write access to the share can tamper with files and manifests
  together; offline verification detects payload changes against the recorded manifest
  but not a coordinated rewrite of both. Keep an independent backup.
- Publishing the port without TLS on an untrusted network exposes the login to sniffing.
- Discover reveals to Hugging Face (as any anonymous visitor would) that this server
  requested public model listings, which followed lab names it asked about and, in
  the quantizations channel, the public release IDs it searched for. LLM Ark excludes
  models marked private in the catalog from these searches.
- Grouping is heuristic when a repo declares no base model; a wrong group is cosmetic and
  can be corrected, it never changes what is stored or verified.
