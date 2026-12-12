"""Container-local commands. Run with `docker exec -it llm-ark llm-ark <command>`."""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

from . import __version__


def _db(settings):
    from .db import Database

    path = settings.db_path if not settings.demo else settings.config_dir / "demo.sqlite3"
    return Database(path)


def cmd_serve(args, settings) -> int:
    import uvicorn

    from .app import create_app

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        proxy_headers=False,
        server_header=False,
        date_header=False,
        log_level="info",
        access_log=False,
        timeout_graceful_shutdown=20,
    )
    return 0


def cmd_setup_code(args, settings) -> int:
    from .auth import AuthError, issue_setup_code

    db = _db(settings)
    try:
        code = issue_setup_code(db)
    except AuthError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    print("One-time setup code (valid 30 minutes, single use):")
    print()
    print(f"    {code}")
    print()
    print("Open LLM Ark in your browser and enter it with a new admin username and password.")
    return 0


def cmd_reset_password(args, settings) -> int:
    from .auth import AuthError, reset_password_offline

    db = _db(settings)
    password = sys.stdin.readline().rstrip("\n") if args.stdin else getpass.getpass("New password: ")
    if not args.stdin and getpass.getpass("Repeat: ") != password:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    try:
        reset_password_offline(db, args.username, password)
    except AuthError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    print(f"Password for {args.username} replaced; all sessions signed out.")
    return 0


def cmd_backup_db(args, settings) -> int:
    from .db import backup_catalog
    from .storage import inspect_archive

    db = _db(settings)
    if args.to:
        path = db.backup_to(Path(args.to))
    else:
        status = inspect_archive(settings.archive_dir, db.get_setting("archive_id"),
                                 allow_non_mount=settings.allow_non_mount_archive)
        if not status.can_write:
            print(status.headline, file=sys.stderr)
            return 1
        path = backup_catalog(db, settings.archive_dir, settings.catalog_backups_kept)
    print(path)
    return 0


def cmd_status(args, settings) -> int:
    from . import catalog
    from .storage import inspect_archive

    db = _db(settings)
    status = inspect_archive(settings.archive_dir, db.get_setting("archive_id"),
                             allow_non_mount=settings.allow_non_mount_archive, probe_write=False)
    models = catalog.library(db)
    print(json.dumps({"version": __version__, "storage": {"state": status.state, "headline": status.headline},
                      "models": len(models),
                      "attention": [m["repo_id"] for m in models if m["status"] in {"damaged", "missing", "failed"}]},
                     indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    from .settings import load_settings

    parser = argparse.ArgumentParser(prog="llm-ark", description="LLM Ark: keep the weights when the cloud goes dark.")
    parser.add_argument("--version", action="version", version=f"llm-ark {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="run the web app (default)")
    sub.add_parser("setup-code", help="print a one-time code for creating the first admin")
    reset = sub.add_parser("reset-password", help="replace a user's password (container-local recovery)")
    reset.add_argument("username")
    reset.add_argument("--stdin", action="store_true", help="read the new password from stdin")
    backup = sub.add_parser("backup-db", help="write a consistent catalog backup (default: onto the archive share)")
    backup.add_argument("--to", help="private full backup including login data, specify a protected file path")
    sub.add_parser("status", help="print storage state and library summary")
    args = parser.parse_args(argv)
    settings = load_settings()
    handlers = {None: cmd_serve, "serve": cmd_serve, "setup-code": cmd_setup_code, "reset-password": cmd_reset_password,
                "backup-db": cmd_backup_db, "status": cmd_status}
    return handlers[args.command](args, settings)


if __name__ == "__main__":
    raise SystemExit(main())
