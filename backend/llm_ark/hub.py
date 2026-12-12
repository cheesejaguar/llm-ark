"""Hugging Face input parsing, read-only resolution, token handling and error classification.

Accepted inputs are reduced to a validated repo ID and revision; every request URL is then
built server-side from the fixed Hub endpoint. Arbitrary URLs are rejected.
"""

from __future__ import annotations

import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from .layout import LayoutError, validate_commit, validate_repo_id, validate_revision, write_atomic
from .redact import forget_secret, redact, register_secret

HUB_HOSTS = {"huggingface.co", "www.huggingface.co", "hf.co"}
NON_MODEL_PREFIXES = {"datasets", "spaces", "docs", "blog", "collections", "papers", "organizations", "settings", "api"}
TOKEN_RE = re.compile(r"^hf_[A-Za-z0-9]{20,200}$")


class HubError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, hint: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.hint = hint

    def to_json(self) -> dict:
        return {"code": self.code, "message": self.message, "hint": self.hint}


@dataclass
class ParsedInput:
    repo_id: str
    revision: str | None


def parse_model_input(text: str, revision: str | None = None) -> ParsedInput:
    raw = (text or "").strip()
    if not raw:
        raise HubError("empty_input", "Paste a model ID like owner/name or a Hugging Face model URL.")
    if len(raw) > 500:
        raise HubError("invalid_input", "That input is too long to be a model ID or URL.")
    url_revision = None
    if "://" in raw or raw.startswith(("huggingface.co/", "hf.co/", "www.huggingface.co/")):
        try:
            parsed = urlparse(raw if "://" in raw else "https://" + raw)
            port = parsed.port
        except ValueError as exc:
            raise HubError("unsupported_url", "That URL is not a valid Hugging Face model page.") from exc
        if parsed.scheme not in {"https", "http"} or (parsed.hostname or "").lower() not in HUB_HOSTS:
            raise HubError(
                "unsupported_url",
                "Only huggingface.co model pages are supported.",
                hint="Paste the model's page URL or its ID, like owner/name.",
            )
        if parsed.username is not None or parsed.password is not None or port is not None:
            raise HubError("unsupported_url", "That URL is not a plain Hugging Face model page.")
        parts = [unquote(p) for p in parsed.path.split("/") if p]
        if not parts:
            raise HubError("unsupported_url", "That URL does not name a model.")
        if parts[0] in NON_MODEL_PREFIXES:
            if parts[0] in {"datasets", "spaces"}:
                raise HubError("unsupported_repo_type", "LLM Ark archives model repositories only; that is a "
                               f"{parts[0][:-1]}.")
            raise HubError("unsupported_url", "That URL is not a model page.")
        if len(parts) < 2:
            raise HubError("unsupported_url", "That URL names a user or organization, not a model.")
        repo_id = f"{parts[0]}/{parts[1]}"
        if len(parts) >= 4 and parts[2] in {"tree", "blob", "resolve", "commit"}:
            url_revision = parts[3]
        elif len(parts) > 2 and parts[2] not in {"tree", "blob", "resolve", "commit", "discussions", "files"}:
            raise HubError("unsupported_url", "That URL is not a model page.")
    else:
        repo_id = raw
    try:
        validate_repo_id(repo_id)
    except LayoutError as exc:
        raise HubError("invalid_repo_id", str(exc)) from exc
    chosen = (revision or "").strip() or url_revision or None
    if chosen is not None:
        try:
            validate_revision(chosen)
        except LayoutError as exc:
            raise HubError("invalid_revision", str(exc)) from exc
    return ParsedInput(repo_id, chosen)


# Tokens -----------------------------------------------------------------------------------------


def token_source(settings) -> tuple[Path | None, str]:
    if settings.token_file_override is not None:
        return settings.token_file_override, "secret-file"
    if settings.saved_token_path.exists():
        return settings.saved_token_path, "saved"
    return None, "none"


def read_token(settings) -> str | None:
    path, _ = token_source(settings)
    if path is None:
        return None
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if value:
        register_secret(value)
    return value or None


