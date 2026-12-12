"""FastAPI application: same-origin JSON API, SSE, and the built SPA."""


import asyncio
import ipaddress
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, catalog, collections_local, hub, maintenance, reuse
from . import auth as authmod
from .db import Database, DatabaseError, backup_catalog
from .events import Broker, sse_format
from .layout import (
    LayoutError,
    open_regular,
    quarantine_root,
    read_manifest,
    safe_child,
    validate_commit,
    validate_repo_id,
)
from .redact import RedactingFilter, redact
from .settings import Settings, load_settings
from .storage import ArchiveStatus, StorageError, enroll, preflight_space, read_identity, remove_tree_inside, valid_export_dir
from .supervisor import JobError, Supervisor

log = logging.getLogger("llm_ark")
SESSION_COOKIE = "ark_session"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
UPSTREAM_PIN = {"name": "model-mirror", "repo": "https://github.com/xlr8harder/model-mirror",
                "commit": "3b97778627abfb01e4542ecfe01b79d59ea3159e", "version": "0.3.2"}


class BodyLimit:
    """Bound buffered JSON before validation, including requests without Content-Length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in UNSAFE_METHODS:
            return await self.app(scope, receive, send)
        # Bulk verification accepts up to 5,000 model IDs. All other writes are small forms.
        remaining = 2 * 1024 * 1024 if scope["path"] == "/api/verify-many" else 16 * 1024

        async def limited_receive():
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(status_code=413, detail="Request body too large.")
            return message

        return await self.app(scope, limited_receive, send)


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, hint: str | None = None, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.hint, self.extra = code, message, status, hint, extra


def setup_logging(settings: Settings) -> None:
    root = logging.getLogger()
    if any(isinstance(f, RedactingFilter) for h in root.handlers for f in h.filters):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        from logging.handlers import RotatingFileHandler

        settings.logs_dir.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(settings.logs_dir / "llm-ark.log", maxBytes=5_000_000, backupCount=3)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        fh.addFilter(RedactingFilter())
        root.addHandler(fh)
    except OSError:
        pass


class State:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.db_path if not settings.demo else settings.config_dir / "demo.sqlite3")
        self.broker = Broker()
        self.supervisor = Supervisor(settings, self.db, self.broker)
        from .discover import Discover

        self.discover = Discover(self.db, self.broker, settings.hf_endpoint, demo=settings.demo)
        self.setup_file_code: str | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    setup_logging(settings)
    for sub in ("home", "tmp", "hf-home"):
        (settings.runtime_dir / sub).mkdir(parents=True, exist_ok=True)
    # The API process also talks to the Hub (resolution); keep its caches off the container root.
    os.environ["HF_HOME"] = str(settings.runtime_dir / "hf-home")
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"  # noqa: S105 - a flag, not a secret
    os.environ.pop("HF_TOKEN", None)
    from . import netguard

    netguard.install(settings.hf_endpoint)
    hub.set_endpoint(settings.hf_endpoint)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state = State(settings)
        app.state.ark = state
        if settings.setup_code_file:
            try:
                state.setup_file_code = settings.setup_code_file.read_text(encoding="utf-8").strip()
            except OSError:
                log.warning("LLM_ARK_SETUP_CODE_FILE is set but unreadable")
        if settings.demo:
            from .demo import seed_demo

            seed_demo(state.db)
        else:
            state.supervisor.start()
        hub.read_token(settings)  # registers the secret for redaction
        try:
            yield
        finally:
            if not settings.demo:
                state.supervisor.stop()
            state.db.close()

    app = FastAPI(title="LLM Ark", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)

    app.add_middleware(BodyLimit)

    # ---------------------------------------------------------------- middleware
    @app.middleware("http")
    async def security(request: Request, call_next):
        host = (request.headers.get("host") or "").lower()
        if settings.allowed_hosts and host.split(":")[0] not in settings.allowed_hosts and host not in settings.allowed_hosts:
            return JSONResponse({"error": {"code": "bad_host", "message": "Unknown host."}}, status_code=421)
        if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
            problem = origin_problem(request, settings)
            if problem:
                return JSONResponse({"error": {"code": "bad_origin", "message": problem}}, status_code=403)
        response = await call_next(request)
        apply_security_headers(response, settings, request.url.path)
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # FastAPI's default errors can echo passwords, setup codes and Hub tokens.
        return error_response(422, "invalid_input", "Check the submitted fields and try again.")

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return error_response(exc.status, exc.code, exc.message, exc.hint, **exc.extra)

    @app.exception_handler(authmod.AuthError)
    async def auth_error(request: Request, exc: authmod.AuthError):
        resp = error_response(exc.status, exc.code, exc.message)
        if exc.retry_after:
            resp.headers["Retry-After"] = str(exc.retry_after)
        return resp

    @app.exception_handler(hub.HubError)
    async def hub_error(request: Request, exc: hub.HubError):
        return error_response(exc.status, exc.code, exc.message, exc.hint)

    @app.exception_handler(StorageError)
    async def storage_error(request: Request, exc: StorageError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(JobError)
    async def job_error(request: Request, exc: JobError):
        return error_response(exc.status, exc.code, exc.message, job_id=exc.job_id)

    @app.exception_handler(LayoutError)
    async def layout_error(request: Request, exc: LayoutError):
        return error_response(400, "invalid_input", redact(str(exc)))

    # ---------------------------------------------------------------- dependencies
    def st(request: Request) -> State:
        return request.app.state.ark

    def current_session(request: Request) -> authmod.Session:
        state = st(request)
        session = authmod.load_session(state.db, request.cookies.get(SESSION_COOKIE),
                                       idle=settings.session_idle_seconds)
        if session is None:
            raise ApiError("auth_required", "Sign in to continue.", 401)
        if request.method in UNSAFE_METHODS:
            sent = request.headers.get("x-csrf-token", "")
            if not sent.isascii() or not secrets.compare_digest(sent, session.csrf_token):
                raise ApiError("bad_csrf", "Your session token is stale. Reload the page and try again.", 403)
        return session

    def require_not_demo():
        if settings.demo:
            raise ApiError("demo_mode", "Demo mode shows sample data only; this action is disabled.", 409)

    def require_write(request: Request) -> ArchiveStatus:
        status = st(request).supervisor.storage(refresh=True)
        if not status.can_write:
            raise ApiError("storage_unavailable", status.headline, 409, status.detail)
        return status

    # ---------------------------------------------------------------- health
    @app.get("/api/health")
    def health(request: Request):
        return {"app": "ok", "version": __version__}

    @app.get("/api/health/storage")
    def health_storage(request: Request, response: Response):
        status = storage_status(st(request))
        if status.state not in {"ready", "read_only"}:
            response.status_code = 503
        return {"storage": status.state}

    # ---------------------------------------------------------------- bootstrap and auth
    @app.get("/api/bootstrap")
    def bootstrap(request: Request):
        state = st(request)
        session = authmod.load_session(state.db, request.cookies.get(SESSION_COOKIE), idle=settings.session_idle_seconds)
        return {
            "version": __version__,
            "demo": settings.demo,
            "admin_exists": authmod.admin_exists(state.db),
            "authenticated": session is not None,
            "user": session.username if session else None,
            "csrf_token": session.csrf_token if session else None,
            "setup_code_file": bool(state.setup_file_code),
        }

    class SetupBody(BaseModel):
        setup_code: str = Field(max_length=200)
        username: str = Field(max_length=64)
        password: str = Field(max_length=300)

    @app.post("/api/setup/admin")
    def setup_admin(body: SetupBody, request: Request, response: Response):
        state = st(request)
        if authmod.admin_exists(state.db):
            raise ApiError("already_set_up", "An admin account already exists. Sign in instead.", 409)
        ip = client_ip(request, settings)
        authmod.rate_limit(state.db, f"setup:{ip}", limit=5, window=900, lockout=900)
        authmod.validate_new_credentials(body.username, body.password)  # before the one-time code is spent
        authmod.consume_setup_code(state.db, body.setup_code, state.setup_file_code)
        user_id = authmod.create_admin(state.db, body.username, body.password)
        token, session = authmod.start_session(state.db, user_id, body.username, ip=ip,
                                               user_agent=request.headers.get("user-agent", ""),
                                               idle=settings.session_idle_seconds,
                                               absolute=settings.session_absolute_seconds)
        set_session_cookie(response, token, settings)
        return {"user": session.username, "csrf_token": session.csrf_token}

    class LoginBody(BaseModel):
        username: str = Field(max_length=64)
        password: str = Field(max_length=300)

    @app.post("/api/auth/login")
    def login(body: LoginBody, request: Request, response: Response):
        state = st(request)
        token, session = authmod.login(
            state.db, body.username, body.password, ip=client_ip(request, settings),
            user_agent=request.headers.get("user-agent", ""), idle=settings.session_idle_seconds,
            absolute=settings.session_absolute_seconds, previous_token=request.cookies.get(SESSION_COOKIE),
        )
        set_session_cookie(response, token, settings)
        return {"user": session.username, "csrf_token": session.csrf_token}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response, session: authmod.Session = Depends(current_session)):
        authmod.end_session(st(request).db, request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/auth/logout-others")
    def logout_others(request: Request, session: authmod.Session = Depends(current_session)):
        return {"ended": authmod.end_other_sessions(st(request).db, session.user_id, session.token_hash)}

    class PasswordBody(BaseModel):
        current: str = Field(max_length=300)
        new: str = Field(max_length=300)

    @app.post("/api/auth/password")
    def change_password(body: PasswordBody, request: Request, response: Response,
                        session: authmod.Session = Depends(current_session)):
        require_not_demo()
        state = st(request)
        authmod.rate_limit(state.db, f"pw:{session.user_id}", limit=5, window=900, lockout=900)
        authmod.change_password(state.db, session.user_id, body.current, body.new)
        token, new_session = authmod.start_session(state.db, session.user_id, session.username,
                                                   ip=client_ip(request, settings),
                                                   user_agent=request.headers.get("user-agent", ""),
                                                   idle=settings.session_idle_seconds,
                                                   absolute=settings.session_absolute_seconds)
        set_session_cookie(response, token, settings)
        return {"csrf_token": new_session.csrf_token}

    @app.get("/api/session")
    def session_info(session: authmod.Session = Depends(current_session)):
        return {"user": session.username, "csrf_token": session.csrf_token, "expires_at": session.expires_at}

    # ---------------------------------------------------------------- storage
    def storage_status(state: State) -> ArchiveStatus:
        if settings.demo:
            from .demo import demo_storage

            return demo_storage()
        return state.supervisor.storage()

    @app.get("/api/storage")
    def get_storage(request: Request, session=Depends(current_session)):
        state = st(request)
        status = storage_status(state) if settings.demo else state.supervisor.storage(refresh=True)
        backups = []
        folder = settings.archive_dir / ".llm-ark" / "catalog-backups"
        if not settings.demo and status.can_read and folder.is_dir():
            for p in sorted(folder.glob("catalog-*.sqlite3"))[-settings.catalog_backups_kept:]:
                try:
                    info = p.lstat()
                    if not p.is_symlink() and p.is_file():
                        backups.append({"name": p.name, "bytes": info.st_size, "at": info.st_mtime})
                except OSError:
                    continue
        export = None
        if settings.export_dir is not None:
            from .storage import is_distinct_mount

            ed = settings.export_dir
            export = {"path": str(ed), "available": valid_export_dir(settings),
                      "mounted": ed.is_dir() and (is_distinct_mount(ed) or settings.allow_non_mount_archive)}
        reconcile = state.supervisor.last_reconcile or {}
        return {
            **status.to_json(),
            "catalog_backups": backups,
            "config_fs": state.db.config_fstype,
            "config_fs_warning": (
                "Appdata is on an Unraid user share (FUSE). Prefer /mnt/cache/appdata or an exclusive share for the "
                "catalog database." if state.db.config_fstype == "fuse.shfs" else None
            ),
            "export": export,
            "imports": collections_local.available(settings) and not settings.demo,
            "uid": os.getuid(), "gid": os.getgid(),
            "appdata_writable": os.access(settings.config_dir, os.W_OK | os.X_OK),
            "mapping_ok": status.mounted or settings.allow_non_mount_archive,
            "orphan_staging": reconcile.get("orphan_staging", []),
            "demo": settings.demo,
        }

    @app.post("/api/storage/recheck")
    def recheck(request: Request, session=Depends(current_session)):
        state = st(request)
        status = storage_status(state) if settings.demo else state.supervisor.storage(refresh=True)
        return status.to_json()

    class EnrollBody(BaseModel):
        label: str | None = Field(default=None, max_length=80)

    @app.post("/api/storage/enroll")
    def enroll_archive(body: EnrollBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        if state.db.get_setting("archive_id"):
            raise ApiError("already_enrolled", "This app already has an archive. Fix the mapping instead.", 409)
        identity = enroll(settings.archive_dir, label=body.label, allow_non_mount=settings.allow_non_mount_archive)
        state.db.set_setting("archive_id", identity["archive_id"])
        state.db.set_setting("archive_enrolled_at", time.time())
        status = state.supervisor.storage(refresh=True)
        return status.to_json()

    @app.get("/api/storage/inspect")
    def inspect_existing(request: Request, session=Depends(current_session)):
        """Read-only look at an existing archive before adopting it. Writes nothing."""
        identity = read_identity(settings.archive_dir)
        if identity is None:
            raise ApiError("no_archive", "No LLM Ark archive marker in the archive folder.", 404)
        items, errors, total = [], [], 0
        for rel, manifest, error in catalog.iter_manifests(settings.archive_dir, identity["archive_id"]):
            if manifest is None:
                errors.append({"path": rel, "error": error})
                continue
            recorded = catalog.last_recorded_verification(settings.archive_dir, manifest.repo_id,
                                                          manifest.resolved_commit)
            total += manifest.total_bytes
            items.append({"repo_id": manifest.repo_id, "commit": manifest.resolved_commit,
                          "bytes": manifest.total_bytes, "files": len(manifest.files),
                          "published_at": manifest.published_at,
                          "last_recorded_verification": recorded.get("at") if recorded else manifest.verified_at})
        return {"archive_id": identity["archive_id"], "label": identity.get("label"),
                "created_at": identity.get("created_at"), "snapshots": items, "errors": errors, "total_bytes": total}

    class AdoptBody(BaseModel):
        archive_id: str = Field(max_length=64)

    @app.post("/api/storage/adopt")
    def adopt(body: AdoptBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        identity = read_identity(settings.archive_dir)
        if identity is None:
            raise ApiError("no_archive", "No LLM Ark archive marker in the archive folder.", 404)
        if body.archive_id != identity["archive_id"]:
            raise ApiError("confirm_mismatch", "The archive changed since you inspected it. Inspect it again.", 409)
        status = state.supervisor.storage(refresh=True)
        if status.state not in {"not_enrolled", "ready", "busy", "read_only"}:
            raise ApiError("storage_unavailable", status.headline, 409, status.detail)
        expected = state.db.get_setting("archive_id")
        if expected and expected != identity["archive_id"]:
            raise ApiError("already_enrolled", "This app is set up with a different archive.", 409)
        state.db.set_setting("archive_id", identity["archive_id"])
        state.db.set_setting("archive_adopted_at", time.time())
        result = catalog.rebuild_from_disk(state.db, settings.archive_dir, local_archive_id=identity["archive_id"])
        catalog.restore_overrides(state.db, settings.archive_dir)
        catalog.backfill_taxonomy(state.db, settings.archive_dir, force=True)
        state.supervisor.storage(refresh=True)
        state.broker.publish("library")
        return {"adopted": identity["archive_id"], **result,
                "next": "Run Verify offline on each model to confirm the files on this host."}

    class ForgetBody(BaseModel):
        confirm: str = Field(max_length=80)

    @app.post("/api/storage/forget")
    def forget_archive(body: ForgetBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        expected = state.db.get_setting("archive_id")
        if not expected:
            raise ApiError("not_enrolled", "No archive is set up.", 409)
        status = state.supervisor.storage(refresh=True)
        if status.state == "ready":
            raise ApiError("archive_present", "The expected archive is mounted and healthy; nothing to forget.", 409)
        if body.confirm.strip() != f"forget {expected[:8]}":
            raise ApiError("confirm_mismatch", f"Type “forget {expected[:8]}” to confirm.", 400)
        if state.db.one("SELECT 1 FROM jobs WHERE state IN ('queued','running')"):
            raise ApiError("busy", "Stop queued and running jobs before forgetting this archive.", 409)
        if state.db.one("SELECT 1 FROM snapshots LIMIT 1") or state.db.one("SELECT 1 FROM jobs LIMIT 1"):
            raise ApiError("catalog_in_use", "This catalog belongs to the original archive. Use fresh appdata "
                           "for a different archive, or reconnect the original share.", 409)
        state.db.delete_setting("archive_id")
        state.supervisor.writer_lock.release()
        return state.supervisor.storage(refresh=True).to_json()

    @app.post("/api/storage/backup")
    def backup_now(request: Request, session=Depends(current_session)):
        require_not_demo()
        require_write(request)
        try:
            path = backup_catalog(st(request).db, settings.archive_dir, settings.catalog_backups_kept)
            return {"path": str(path), "bytes": path.stat().st_size}
        except (OSError, DatabaseError) as exc:
            raise ApiError("backup_failed", "Catalog backup failed. Check both mounts and their free space.", 409) from exc

    # ---------------------------------------------------------------- token
    @app.get("/api/token")
    def get_token(request: Request, session=Depends(current_session)):
        path, source = hub.token_source(settings)
        info = st(request).db.get_setting("token_info", {}) if path else {}
        return {"configured": path is not None, "source": source, "account": info.get("account"),
                "role": info.get("role"), "saved_at": info.get("saved_at"), "warnings": info.get("warnings", [])}

    class TokenBody(BaseModel):
        token: str = Field(max_length=400)

    @app.put("/api/token")
    def put_token(body: TokenBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        if settings.token_file_override is not None:
            raise ApiError("token_from_file", "The token comes from a read-only secret file; change it there.", 409)
        token = body.token.strip()
        info = hub.check_token(token)
        hub.save_token(settings, token)
        st(request).db.set_setting("token_info", {**info, "saved_at": time.time()})
        return {"configured": True, "source": "saved", **info, "saved_at": time.time()}

    @app.delete("/api/token")
    def remove_token(request: Request, session=Depends(current_session)):
        require_not_demo()
        if settings.token_file_override is not None:
            raise ApiError("token_from_file", "The token comes from a read-only secret file; remove it there.", 409)
        hub.delete_token(settings)
        st(request).db.delete_setting("token_info")
        return {"configured": False}

    # ---------------------------------------------------------------- resolve and enqueue
    @app.post("/api/imports/scan")
    def scan_imports(request: Request, session=Depends(current_session)):
        require_not_demo()
        authmod.rate_limit(st(request).db, f"scan:{session.user_id}", limit=30, window=300, lockout=30)
        items, limited = collections_local.select(settings)
        return {"items": items, "limited": limited}

    class ImportBody(BaseModel):
        id: str = Field(pattern=r"^[0-9a-f]{40}$")

    @app.post("/api/imports")
    def import_files(body: ImportBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        status = require_write(request)
        state = st(request)
        item = collections_local.select(settings, body.id)
        repo_id = item["local_repo"]
        files = [{"path": f["path"], "size": f["size"]} for f in item["files"]]
        space = preflight_space(status.free_bytes, item["total_bytes"], max(f["size"] for f in files), 0, False)
        if not space.ok:
            raise ApiError("insufficient_space", space.warnings[0], 409)
        snap = catalog.snapshot_by_commit(state.db, repo_id, body.id)
        if snap and snap["state"] == "complete":
            raise ApiError("already_saved", "This file set is already in your library.", 409)
        plan = {"local": True, "private": True, "files": files, "file_count": len(files),
                "total_bytes": item["total_bytes"], "import_sources": {f["path"]: f for f in item["files"]}}
        catalog.upsert_model(state.db, repo_id, private=True)
        result = state.supervisor.enqueue("archive", repo_id, commit=body.id, requested_ref=collections_local.LOCAL_REF,
                                          plan=plan)
        state.broker.publish("library", repo_id=repo_id)
        return result

    class ResolveBody(BaseModel):
        import_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
        input: str = Field(max_length=500)
        revision: str | None = Field(default=None, max_length=200)

    @app.post("/api/resolve")
    def resolve(body: ResolveBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        authmod.rate_limit(state.db, f"resolve:{session.user_id}", limit=60, window=300, lockout=60)
        parsed = hub.parse_model_input(body.input, body.revision)
        requested = parsed.revision or "main"
        token = hub.read_token(settings)
        info = hub.repo_info(parsed.repo_id, requested, token)
        plan = hub.build_plan(info, parsed.repo_id, requested)
        repo_id = plan["repo_id"] = getattr(info, "id", None) or parsed.repo_id
        validate_repo_id(repo_id)
        saved = state.db.query(
            "SELECT s.commit_sha, s.published_at, s.bytes, s.verify_result, s.verify_origin "
            "FROM snapshots s JOIN models m ON m.id = s.model_id "
            "WHERE m.repo_id = ? AND s.state = 'complete' ORDER BY s.published_at DESC",
            (repo_id,),
        )
        active = state.db.one(
            "SELECT id, commit_sha, state FROM jobs WHERE kind='archive' AND repo_id=? AND commit_sha=? "
            "AND state IN ('queued','running')", (repo_id, plan["resolved_commit"]),
        )
        duplicate = "new"
        if any(r["commit_sha"] == plan["resolved_commit"] for r in saved):
            duplicate = "saved"
        elif active and active["commit_sha"] == plan["resolved_commit"]:
            duplicate = "queued"
        elif saved:
            duplicate = "other_revisions"
        status = state.supervisor.storage(refresh=True)
        reserved = sum(
            max(0, (r["bytes_total"] or 0) - (r["bytes_done"] or 0))
            for r in state.db.query("SELECT bytes_total, bytes_done FROM jobs WHERE kind='archive' AND state IN "
                                    "('queued','running')")
        )
        if body.import_id:
            item = collections_local.select(settings, body.import_id)
            plan["import_sources"] = collections_local.match_files(plan, item)
            if not plan["import_sources"]:
                raise ApiError("no_match", "No matching files. Check the model ID and revision or import offline.", 409)
        reuse_info = {"sources": {}, "reusable": 0, "clone": False}
        if saved and status.can_write and duplicate == "other_revisions":
            reuse_info = reuse.plan_reuse(settings.archive_dir, status.archive_id, repo_id, plan["files"], saved)
        plan["reuse"] = reuse_info
        additional = plan["total_bytes"] - (reuse_info["reusable"] if reuse_info["clone"] else 0)
        space = preflight_space(status.free_bytes, additional, plan["largest_file"]["size"], reserved,
                                status.unraid_user_share)
        preview_id = secrets.token_urlsafe(16)
        now = time.time()
        state.db.execute("DELETE FROM previews WHERE expires_at < ?", (now,))
        state.db.execute(
            "INSERT INTO previews(id, repo_id, commit_sha, requested_ref, plan, created_at, expires_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (preview_id, repo_id, plan["resolved_commit"], requested, json.dumps(plan), now, now + 1800),
        )
        owner, name = validate_repo_id(repo_id)
        access = "private" if plan["private"] else ("gated" if plan["gated"] else "public")
        return {
            "preview_id": preview_id,
            "repo_id": repo_id,
            "requested_ref": requested,
            "resolved_commit": plan["resolved_commit"],
            "last_modified": plan["last_modified"],
            "license": plan["license"],
            "access": access,
            "token_used": bool(token),
            "files": [{"path": f["path"], "size": f["size"], "lfs": bool(f["hub_lfs_sha256"])} for f in plan["files"]],
            "file_count": plan["file_count"],
            "total_bytes": plan["total_bytes"],
            "largest_file": plan["largest_file"],
            "weights": plan["weights"],
            "duplicate": duplicate,
            "saved_revisions": [{"commit": r["commit_sha"], "published_at": r["published_at"], "bytes": r["bytes"]}
                                for r in saved],
            "active_job_id": active["id"] if active else None,
            "space": space.to_json(),
            "reuse": {"bytes": reuse_info["reusable"], "clone": reuse_info["clone"], "additional_bytes": additional,
                      "import_bytes": sum(f["size"] for path, f in plan.get("import_sources", {}).items()
                                          if path not in reuse_info["sources"])},
            "storage": {"state": status.state, "headline": status.headline, "can_write": status.can_write},
            "target_path": f"{settings.archive_dir}/snapshots/{owner}/{name}/{plan['resolved_commit']}",
            "payload_path": f"{settings.archive_dir}/snapshots/{owner}/{name}/{plan['resolved_commit']}/models/{owner}/{name}",
            "complete_repo": True,
        }

    class JobBody(BaseModel):
        kind: str = Field(pattern=r"^(archive|verify|repair|export)$")
        preview_id: str | None = Field(default=None, max_length=64)
        repo_id: str | None = Field(default=None, max_length=200)
        commit: str | None = Field(default=None, max_length=64)

    @app.post("/api/jobs")
    def create_job(body: JobBody, request: Request, response: Response, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        if body.kind == "archive":
            if not body.preview_id:
                raise ApiError("preview_required", "Look the model up and confirm it first.", 400)
            row = state.db.one("SELECT * FROM previews WHERE id = ?", (body.preview_id,))
            if row is None or row["expires_at"] < time.time():
                raise ApiError("preview_expired", "This preview expired. Look the model up again to confirm the "
                               "current revision.", 409)
            snap = catalog.snapshot_by_commit(state.db, row["repo_id"], row["commit_sha"])
            if snap and snap["state"] == "complete":
                raise ApiError("already_saved", "This exact revision is already in your archive.", 409)
            plan = json.loads(row["plan"])
            status = state.supervisor.storage(refresh=True)
            if status.state in {"not_mounted", "marker_missing", "wrong_archive", "unreadable", "not_enrolled"}:
                raise ApiError("storage_unavailable", status.headline, 409, status.detail)
            remaining = plan["total_bytes"]
            if plan.get("reuse", {}).get("clone") and status.can_write:
                # Sources can be removed between lookup and confirmation.
                for f in plan["files"]:
                    rel = plan["reuse"]["sources"].get(f["path"])
                    if rel and safe_child(settings.archive_dir, rel).is_file():
                        remaining -= f["size"]
            space = preflight_space(status.free_bytes, remaining, plan["largest_file"]["size"], 0, False)
            if not space.ok and not state.db.one(
                "SELECT 1 FROM jobs WHERE kind='archive' AND repo_id=? AND commit_sha=? AND state IN ('queued','running')",
                (row["repo_id"], row["commit_sha"]),
            ):
                raise ApiError("insufficient_space", space.warnings[0], 409)
            result = state.supervisor.enqueue("archive", row["repo_id"], commit=row["commit_sha"],
                                              requested_ref=row["requested_ref"], plan=plan)
            catalog.upsert_model(state.db, row["repo_id"], license=plan.get("license"), gated=plan.get("gated", False),
                                 private=plan.get("private", False))
            catalog.taxonomy_from_plan(state.db, row["repo_id"], plan)
            state.db.execute("DELETE FROM previews WHERE id = ?", (body.preview_id,))
            response.status_code = 201 if result["created"] else 200
            state.broker.publish("library", repo_id=row["repo_id"])
            return result
        if not body.repo_id or not body.commit:
            raise ApiError("invalid_input", "Name the model and revision.", 400)
        validate_repo_id(body.repo_id)
        validate_commit(body.commit)
        snap = catalog.snapshot_by_commit(state.db, body.repo_id, body.commit)
        if snap is None or snap["state"] != "complete":
            raise ApiError("not_found", "That revision is not in the archive.", 404)
        if body.kind == "repair":
            if snap["requested_ref"] == collections_local.LOCAL_REF:
                raise ApiError("local_only", "Restore a local import from the original files or a backup.", 409)
            if snap["verify_origin"] != "local" or snap["verify_result"] not in ("missing", "damaged"):
                raise ApiError("nothing_to_repair", "The last verification found nothing to repair. Verify offline "
                               "first.", 409)
            require_write(request)
        if body.kind == "export":
            if not valid_export_dir(settings):
                raise ApiError("export_disabled", "No export folder is mounted. Map one to the export path in the "
                               "container settings.", 409)
        if body.kind == "verify":
            status = state.supervisor.storage(refresh=True)
            if not status.can_read:
                raise ApiError("storage_unavailable", status.headline, 409, status.detail)
        result = state.supervisor.enqueue(body.kind, body.repo_id, commit=body.commit, snapshot_id=snap["id"],
                                          plan={"total_bytes": snap["bytes"], "file_count": snap["file_count"]})
        response.status_code = 201 if result["created"] else 200
        return result

    class VerifyManyBody(BaseModel):
        repo_ids: list[str] = Field(max_length=5000)

    @app.post("/api/verify-many")
    def verify_many(body: VerifyManyBody, request: Request, session=Depends(current_session)):
        """Queue a full offline verification for every saved revision of the given models."""
        require_not_demo()
        state = st(request)
        status = state.supervisor.storage(refresh=True)
        if not status.can_read:
            raise ApiError("storage_unavailable", status.headline, 409, status.detail)
        queued, already, total_bytes = 0, 0, 0
        repos = dict.fromkeys(body.repo_ids)
        for repo_id in repos:
            validate_repo_id(repo_id)
        for repo_id in repos:
            rows = state.db.query(
                "SELECT s.id, s.commit_sha, s.bytes, s.file_count FROM snapshots s JOIN models m ON m.id = s.model_id "
                "WHERE m.repo_id = ? AND s.state = 'complete' ORDER BY COALESCE(s.verified_at, 0)",
                (repo_id,),
            )
            for row in rows:
                result = state.supervisor.enqueue("verify", repo_id, commit=row["commit_sha"], snapshot_id=row["id"],
                                                  plan={"total_bytes": row["bytes"], "file_count": row["file_count"]})
                if result["created"]:
                    queued += 1
                    total_bytes += row["bytes"]
                else:
                    already += 1
        return {"queued": queued, "already_queued": already, "bytes": total_bytes}

    @app.get("/api/jobs")
    def jobs(request: Request, session=Depends(current_session)):
        state = st(request)
        status = storage_status(state)
        items = catalog.list_jobs(state.db)
        for j in items:
            if j["state"] == "queued":
                if j["kind"] in {"archive", "repair", "export"} and not status.can_write or j["kind"] == "verify" and not status.can_read:
                    j["waiting_for"] = status.headline
        return {"jobs": items, "storage": {"state": status.state, "headline": status.headline}}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: int, request: Request, session=Depends(current_session)):
        data = catalog.job_dict(st(request).db, job_id)
        if data is None:
            raise ApiError("not_found", "No such job.", 404)
        return data

    @app.get("/api/jobs/{job_id}/log")
    def job_log(job_id: int, request: Request, after: int = 0, session=Depends(current_session)):
        rows = st(request).db.query(
            "SELECT id, ts, level, message FROM job_log WHERE job_id = ? AND id > ? ORDER BY id LIMIT 1000",
            (job_id, after),
        )
        return {"lines": [dict(r) for r in rows]}

    @app.get("/api/jobs/{job_id}/files")
    def job_files(job_id: int, request: Request, session=Depends(current_session)):
        state = st(request)
        row = state.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if row is None:
            raise ApiError("not_found", "No such job.", 404)
        plan = json.loads(row["plan"] or "{}")
        files = plan.get("files") or []
        out = []
        if row["kind"] == "archive" and row["staging_key"] and not settings.demo:
            owner, name = validate_repo_id(row["repo_id"])
            base = settings.archive_dir / ".llm-ark" / "staging" / row["staging_key"] / "models" / owner / name
            final = settings.archive_dir / "snapshots" / owner / name / (row["commit_sha"] or "") / "models" / owner / name
            root = final if row["state"] == "succeeded" else base
            for f in files:
                done, state_name = 0, "waiting"
                try:
                    path = safe_child(root, f["path"])
                    if path.exists() and path.stat().st_size == f["size"]:
                        done, state_name = f["size"], "done"
                    else:
                        partial = path.with_name(path.name + ".incomplete")
                        if partial.exists():
                            done, state_name = partial.stat().st_size, "partial"
                except (OSError, LayoutError):
                    pass
                out.append({"path": f["path"], "size": f["size"], "bytes_done": done, "state": state_name})
        else:
            out = [{"path": f["path"], "size": f["size"], "bytes_done": f.get("bytes_done", 0),
                    "state": f.get("state", "waiting")} for f in files]
        return {"files": out}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: int, request: Request, session=Depends(current_session)):
        require_not_demo()
        return st(request).supervisor.cancel(job_id)

    @app.post("/api/jobs/{job_id}/retry")
    def retry_job(job_id: int, request: Request, session=Depends(current_session)):
        require_not_demo()
        return st(request).supervisor.retry(job_id)

    @app.post("/api/jobs/{job_id}/discard-partial")
    def discard_partial(job_id: int, request: Request, session=Depends(current_session)):
        require_not_demo()
        return st(request).supervisor.discard_partial(job_id)

    # ---------------------------------------------------------------- library
    @app.get("/api/library")
    def library(request: Request, session=Depends(current_session)):
        state = st(request)
        status = storage_status(state)
        models = catalog.library(state.db)
        failures = [
            {"job_id": r["id"], "repo_id": r["repo_id"], "kind": r["kind"], "code": r["error_code"],
             "message": r["error_message"], "at": r["finished_at"]}
            for r in state.db.query(
                "SELECT id, repo_id, kind, error_code, error_message, finished_at FROM jobs "
                "WHERE state='failed' AND finished_at > ? ORDER BY finished_at DESC LIMIT 5",
                (time.time() - 14 * 86400,),
            )
        ]
        return {
            "models": models,
            "totals": {"models": len(models), "bytes": sum(m["bytes"] for m in models if m["revisions"]),
                       "active_jobs": state.db.one("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')")[0],
                       "attention": sum(1 for m in models if m["status"] in {"damaged", "missing", "failed", "unverified"})},
            "storage": {"state": status.state, "headline": status.headline, "detail": status.detail,
                        "free_bytes": status.free_bytes, "total_bytes": status.total_bytes, "label": status.label,
                        "archive_id": status.archive_id, "can_write": status.can_write},
            "recent_failures": failures,
            "demo": settings.demo,
        }

    def _repo(owner: str, name: str) -> str:
        repo_id = f"{owner}/{name}"
        validate_repo_id(repo_id)
        return repo_id

    @app.get("/api/models/{owner}/{name}")
    def model(owner: str, name: str, request: Request, session=Depends(current_session)):
        repo_id = _repo(owner, name)
        data = catalog.model_detail(st(request).db, repo_id)
        if data is None:
            raise ApiError("not_found", "That model is not in the library.", 404)
        shown_root = "/archive" if settings.demo else str(settings.archive_dir)
        for snap in data["snapshots"]:
            snap["path"] = f"{shown_root}/{snap['rel_path']}"
            snap["payload_path"] = f"{snap['path']}/models/{repo_id}"
        return data

    @app.get("/api/models/{owner}/{name}/snapshots/{commit}/files")
    def snapshot_files(owner: str, name: str, commit: str, request: Request, session=Depends(current_session)):
        repo_id = _repo(owner, name)
        validate_commit(commit)
        state = st(request)
        snap = catalog.snapshot_by_commit(state.db, repo_id, commit)
        if snap is None or snap["state"] != "complete":
            raise ApiError("not_found", "That revision is not in the archive.", 404)
        details = json.loads(snap["verify_details"] or "{}")
        status_by_path = {f["path"]: f for f in details.get("files", [])}
        if settings.demo:
            files = details.get("demo_files", [])
            return {"files": files, "verified_at": snap["verified_at"], "method": snap["verify_method"]}
        if not storage_status(state).can_read:
            raise ApiError("storage_unavailable", "The archive is not readable right now.", 409)
        manifest = read_manifest(safe_child(settings.archive_dir, snap["rel_path"]), repo_id=repo_id,
                                 commit=commit, archive_id=state.supervisor.expected_archive_id())
        files = []
        for f in manifest.files:
            local = snap["verify_origin"] == "local"
            checked = status_by_path.get(f.path) if local else None
            files.append({
                "path": f.path, "size": f.size, "sha256": f.sha256,
                "hub_hash": f.hub_lfs_sha256 or f.hub_blob_id, "hub_hash_kind": "lfs-sha256" if f.hub_lfs_sha256 else "git-blob-sha1",
                "status": checked["status"] if checked else ("verified" if local and snap["verify_result"] == "intact" else "unchecked"),
                "reason": checked.get("reason") if checked else None,
            })
        return {"files": files, "verified_at": snap["verified_at"], "method": snap["verify_method"],
                "origin": snap["verify_origin"]}

    @app.get("/api/models/{owner}/{name}/snapshots/{commit}/readme")
    def snapshot_readme(owner: str, name: str, commit: str, request: Request, session=Depends(current_session)):
        repo_id = _repo(owner, name)
        validate_commit(commit)
        state = st(request)
        if settings.demo:
            return PlainTextResponse("# Demo model card\n\nThis is sample text shown in demo mode.\n")
        snap = catalog.snapshot_by_commit(state.db, repo_id, commit)
        if snap is None or snap["state"] != "complete":
            raise ApiError("not_found", "That revision is not in the archive.", 404)
        if not storage_status(state).can_read:
            raise ApiError("storage_unavailable", "The archive is not readable right now.", 409)
        snapshot_dir = safe_child(settings.archive_dir, snap["rel_path"])
        manifest = read_manifest(snapshot_dir, repo_id=repo_id, commit=commit,
                                 archive_id=state.supervisor.expected_archive_id())
        readme = next((f for f in manifest.files if f.path.lower() == "readme.md"), None)
        if readme is None:
            raise ApiError("no_readme", "This revision has no README.md.", 404)
        path = safe_child(safe_child(snapshot_dir, manifest.payload_dir), readme.path)
        try:
            with open_regular(path) as handle:
                raw = handle.read(256 * 1024)
        except OSError as exc:
            raise ApiError("no_readme", "Could not read README.md. Verify this revision offline.", 404) from exc
        text = raw.decode("utf-8", errors="replace")
        if text.startswith("---"):
            end = text.find("\n---", 3)
            if end != -1:
                text = text[end + 4:].lstrip("\n")
        return PlainTextResponse(text, headers={"Content-Security-Policy": "default-src 'none'; sandbox"})

    @app.post("/api/models/{owner}/{name}/check-upstream")
    def check_upstream(owner: str, name: str, request: Request, session=Depends(current_session)):
        """Read-only: compares Hugging Face's current revision with what is saved. Never downloads or mutates."""
        require_not_demo()
        repo_id = _repo(owner, name)
        state = st(request)
        if not state.db.one("SELECT id FROM models WHERE repo_id=?", (repo_id,)):
            raise ApiError("not_found", "That model is not in the library.", 404)
        try:
            return maintenance.check_upstream(state.db, settings, state.broker, repo_id)
        except LayoutError as exc:
            raise ApiError("local_only", str(exc), 409) from exc

    @app.get("/api/maintenance")
    def maintenance_status(request: Request, session=Depends(current_session)):
        db = st(request).db
        return {"schedule": maintenance.Schedule(**db.get_setting("schedule", {})).model_dump(),
                "sweep": db.get_setting("sweep"), "alerts": db.get_setting("alerts", []),
                "available": {c: bool(maintenance.destination(settings, c)) for c in ("discord", "ntfy")}}

    @app.put("/api/maintenance")
    def update_schedule(body: maintenance.Schedule, request: Request, session=Depends(current_session)):
        require_not_demo()
        state = st(request)
        for channel in ("ntfy", "discord"):
            if getattr(body, channel) and not maintenance.destination(settings, channel):
                raise ApiError("missing_destination", f"Configure a valid {channel} URL in appdata first.", 409)
        old = maintenance.Schedule(**state.db.get_setting("schedule", {}))
        if (old.frequency, old.weekday, old.day, old.hour) != (body.frequency, body.weekday, body.day, body.hour):
            state.db.set_setting("schedule_start", time.time())
        state.db.set_setting("schedule", body.model_dump())
        state.supervisor.wake()
        return maintenance_status(request, session)

    # ---------------------------------------------------------------- grouping (taxonomy overrides)
    class GroupingBody(BaseModel):
        lab: str | None = Field(default=None, max_length=96)
        family: str | None = Field(default=None, max_length=96)
        version: str | None = Field(default=None, max_length=48)
        release_id: str | None = Field(default=None, max_length=200)
        release_label: str | None = Field(default=None, max_length=96)

    @app.put("/api/models/{owner}/{name}/grouping")
    def set_grouping(owner: str, name: str, body: GroupingBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        repo_id = _repo(owner, name)
        state = st(request)
        if state.db.one("SELECT 1 FROM models WHERE repo_id = ?", (repo_id,)) is None:
            raise ApiError("not_found", "That model is not in the library.", 404)
        override = {k: v.strip() for k, v in body.model_dump().items() if isinstance(v, str) and v.strip()}
        if override.get("release_id"):
            validate_repo_id(override["release_id"])
        status = state.supervisor.storage()
        taxon = catalog.set_override(state.db, settings.archive_dir if status.can_read else None, repo_id,
                                     override or None, writable=status.can_write)
        state.broker.publish("library", repo_id=repo_id)
        return {"taxonomy": taxon}

    @app.delete("/api/models/{owner}/{name}/grouping")
    def clear_grouping(owner: str, name: str, request: Request, session=Depends(current_session)):
        require_not_demo()
        repo_id = _repo(owner, name)
        state = st(request)
        status = state.supervisor.storage()
        taxon = catalog.set_override(state.db, settings.archive_dir if status.can_read else None, repo_id, None,
                                     writable=status.can_write)
        state.broker.publish("library", repo_id=repo_id)
        return {"taxonomy": taxon}

    # ---------------------------------------------------------------- discover
    from . import discover as disc

    def _discover_payload(state: State, channel: str, force: bool = False) -> dict:
        if not (channel in {"for-you", "trending", "popular", "quantizations"} or
                (channel.startswith("lab:") and _valid_owner(channel[4:]))):
            raise ApiError("unknown_channel", "Unknown channel.", 404)
        gathered = state.discover.gather(channel, force=force)
        if "lists" not in gathered:
            return gathered
        ctx = disc.archive_context(state.db)
        free = storage_status(state).free_bytes
        items = disc.channel_items(channel, gathered["lists"], ctx, free)
        return {"channel": channel, "items": items, "enabled": True, "fetched_at": gathered["fetched_at"],
                "stale": gathered["stale"], "refreshing": gathered["refreshing"], "error": gathered["error"],
                "demo": settings.demo}

    def _valid_owner(owner: str) -> bool:
        try:
            validate_repo_id(f"{owner}/x")
            return True
        except LayoutError:
            return False

    @app.get("/api/discover")
    def discover_channel(request: Request, channel: str = "for-you", session=Depends(current_session)):
        return _discover_payload(st(request), channel)

    class RefreshBody(BaseModel):
        channel: str = Field(default="for-you", max_length=120)

    @app.post("/api/discover/refresh")
    def discover_refresh(body: RefreshBody, request: Request, session=Depends(current_session)):
        state = st(request)
        authmod.rate_limit(state.db, f"discover:{session.user_id}", limit=12, window=600, lockout=120)
        return _discover_payload(state, body.channel, force=True)

    @app.get("/api/discover/labs")
    def discover_labs(request: Request, session=Depends(current_session)):
        return {"labs": disc.labs_directory(st(request).db)}

    @app.put("/api/labs/{owner}/follow")
    def follow_lab(owner: str, request: Request, session=Depends(current_session)):
        if not _valid_owner(owner):
            raise ApiError("invalid_input", "Not a valid Hugging Face account name.", 400)
        st(request).db.execute("INSERT OR IGNORE INTO lab_follows(owner, followed_at) VALUES (?, ?)", (owner, time.time()))
        return {"owner": owner, "followed": True}

    @app.delete("/api/labs/{owner}/follow")
    def unfollow_lab(owner: str, request: Request, session=Depends(current_session)):
        st(request).db.execute("DELETE FROM lab_follows WHERE owner = ?", (owner,))
        return {"owner": owner, "followed": False}

    class DismissBody(BaseModel):
        repo_id: str = Field(max_length=200)

    @app.post("/api/discover/dismiss")
    def dismiss(body: DismissBody, request: Request, session=Depends(current_session)):
        validate_repo_id(body.repo_id)
        st(request).db.execute("INSERT OR REPLACE INTO discover_dismissed(repo_id, at) VALUES (?, ?)",
                               (body.repo_id, time.time()))
        return {"dismissed": body.repo_id}

    @app.delete("/api/discover/dismiss/{owner}/{name}")
    def undismiss(owner: str, name: str, request: Request, session=Depends(current_session)):
        repo_id = _repo(owner, name)
        st(request).db.execute("DELETE FROM discover_dismissed WHERE repo_id = ?", (repo_id,))
        return {"dismissed": None}

    class DiscoverSettingsBody(BaseModel):
        enabled: bool

    @app.put("/api/settings/discover")
    def discover_settings(body: DiscoverSettingsBody, request: Request, session=Depends(current_session)):
        st(request).db.set_setting("discover_enabled", body.enabled)
        return {"enabled": body.enabled}

    # ---------------------------------------------------------------- quarantine
    class QuarantineBody(BaseModel):
        confirm_commit: str = Field(max_length=64)

    @app.post("/api/models/{owner}/{name}/snapshots/{commit}/quarantine")
    def quarantine_snapshot(owner: str, name: str, commit: str, body: QuarantineBody, request: Request,
                            session=Depends(current_session)):
        require_not_demo()
        repo_id = _repo(owner, name)
        validate_commit(commit)
        if body.confirm_commit != commit:
            raise ApiError("confirm_mismatch", "Confirmation does not match this revision.", 400)
        require_write(request)
        state = st(request)
        if state.db.one("SELECT 1 FROM jobs WHERE repo_id=? AND state IN ('queued','running')", (repo_id,)):
            raise ApiError("busy", "Wait for this model's queued or running jobs to finish.", 409)
        snap = catalog.snapshot_by_commit(state.db, repo_id, commit)
        if snap is None or snap["state"] != "complete":
            raise ApiError("not_found", "That revision is not in the archive.", 404)
        src = safe_child(settings.archive_dir, snap["rel_path"])
        read_manifest(src, repo_id=repo_id, commit=commit, archive_id=state.supervisor.expected_archive_id())
        qroot = quarantine_root(settings.archive_dir)
        qroot.mkdir(parents=True, exist_ok=True)
        now = time.time()
        cur = state.db.execute(
            "INSERT INTO quarantine(snapshot_id, repo_id, commit_sha, reason, original_rel_path, quarantine_rel_path, "
            "bytes, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (snap["id"], repo_id, commit, "removed by user", snap["rel_path"], "", snap["bytes"], now),
        )
        qid = int(cur.lastrowid)
        rel = f".llm-ark/quarantine/q{qid}/{commit}"
        dest = safe_child(settings.archive_dir, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(src, dest)
        except OSError as exc:
            state.db.execute("DELETE FROM quarantine WHERE id = ?", (qid,))
            raise ApiError("move_failed", f"Could not move the revision aside: {exc.strerror}. Nothing was removed.", 500) from exc
        state.db.execute("UPDATE quarantine SET quarantine_rel_path = ? WHERE id = ?", (rel, qid))
        state.db.execute("UPDATE snapshots SET state = 'quarantined' WHERE id = ?", (snap["id"],))
        state.broker.publish("library", repo_id=repo_id)
        return {"quarantine_id": qid, "bytes": snap["bytes"], "path": rel}

    @app.get("/api/quarantine")
    def list_quarantine(request: Request, session=Depends(current_session)):
        rows = st(request).db.query("SELECT * FROM quarantine WHERE restored_at IS NULL AND purged_at IS NULL "
                                    "ORDER BY id DESC")
        return {"items": [dict(r) for r in rows]}

    @app.post("/api/quarantine/{qid}/restore")
    def restore(qid: int, request: Request, session=Depends(current_session)):
        require_not_demo()
        require_write(request)
        state = st(request)
        q = state.db.one("SELECT * FROM quarantine WHERE id = ?", (qid,))
        if q is None or q["restored_at"] or q["purged_at"]:
            raise ApiError("not_found", "Nothing to restore.", 404)
        if q["reason"] != "removed by user":
            raise ApiError("not_restorable", "This copy was replaced by a repair; the repaired copy is in place. Purge "
                           "it to free its space.", 409)
        src = safe_child(settings.archive_dir, q["quarantine_rel_path"])
        dest = safe_child(settings.archive_dir, q["original_rel_path"])
        if dest.exists():
            raise ApiError("target_exists", "A copy of this revision already exists at its original place.", 409)
        read_manifest(src, repo_id=q["repo_id"], commit=q["commit_sha"], archive_id=state.supervisor.expected_archive_id())
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(src, dest)
        try:
            src.parent.rmdir()
        except OSError:
            pass
        state.db.execute("UPDATE quarantine SET restored_at = ? WHERE id = ?", (time.time(), qid))
        state.db.execute("UPDATE snapshots SET state='complete', verify_origin='recorded', verify_details=NULL "
                         "WHERE id=?", (q["snapshot_id"],))
        state.broker.publish("library", repo_id=q["repo_id"])
        return {"restored": True}

    class PurgeBody(BaseModel):
        confirm: str = Field(max_length=300)

    @app.post("/api/quarantine/{qid}/purge")
    def purge(qid: int, body: PurgeBody, request: Request, session=Depends(current_session)):
        require_not_demo()
        require_write(request)
        state = st(request)
        q = state.db.one("SELECT * FROM quarantine WHERE id = ?", (qid,))
        if q is None or q["restored_at"] or q["purged_at"]:
            raise ApiError("not_found", "Nothing to purge.", 404)
        expected = f"{q['repo_id']}@{q['commit_sha'][:7]}"
        if body.confirm.strip() != expected:
            raise ApiError("confirm_mismatch", f"Type {expected} to permanently delete it.", 400)
        qroot = quarantine_root(settings.archive_dir)
        target = safe_child(settings.archive_dir, q["quarantine_rel_path"])
        holder = target.parent
        if holder.parent != qroot:
            raise ApiError("unsafe_path", "Refusing to delete outside quarantine.", 400)
        if target.exists():
            try:
                read_manifest(target, repo_id=q["repo_id"], commit=q["commit_sha"],
                              archive_id=state.supervisor.expected_archive_id())
            except LayoutError as exc:
                raise ApiError("unsafe_path", "Quarantined folder has no matching manifest; not deleted.", 409) from exc
            remove_tree_inside(qroot, target)  # never delete siblings, even in a reused quarantine folder
            try:
                holder.rmdir()
            except OSError:
                pass
        state.db.execute("UPDATE quarantine SET purged_at = ? WHERE id = ?", (time.time(), qid))
        if q["reason"] == "removed by user":
            state.db.execute("UPDATE snapshots SET state='purged' WHERE id=? AND state='quarantined' AND "
                             "NOT EXISTS (SELECT 1 FROM quarantine WHERE snapshot_id=? AND reason='removed by user' "
                             "AND purged_at IS NULL AND restored_at IS NULL)", (q["snapshot_id"], q["snapshot_id"]))
        state.broker.publish("library", repo_id=q["repo_id"])
        return {"purged": True}

    # ---------------------------------------------------------------- settings and diagnostics
    @app.get("/api/settings")
    def get_settings(request: Request, session=Depends(current_session)):
        return {
            "version": __version__,
            "upstream": UPSTREAM_PIN,
            "hub": urlparse(settings.hf_endpoint).hostname,
            "export_dir": str(settings.export_dir) if settings.export_dir else None,
            "cookie_secure": settings.cookie_secure,
            "demo": settings.demo,
            "user": session.username,
            "archive_dir": str(settings.archive_dir),
            "discover_enabled": bool(st(request).db.get_setting("discover_enabled", True)),
        }

    @app.get("/api/diagnostics")
    def diagnostics(request: Request, session=Depends(current_session)):
        state = st(request)
        status = storage_status(state)
        counts = {r["state"]: r["n"] for r in state.db.query("SELECT state, COUNT(*) n FROM jobs GROUP BY state")}
        data = {
            "version": __version__, "upstream": UPSTREAM_PIN, "storage": status.to_json(),
            "config_fs": state.db.config_fstype, "jobs": counts,
            "models": state.db.one("SELECT COUNT(*) n FROM models")["n"],
            "snapshots": state.db.one("SELECT COUNT(*) n FROM snapshots WHERE state='complete'")["n"],
            "token_configured": hub.token_source(settings)[0] is not None,
            "reconcile": state.supervisor.last_reconcile,
            "uid": os.getuid(), "gid": os.getgid(),
        }
        return JSONResponse(json.loads(redact(json.dumps(data, default=str))))

    # ---------------------------------------------------------------- events
    @app.get("/api/events")
    async def events(request: Request, session=Depends(current_session)):
        state = st(request)
        queue = state.broker.subscribe()
        try:
            last = int(request.headers.get("last-event-id") or 0)
        except ValueError:
            last = 0

        async def stream():
            try:
                yield "retry: 3000\n\n"
                for event in state.broker.since(last):
                    yield sse_format(event)
                next_check = time.monotonic() + 15
                while not await request.is_disconnected():
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=max(0, next_check - time.monotonic()))
                    except TimeoutError:
                        event = None
                    if time.monotonic() >= next_check:
                        current = await asyncio.to_thread(authmod.load_session, state.db, request.cookies.get(SESSION_COOKIE),
                                                          idle=settings.session_idle_seconds, touch=False)
                        if current is None:
                            break
                        next_check = time.monotonic() + 15
                    yield sse_format(event) if event else ": keepalive\n\n"
            finally:
                state.broker.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ---------------------------------------------------------------- SPA
    static_dir = settings.static_dir
    if static_dir and static_dir.is_dir():
        index = static_dir / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise ApiError("not_found", "Not found.", 404)
            if path:
                try:
                    candidate = safe_child(static_dir, path)
                except LayoutError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    headers = {"Cache-Control": "public, max-age=31536000, immutable"} if path.startswith("assets/") \
                        else {"Cache-Control": "no-cache"}
                    return FileResponse(candidate, headers=headers)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


# ------------------------------------------------------------------------------------------- helpers


def error_response(status: int, code: str, message: str, hint: str | None = None, **extra) -> JSONResponse:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if hint:
        body["error"]["hint"] = hint
    for k, v in extra.items():
        if v is not None:
            body["error"][k] = v
    return JSONResponse(body, status_code=status)


def client_ip(request: Request, settings: Settings) -> str:
    peer = request.client.host if request.client else "unknown"
    if not settings.trusted_proxies:
        return peer
    try:
        peer_addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not any(peer_addr in net for net in settings.trusted_proxies):
        return peer
    forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
    for hop in reversed(forwarded):
        try:
            addr = ipaddress.ip_address(hop)
        except ValueError:
            return peer
        if not any(addr in net for net in settings.trusted_proxies):
            return hop
    return peer


def request_origin(request: Request, settings: Settings) -> str:
    scheme = request.url.scheme
    host = request.headers.get("host", "")
    peer = request.client.host if request.client else None
    if settings.trusted_proxies and peer:
        try:
            trusted = any(ipaddress.ip_address(peer) in n for n in settings.trusted_proxies)
        except ValueError:
            trusted = False
        if trusted:
            scheme = request.headers.get("x-forwarded-proto", scheme).split(",")[0].strip()
            host = request.headers.get("x-forwarded-host", host).split(",")[0].strip()
    return f"{scheme}://{host}".lower()


def origin_problem(request: Request, settings: Settings) -> str | None:
    """Reject cross-site writes: Origin (or Referer) must match this server or an allowed public origin."""
    if request.headers.get("sec-fetch-site") == "cross-site":
        return "Cross-site request refused."
    origin = request.headers.get("origin")
    if not origin:
        referer = request.headers.get("referer")
        if not referer:
            return "Missing Origin header."
        parsed = urlparse(referer)
        origin = f"{parsed.scheme}://{parsed.netloc}"
    origin = origin.lower().rstrip("/")
    allowed = {request_origin(request, settings), *(o.lower() for o in settings.public_origins)}
    if origin not in allowed:
        return "Request origin does not match this server."
    return None


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_absolute_seconds,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )


CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
)


def apply_security_headers(response: Response, settings: Settings, path: str) -> None:
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.cookie_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
