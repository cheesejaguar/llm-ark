# Security

## Reporting

Please report vulnerabilities privately through GitHub's "Report a vulnerability"
(Security Advisories) on this repository rather than a public issue. Include the
version (`llm-ark --version`), how it is deployed, and steps to reproduce. There is no
bug bounty. Expect an acknowledgement within a week.

## Supported versions

Only the latest release receives fixes during the 0.x series.

## What LLM Ark defends

See `docs/threat-model.md` for trust boundaries, defenses, trade-offs and residual risk.
The short version:

- Every page and API call requires a signed-in admin, even on a LAN. The first admin is
  created with a one-time code printed inside the container (`llm-ark setup-code`) or a
  mounted secret file; there is no default password and no first-visitor takeover.
- Passwords use Argon2id. Sessions are random, server-side, expiring, rotated at login,
  and carried in an `HttpOnly`, `SameSite=Strict` cookie (`Secure` in HTTPS mode). Every
  write needs a per-session CSRF token and a same-origin `Origin`/`Referer`.
- Login, setup and lookups are rate limited. Forwarded headers are ignored unless a
  trusted proxy is configured.
- Hugging Face input is reduced to a validated repo ID and revision; request URLs are
  built server-side against `https://huggingface.co`. Outbound HTTP is restricted to
  Hugging Face hosts over TLS with certificate checks, never to private addresses, and
  the token is only sent to the Hub host itself.
- The token is stored with owner-only permissions under `/config/secrets` (or read from a
  read-only secret file), validated as read-only, never returned to the browser, and
  redacted from logs, job output and diagnostics.
- Model files are opaque bytes: never imported, unpickled or executed. Model cards render
  without raw HTML, remote images or non-HTTPS links.
- File operations reject traversal and symlinks; deletion only ever touches LLM Ark's own
  quarantine folder after a typed confirmation.
- The container runs as a non-root user with a read-only root, no capabilities, no new
  privileges, bounded tmpfs, bridge networking, and no Docker socket.

## Development-only switches

`LLM_ARK_DEV=1` unlocks test conveniences: a loopback fake Hub endpoint, a non-mount
archive folder, and fault injection (`LLM_ARK_ENABLE_FAULTS`). None of them work without
`LLM_ARK_DEV=1`, and the shipped image and templates never set it.