def save_token(settings, token: str) -> None:
    settings.secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(settings.secrets_dir, 0o700)
    write_atomic(settings.saved_token_path, token.encode("utf-8"), mode=0o600)
    register_secret(token)


def delete_token(settings) -> None:
    try:
        old = settings.saved_token_path.read_text(encoding="utf-8").strip()
    except OSError:
        old = None
    settings.saved_token_path.unlink(missing_ok=True)
    forget_secret(old)


def check_token(token: str) -> dict:
    """Validate a candidate token with /api/whoami-v2. Never returns or logs the token."""
    if not TOKEN_RE.match(token or ""):
        raise HubError("bad_token_format", "That does not look like a Hugging Face access token (they start with hf_).")
    register_secret(token)
    from huggingface_hub import HfApi
    from huggingface_hub.errors import HfHubHTTPError

    try:
        info = HfApi(endpoint=_endpoint()).whoami(token=token)
    except HfHubHTTPError as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if code in (401, 403):
            raise HubError("bad_token", "Hugging Face rejected this token. Check that you copied all of it and that "
                           "it has not been revoked.", 400) from exc
        raise _classify(exc, None, bool(token)) from exc
    except Exception as exc:  # network
        raise _classify(exc, None, True) from exc
    auth = (info or {}).get("auth") or {}
    access = auth.get("accessToken") or {}
    role = access.get("role")
    warnings: list[str] = []
    if role == "write":
        raise HubError(
            "token_too_powerful",
            "This token can write to your Hugging Face account. LLM Ark only reads; create a read-only or "
            "fine-grained read token instead.",
        )
    if role not in ("read", "fineGrained"):
        raise HubError("unknown_token_role", "Could not confirm read-only access. Create a read-only token.")
    if role == "fineGrained":
        scoped = access.get("fineGrained")
        if not isinstance(scoped, dict) or not ("global" in scoped or "scoped" in scoped):
            raise HubError("unknown_token_role", "Could not confirm this token’s permissions.")
        perms = set()
        for entry in scoped.get("scoped") or []:
            perms.update(entry.get("permissions") or [])
        perms.update(scoped.get("global") or [])
        writes = sorted(p for p in perms if "write" in p or "manage" in p or p.endswith(".create"))
        if writes:
            raise HubError(
                "token_too_powerful",
                "This fine-grained token has write permissions (" + ", ".join(writes[:4]) + "). Create one with read "
                "access only.",
            )
        if not any("read" in p for p in perms):
            warnings.append("This fine-grained token has no read permissions for repos; gated models will fail.")
    return {"account": info.get("name"), "role": role, "warnings": warnings}


# Resolution ---------------------------------------------------------------------------------------

_ENDPOINT = "https://huggingface.co"


def set_endpoint(endpoint: str) -> None:
    global _ENDPOINT
    _ENDPOINT = endpoint


def _endpoint() -> str:
    return _ENDPOINT


