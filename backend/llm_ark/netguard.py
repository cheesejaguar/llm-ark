"""Outbound HTTP policy for huggingface_hub (API process and job runners).

All Hub traffic uses huggingface_hub's shared httpx client. We replace its factory with one
that keeps hub defaults (TLS verification, redirects, Authorization stripped by httpx on
cross-origin redirects) and adds a request hook enforcing:
  * https only (loopback http allowed only for the dev/test fake Hub),
  * host allow-list: huggingface.co, hf.co and their subdomains (CDN/LFS/Xet bridge),
  * no private, loopback, link-local or reserved destination addresses,
  * an Authorization header is only ever sent to the configured Hub host itself.
Xet chunk transfers run inside the Rust hf_xet library and do not pass through httpx; their
endpoints come from Hub-issued metadata. That is a documented residual risk.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

ALLOWED_SUFFIXES = ("huggingface.co", "hf.co")


class BlockedDestination(httpx.RequestError):
    pass


def _host_allowed(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == s or host.endswith("." + s) for s in ALLOWED_SUFFIXES)


def _addresses_public(host: str, port: int) -> bool:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise httpx.ConnectError("Could not resolve the Hugging Face host") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if (
            not address.is_global
            or address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            return False
    return bool(infos)


def make_guard(hub_endpoint: str):
    hub = urlparse(hub_endpoint)
    hub_host = (hub.hostname or "").lower()
    dev_loopback = hub.scheme == "http" and hub_host in {"127.0.0.1", "localhost", "::1"}

    def guard(request: httpx.Request) -> None:
        url = request.url
        host = (url.host or "").lower()
        if dev_loopback and url.scheme == hub.scheme and host == hub_host and url.port == hub.port:
            return
        if url.scheme != "https":
            raise BlockedDestination(f"blocked non-HTTPS request to {host}", request=request)
        if url.port not in (None, 443):
            raise BlockedDestination(f"blocked nonstandard HTTPS port for {host}", request=request)
        if not _host_allowed(host):
            raise BlockedDestination(f"blocked request to non-Hugging Face host {host}", request=request)
        if not _addresses_public(host, url.port or 443):
            raise BlockedDestination(f"blocked request to {host}: resolves to a private address", request=request)
        if host != hub_host and "authorization" in request.headers:
            del request.headers["authorization"]

    return guard


def install(hub_endpoint: str) -> None:
    from huggingface_hub import set_client_factory
    from huggingface_hub.utils._http import hf_request_event_hook

    guard = make_guard(hub_endpoint)

    def factory() -> httpx.Client:
        return httpx.Client(
            event_hooks={"request": [guard, hf_request_event_hook]},
            follow_redirects=True,
            max_redirects=5,
            timeout=httpx.Timeout(30.0, connect=15.0),
            verify=True,
            trust_env=False,
        )

    set_client_factory(factory)
