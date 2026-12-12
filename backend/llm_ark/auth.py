"""Local admin authentication: one-time setup code, Argon2id, server-side sessions, rate limits."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .db import Database

# Argon2id, RFC 9106 "second recommended" style parameters (64 MiB, t=3, p=4).
_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4, hash_len=32, salt_len=16)
_DUMMY_HASH = _hasher.hash("llm-ark-dummy-password-for-timing")

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$")
MIN_PASSWORD = 12
MAX_PASSWORD = 256
SETUP_CODE_TTL = 30 * 60
SETUP_CODE_MIN_LEN = 24


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retry_after = retry_after


@dataclass
class Session:
    user_id: int
    username: str
    csrf_token: str
    token_hash: str
    expires_at: float


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored: str | None, password: str) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_new_credentials(username: str, password: str) -> None:
    if not USERNAME_RE.fullmatch(username or ""):
        raise AuthError("invalid_username", "Use 2–32 letters, digits, dots, dashes or underscores.")
    if not password or len(password) < MIN_PASSWORD:
        raise AuthError("weak_password", f"Use at least {MIN_PASSWORD} characters.")
    if len(password) > MAX_PASSWORD:
        raise AuthError("weak_password", f"Use at most {MAX_PASSWORD} characters.")
    if password.lower() == username.lower():
        raise AuthError("weak_password", "The password cannot be the username.")


def admin_exists(db: Database) -> bool:
    return db.one("SELECT 1 FROM users LIMIT 1") is not None


# Setup codes ---------------------------------------------------------------------------------


def issue_setup_code(db: Database, now: float | None = None) -> str:
    """Create a fresh one-time setup code (printed by `llm-ark setup-code`, never logged)."""
    if admin_exists(db):
        raise AuthError("already_set_up", "An admin account already exists.", 409)
    now = now or time.time()
    code = "-".join(secrets.token_hex(4) for _ in range(6))  # 48 hex chars of entropy, grouped
    with db.tx() as conn:
        conn.execute("UPDATE setup_codes SET used_at = ? WHERE used_at IS NULL", (now,))
        conn.execute(
            "INSERT INTO setup_codes(code_hash, created_at, expires_at) VALUES (?, ?, ?)",
            (_hasher.hash(code), now, now + SETUP_CODE_TTL),
        )
    return code


def consume_setup_code(db: Database, code: str, file_code: str | None, now: float | None = None) -> None:
    now = now or time.time()
    code = (code or "").strip()
    if file_code is not None:
        file_code = file_code.strip()
        if len(file_code) >= SETUP_CODE_MIN_LEN and hmac.compare_digest(code.encode(), file_code.encode()):
            return
    rows = db.query(
        "SELECT id, code_hash FROM setup_codes WHERE used_at IS NULL AND expires_at > ? ORDER BY id DESC",
        (now,),
    )
    for row in rows:
        try:
            if _hasher.verify(row["code_hash"], code):
                db.execute("UPDATE setup_codes SET used_at = ? WHERE id = ?", (now, row["id"]))
                return
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            continue
    raise AuthError(
        "bad_setup_code",
        "That setup code is not valid or has expired. Run `llm-ark setup-code` in the container for a new one.",
        403,
    )


def create_admin(db: Database, username: str, password: str) -> int:
    validate_new_credentials(username, password)
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise AuthError("already_set_up", "An admin account already exists.", 409)
        cur = conn.execute(
            "INSERT INTO users(username, password_hash, created_at) VALUES (?, ?, ?)",
            (username, hash_password(password), time.time()),
        )
        conn.execute("UPDATE setup_codes SET used_at = ? WHERE used_at IS NULL", (time.time(),))
        return int(cur.lastrowid)


def change_password(db: Database, user_id: int, current: str, new: str) -> None:
    row = db.one("SELECT username, password_hash FROM users WHERE id = ?", (user_id,))
    if row is None or not verify_password(row["password_hash"], current):
        raise AuthError("bad_credentials", "The current password is not correct.", 403)
    validate_new_credentials(row["username"], new)
    with db.tx() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new), user_id))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def reset_password_offline(db: Database, username: str, new: str) -> None:
    """Container-local recovery (`llm-ark reset-password`): replaces the hash, ends all sessions."""
    row = db.one("SELECT id FROM users WHERE username = ?", (username,))
    if row is None:
        raise AuthError("unknown_user", "No such user.", 404)
    validate_new_credentials(username, new)
    with db.tx() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new), row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))


# Rate limiting -------------------------------------------------------------------------------


def rate_limit(db: Database, key: str, limit: int, window: float, lockout: float, now: float | None = None) -> None:
    """Count an attempt for `key`; raise AuthError(429) when over the limit."""
    now = now or time.time()
    with db.tx() as conn:
        row = conn.execute("SELECT window_start, count, locked_until FROM rate_limits WHERE key = ?", (key,)).fetchone()
        if row and row["locked_until"] > now:
            raise AuthError(
                "rate_limited",
                "Too many attempts. Wait a few minutes and try again.",
                429,
                retry_after=int(row["locked_until"] - now) + 1,
            )
        if row is None or now - row["window_start"] > window:
            conn.execute(
                "INSERT INTO rate_limits(key, window_start, count, locked_until) VALUES (?, ?, 1, 0) "
                "ON CONFLICT(key) DO UPDATE SET window_start = excluded.window_start, count = 1, locked_until = 0",
                (key, now),
            )
            return
        count = row["count"] + 1
        locked = now + lockout if count > limit else 0
        conn.execute("UPDATE rate_limits SET count = ?, locked_until = ? WHERE key = ?", (count, locked, key))
    if locked:
        raise AuthError("rate_limited", "Too many attempts. Wait a few minutes and try again.", 429, int(lockout))


def clear_rate_limit(db: Database, key: str) -> None:
    db.execute("DELETE FROM rate_limits WHERE key = ?", (key,))


# Sessions ------------------------------------------------------------------------------------


def login(
    db: Database,
    username: str,
    password: str,
    *,
    ip: str,
    user_agent: str,
    idle: int,
    absolute: int,
    previous_token: str | None = None,
) -> tuple[str, Session]:
    rate_limit(db, f"login-ip:{ip}", limit=10, window=900, lockout=900)
    rate_limit(db, f"login-user:{(username or '').lower()}", limit=10, window=900, lockout=900)
    row = db.one("SELECT id, username, password_hash FROM users WHERE username = ?", (username or "",))
    if not verify_password(row["password_hash"] if row else None, password or ""):
        raise AuthError("bad_credentials", "Username or password is not correct.", 401)
    clear_rate_limit(db, f"login-user:{username.lower()}")
    if previous_token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(previous_token),))
    db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (time.time(), row["id"]))
    return start_session(db, row["id"], row["username"], ip=ip, user_agent=user_agent, idle=idle, absolute=absolute)


def start_session(
    db: Database, user_id: int, username: str, *, ip: str, user_agent: str, idle: int, absolute: int
) -> tuple[str, Session]:
    now = time.time()
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    expires = now + absolute
    db.execute(
        "INSERT INTO sessions(token_hash, user_id, csrf_token, created_at, last_seen_at, expires_at, ip, user_agent) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (hash_token(token), user_id, csrf, now, now, expires, ip[:64], (user_agent or "")[:200]),
    )
    db.execute("DELETE FROM sessions WHERE expires_at < ? OR last_seen_at < ?", (now, now - idle))
    return token, Session(user_id, username, csrf, hash_token(token), expires)


def load_session(db: Database, token: str | None, *, idle: int, touch: bool = True) -> Session | None:
    if not token or len(token) > 128:
        return None
    now = time.time()
    row = db.one(
        "SELECT s.token_hash, s.user_id, s.csrf_token, s.expires_at, s.last_seen_at, u.username "
        "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (hash_token(token),),
    )
    if row is None:
        return None
    if row["expires_at"] < now or row["last_seen_at"] < now - idle:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
        return None
    if touch and now - row["last_seen_at"] > 60:
        db.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, row["token_hash"]))
    return Session(row["user_id"], row["username"], row["csrf_token"], row["token_hash"], row["expires_at"])


def end_session(db: Database, token: str | None) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),))


def end_other_sessions(db: Database, user_id: int, keep_hash: str) -> int:
    cur = db.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user_id, keep_hash))
    return cur.rowcount