def _classify(exc: Exception, revision: str | None, has_token: bool) -> HubError:
    from huggingface_hub.errors import (
        GatedRepoError,
        HfHubHTTPError,
        RepositoryNotFoundError,
        RevisionNotFoundError,
    )

    if isinstance(exc, GatedRepoError):
        if has_token:
            return HubError(
                "gated_no_access",
                "This model is gated and your token's account has not been granted access yet.",
                403,
                hint="Open the model page on Hugging Face while signed in to that account, accept the terms, and wait "
                "for approval. Then look it up again.",
            )
        return HubError(
            "gated",
            "This model is gated. Hugging Face requires you to request access first.",
            403,
            hint="Request access on the model's Hugging Face page, then save a read-only token from that account in "
            "Settings.",
        )
    if isinstance(exc, RevisionNotFoundError):
        return HubError("revision_not_found", f"No branch, tag or commit named “{revision}” in this repository.", 404)
    if isinstance(exc, RepositoryNotFoundError):
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if has_token and status == 401:
            return HubError(
                "bad_token",
                "Hugging Face rejected the saved token.",
                401,
                hint="Replace it in Settings with a valid read-only token, or remove it to use public access.",
            )
        return HubError(
            "repo_not_found",
            "Repository not found.",
            404,
            hint=(
                "Check the spelling. If it is private, the saved token's account cannot see it."
                if has_token
                else "Check the spelling. If it is private, save a read-only token that can see it."
            ),
        )
    if isinstance(exc, HfHubHTTPError):
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 401:
            return HubError("bad_token", "Hugging Face rejected the saved token.", 401,
                            hint="Replace or remove the token in Settings.")
        if status == 429:
            return HubError("rate_limited", "Hugging Face is rate-limiting requests. Try again in a few minutes.", 429)
        if status and status >= 500:
            return HubError("hub_error", f"Hugging Face returned an error ({status}). Nothing was queued.", 502)
        return HubError("hub_error", redact(f"Hugging Face request failed ({status})."), 502)
    name = exc.__class__.__name__
    from .netguard import BlockedDestination

    if isinstance(exc, BlockedDestination):
        return HubError("blocked_destination", redact(str(exc)), 502)
    import httpx

    if (
        isinstance(exc, (httpx.TransportError, OSError))
        or any(k in name for k in ("Connect", "Timeout", "Network", "Offline"))
    ):
        return HubError(
            "hub_unreachable",
            "Hugging Face unreachable. Nothing was queued.",
            503,
            hint="Check the server's internet connection or DNS; saved models are unaffected.",
        )
    return HubError("hub_error", redact(f"Unexpected error talking to Hugging Face: {name}"), 502)


def repo_info(repo_id: str, revision: str | None, token: str | None):
    from huggingface_hub import HfApi

    try:
        return HfApi(endpoint=_endpoint()).model_info(
            repo_id, revision=revision, files_metadata=True, token=token if token else False, timeout=30
        )
    except Exception as exc:
        raise _classify(exc, revision, bool(token)) from exc


def license_of(info) -> str | None:
    card = getattr(info, "card_data", None) or getattr(info, "cardData", None)
    value = None
    if card is not None:
        value = card.get("license") if hasattr(card, "get") else getattr(card, "license", None)
        if value == "other":
            name = card.get("license_name") if hasattr(card, "get") else getattr(card, "license_name", None)
            value = f"other ({name})" if name else "other"
    if not value:
        for tag in getattr(info, "tags", None) or []:
            if isinstance(tag, str) and tag.startswith("license:"):
                value = tag.split(":", 1)[1]
                break
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    return str(value)[:120] if value else None


_QUANT_RE = re.compile(
    r"(?i)(?:^|[-_.])((?:IQ|Q)\d(?:_[A-Z0-9]+)*|F16|FP16|BF16|F32|FP32|FP8|INT8|INT4|MXFP4|AWQ|GPTQ|EXL2|\d+\.\d+bpw)"
    r"(?=[-_.]|$)"
)
WEIGHT_EXTS = (".safetensors", ".bin", ".gguf", ".pt", ".pth", ".onnx", ".ckpt", ".h5", ".msgpack", ".tflite", ".mlmodel")


