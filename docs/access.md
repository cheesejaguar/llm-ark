# Access, HTTPS and proxies

LLM Ark serves plain HTTP on port 8275 and always requires a signed-in admin. Treat that
as fine for a trusted home LAN and nothing more.

- **Compose** publishes on `127.0.0.1` by default. Widen only behind TLS.
- **Unraid bridge** publishing makes the port reachable from anything that can reach the
  server; it is not a LAN-only switch.
- **Never** port-forward 8275 from your router.

## Tailscale (simplest HTTPS)

On the Unraid host (Tailscale plugin) run `tailscale serve --bg 8275`, then set:

```
LLM_ARK_COOKIE_SECURE=true
LLM_ARK_PUBLIC_ORIGINS=https://<machine>.<tailnet>.ts.net
```

## Reverse proxy (Nginx Proxy Manager, Caddy, Traefik, SWAG)

Proxy `https://ark.example.lan` to `http://<unraid-ip>:8275` with WebSocket/streaming
allowed (Server-Sent Events) and buffering off for `/api/events`. Then set:

```
LLM_ARK_COOKIE_SECURE=true
LLM_ARK_PUBLIC_ORIGINS=https://ark.example.lan
LLM_ARK_TRUSTED_PROXIES=<proxy container IP or subnet>
LLM_ARK_ALLOWED_HOSTS=ark.example.lan,<unraid-ip>   # optional Host allow-list
```

Without `LLM_ARK_TRUSTED_PROXIES`, `X-Forwarded-*` headers are ignored, so rate limits
apply to the proxy's IP rather than a spoofable header.

## Local development

`scripts/dev-server.sh` binds `127.0.0.1` only and keeps data under `./dev-data/`.