def weight_groups(files: list[dict]) -> dict:
    """Explain why a repo may be larger than one copy of the model: formats and quantizations."""
    formats: dict[str, int] = defaultdict(int)
    quants: dict[str, dict] = {}
    for f in files:
        path = f["path"]
        lower = path.lower()
        ext = next((e for e in WEIGHT_EXTS if lower.endswith(e)), None)
        if ext is None:
            continue
        formats[ext.lstrip(".")] += int(f.get("size") or 0)
        name = path.rsplit("/", 1)[-1][: -len(ext)]
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        match = None
        for candidate in _QUANT_RE.finditer(name):
            match = candidate.group(1).upper()
        if match is None and folder:
            for candidate in _QUANT_RE.finditer(folder.replace("/", "-")):
                match = candidate.group(1).upper()
        key = match or ext.lstrip(".")
        group = quants.setdefault(key, {"name": key, "files": 0, "bytes": 0})
        group["files"] += 1
        group["bytes"] += int(f.get("size") or 0)
    ordered = sorted(quants.values(), key=lambda g: g["bytes"], reverse=True)
    weight_bytes = sum(formats.values())
    smallest = min((g["bytes"] for g in ordered), default=0)
    variants = len(ordered)
    note = None
    if len(formats) > 1:
        note = (
            f"This repo stores the weights in {len(formats)} formats ({', '.join(sorted(formats))}). "
            "A complete archive keeps all of them."
        )
    if variants > 2 and smallest > 0:
        note = (
            f"This repo holds {variants} variants of the weights (quantizations or formats). A complete archive keeps "
            f"all of them, about {max(1, round(weight_bytes / smallest))}× the size of the smallest one."
        )
    return {
        "formats": [{"format": k, "bytes": v} for k, v in sorted(formats.items(), key=lambda kv: -kv[1])],
        "variants": ordered,
        "weight_bytes": weight_bytes,
        "note": note,
    }


def build_plan(info, repo_id: str, requested: str) -> dict:
    commit = validate_commit(str(getattr(info, "sha", "") or ""))
    files = []
    for sibling in getattr(info, "siblings", None) or []:
        lfs = getattr(sibling, "lfs", None)
        size = getattr(sibling, "size", None)
        if size is None:
            raise HubError("incomplete_metadata", f"Hugging Face did not report a size for {sibling.rfilename}.", 502)
        files.append(
            {
                "path": sibling.rfilename,
                "size": int(size),
                "hub_lfs_sha256": getattr(lfs, "sha256", None) if lfs is not None else None,
                "hub_blob_id": getattr(sibling, "blob_id", None),
            }
        )
    if not files:
        raise HubError("empty_repo", "This repository has no files at that revision.", 422)
    from model_mirror.payload import UnsafePayloadError, validate_payload_path

    seen = set()
    for f in files:
        try:
            if not isinstance(f["path"], str) or f["path"] == "." or f["path"] in seen:
                raise UnsafePayloadError("Invalid or duplicate path")
            validate_payload_path(f["path"])
            seen.add(f["path"])
        except UnsafePayloadError as exc:
            raise HubError("unsafe_repo", f"The repository contains a file path LLM Ark will not write: {f['path']!r}", 422) from exc
    if any(f["size"] < 0 for f in files) or sum(f["size"] for f in files) >= 2**63:
        raise HubError("incomplete_metadata", "Hugging Face returned invalid file sizes.", 502)
    last_modified = getattr(info, "last_modified", None) or getattr(info, "lastModified", None)
    gated = getattr(info, "gated", False)
    return {
        "repo_id": repo_id,
        "requested_ref": requested,
        "resolved_commit": commit,
        "resolved_at": time.time(),
        "last_modified": last_modified.isoformat() if hasattr(last_modified, "isoformat") else last_modified,
        "license": license_of(info),
        "gated": bool(gated) and gated is not False,
        "gated_mode": gated if isinstance(gated, str) else None,
        "private": bool(getattr(info, "private", False)),
        "files": files,
        "total_bytes": sum(f["size"] for f in files),
        "file_count": len(files),
        "largest_file": max(files, key=lambda f: f["size"]),
        "weights": weight_groups(files),
        "tags": [t for t in (getattr(info, "tags", None) or []) if isinstance(t, str)][:80],
        "card_base_model": _card_base(info),
    }


def _card_base(info) -> str | list | None:
    card = getattr(info, "card_data", None) or getattr(info, "cardData", None)
    if card is None:
        return None
    value = card.get("base_model") if hasattr(card, "get") else getattr(card, "base_model", None)
    if isinstance(value, str):
        return value[:200]
    if isinstance(value, list):
        return [str(v)[:200] for v in value[:4]]
    return None


def plan_digest(files: list[dict]) -> str:
    import hashlib
    import json

    canonical = json.dumps(
        sorted(
            [[f["path"], int(f["size"]), f.get("hub_lfs_sha256"), f.get("hub_blob_id")] for f in files],
        ),
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
