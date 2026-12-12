"""Authentication, authorization, CSRF/Origin, token handling, unsafe inputs and paths."""

from __future__ import annotations

import json

import pytest

from conftest import ORIGIN
from fakehub import tiny_model_files

GOOD_TOKEN = "hf_" + "R" * 34
WRITE_TOKEN = "hf_" + "W" * 34


def test_setup_requires_one_time_code(make_ark):
    ark = make_ark()
    boot = ark.get("/api/bootstrap").json()
    assert boot["admin_exists"] is False and boot["authenticated"] is False
    r = ark.post("/api/setup/admin", json={"setup_code": "guess", "username": "keeper", "password": "x" * 16})
    assert r.status_code == 403 and r.json()["error"]["code"] == "bad_setup_code"
    from llm_ark.auth import issue_setup_code

    code = issue_setup_code(ark.state.db)
    weak = ark.post("/api/setup/admin", json={"setup_code": code, "username": "keeper", "password": "short"})
    assert weak.status_code == 400
    ok = ark.post("/api/setup/admin", json={"setup_code": code, "username": "keeper", "password": "a long passphrase"})
    assert ok.status_code == 200
    again = ark.post("/api/setup/admin", json={"setup_code": code, "username": "mallory", "password": "another long one"})
    assert again.status_code == 409  # no first-visitor takeover after setup
    stored = ark.state.db.one("SELECT password_hash FROM users")["password_hash"]
    assert stored.startswith("$argon2id$")


def test_setup_code_rate_limited(make_ark):
    ark = make_ark()
    codes = [ark.post("/api/setup/admin", json={"setup_code": f"x{i}", "username": "k1", "password": "y" * 16}).status_code
             for i in range(8)]
    assert 429 in codes


def test_api_requires_authentication(make_ark):
    ark = make_ark()
    for url in ("/api/library", "/api/storage", "/api/jobs", "/api/token", "/api/events", "/api/diagnostics"):
        r = ark.get(url)
        assert r.status_code == 401, url
    r = ark.post("/api/resolve", json={"input": "acme/toy-llm"})
    assert r.status_code == 401


def test_csrf_and_origin_enforced(ark):
    no_csrf = ark.client.post("/api/storage/recheck", headers={"Origin": ORIGIN})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "bad_csrf"
    evil = ark.client.post("/api/storage/recheck", headers={"Origin": "https://evil.example", "X-CSRF-Token": ark.csrf})
    assert evil.status_code == 403 and evil.json()["error"]["code"] == "bad_origin"
    no_origin = ark.client.post("/api/storage/recheck", headers={"X-CSRF-Token": ark.csrf})
    assert no_origin.status_code == 403
    cross = ark.client.post("/api/storage/recheck", headers={"Origin": ORIGIN, "X-CSRF-Token": ark.csrf,
                                                              "Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403
    ok = ark.post("/api/storage/recheck")
    assert ok.status_code == 200


def test_session_cookie_flags_rotation_and_logout(make_ark):
    ark = make_ark()
    ark.setup_admin()
    first = ark.client.cookies.get("ark_session")
    r = ark.post("/api/auth/login", json={"username": "keeper", "password": "correct horse battery"})
    assert r.status_code == 200
    cookie_header = r.headers["set-cookie"].lower()
    assert "httponly" in cookie_header and "samesite=strict" in cookie_header and "path=/" in cookie_header
    second = ark.client.cookies.get("ark_session")
    assert second and second != first, "login rotates the session"
    ark.csrf = r.json()["csrf_token"]
    from llm_ark.auth import hash_token

    assert ark.state.db.one("SELECT 1 FROM sessions WHERE token_hash=?", (hash_token(first),)) is None
    assert ark.post("/api/auth/logout").status_code == 200
    assert ark.get("/api/library").status_code == 401


def test_secure_cookie_in_https_mode(make_ark):
    ark = make_ark({"LLM_ARK_COOKIE_SECURE": "1"})
    from llm_ark.auth import issue_setup_code

    code = issue_setup_code(ark.state.db)
    r = ark.post("/api/setup/admin", json={"setup_code": code, "username": "keeper", "password": "a long passphrase"})
    assert "secure" in r.headers["set-cookie"].lower()
    assert r.headers.get("strict-transport-security")


def test_login_rate_limit(ark):
    statuses = [ark.post("/api/auth/login", json={"username": "keeper", "password": "wrong password!"}).status_code
                for _ in range(12)]
    assert statuses[0] == 401 and 429 in statuses


def test_forwarded_headers_ignored_without_trusted_proxy(make_ark):
    ark = make_ark()
    ark.setup_admin()
    for _ in range(11):
        ark.client.post("/api/auth/login", json={"username": "x1", "password": "wrong password!"},
                        headers={"Origin": ORIGIN, "X-Forwarded-For": f"10.0.0.{_}"})
    r = ark.client.post("/api/auth/login", json={"username": "x2", "password": "wrong password!"},
                        headers={"Origin": ORIGIN, "X-Forwarded-For": "10.9.9.9"})
    assert r.status_code == 429, "spoofed X-Forwarded-For must not reset the per-IP limit"


def test_security_headers(ark):
    r = ark.get("/api/library")
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "script-src 'self'" in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["cache-control"] == "no-store"


def test_token_saved_validated_never_returned(ready_ark, hub, dirs, toy_repo):
    hub.tokens[GOOD_TOKEN] = {"name": "alice", "auth": {"accessToken": {"role": "read"}}}
    hub.tokens[WRITE_TOKEN] = {"name": "alice", "auth": {"accessToken": {"role": "write"}}}
    bad = ready_ark.req("PUT", "/api/token", json={"token": "hf_" + "Z" * 34})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_token"
    too_strong = ready_ark.req("PUT", "/api/token", json={"token": WRITE_TOKEN})
    assert too_strong.status_code == 400 and too_strong.json()["error"]["code"] == "token_too_powerful"
    r = ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
    assert r.status_code == 200 and GOOD_TOKEN not in r.text and r.json()["account"] == "alice"
    g = ready_ark.get("/api/token")
    assert GOOD_TOKEN not in g.text and g.json()["configured"] is True
    token_file = dirs["config"] / "secrets" / "hf_token"
    assert oct(token_file.stat().st_mode & 0o777) == "0o600"
    private = hub.add_repo("acme/private-llm", private=True, allowed_tokens={GOOD_TOKEN})
    private.add_commit(tiny_model_files("p"))
    preview, job = ready_ark.archive("acme/private-llm")
    assert job["state"] == "succeeded", job
    assert any(authed for (m, p, authed) in hub.requests if "private-llm" in p)
    # the token never shows up in API payloads, job logs, diagnostics, the DB or the archive
    for url in ("/api/library", "/api/jobs", "/api/diagnostics", f"/api/jobs/{job['id']}/log", "/api/storage"):
        assert GOOD_TOKEN not in ready_ark.get(url).text, url
    db_bytes = (dirs["config"] / "llm-ark.sqlite3").read_bytes()
    assert GOOD_TOKEN.encode() not in db_bytes
    for path in dirs["archive"].rglob("*"):
        if path.is_file() and path.stat().st_size < 5_000_000:
            assert GOOD_TOKEN.encode() not in path.read_bytes(), path
    d = ready_ark.req("DELETE", "/api/token")
    assert d.status_code == 200 and not token_file.exists()


def test_public_models_never_send_a_token(ready_ark, hub, toy_repo):
    preview, job = ready_ark.archive("acme/toy-llm")
    assert job["state"] == "succeeded"
    assert not any(authed for (_, _, authed) in hub.requests)


def test_gated_and_access_errors_are_distinct(ready_ark, hub):
    gated = hub.add_repo("meta/gated-llm", gated=True)
    gated.add_commit(tiny_model_files("g"))
    r = ready_ark.post("/api/resolve", json={"input": "meta/gated-llm"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "gated"
    assert "Request access" in r.json()["error"]["hint"]
    nf = ready_ark.post("/api/resolve", json={"input": "nobody/missing"})
    assert nf.status_code == 404 and nf.json()["error"]["code"] == "repo_not_found"
    hub.add_repo("acme/rev").add_commit(tiny_model_files("r"))
    rv = ready_ark.post("/api/resolve", json={"input": "acme/rev", "revision": "no-such-branch"})
    assert rv.status_code == 404 and rv.json()["error"]["code"] == "revision_not_found"
    hub.tokens[GOOD_TOKEN] = {"name": "bob", "auth": {"accessToken": {"role": "read"}}}
    ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
    r = ready_ark.post("/api/resolve", json={"input": "meta/gated-llm"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "gated_no_access"
    hub.stop()
    down = ready_ark.post("/api/resolve", json={"input": "acme/rev"})
    assert down.status_code == 503 and down.json()["error"]["message"] == "Hugging Face unreachable. Nothing was queued."


@pytest.mark.parametrize("text,code", [
    ("https://evil.example/acme/toy-llm", "unsupported_url"),
    ("http://127.0.0.1:8000/acme/toy-llm", "unsupported_url"),
    ("https://huggingface.co.evil.example/acme/toy", "unsupported_url"),
    ("https://user:pw@huggingface.co/acme/toy", "unsupported_url"),
    ("https://huggingface.co/datasets/acme/data", "unsupported_repo_type"),
    ("../../etc/passwd", "invalid_repo_id"),
    ("acme/..", "invalid_repo_id"),
    ("acme/toy/extra", "invalid_repo_id"),
    ("file:///etc/passwd", "unsupported_url"),
    ("", "empty_input"),
])
def test_unsafe_model_inputs_rejected(ready_ark, text, code, hub):
    before = len(hub.requests)
    r = ready_ark.post("/api/resolve", json={"input": text})
    assert r.status_code == 400 and r.json()["error"]["code"] == code, r.text
    assert len(hub.requests) == before, "nothing is fetched for rejected input"


def test_unsafe_revision_rejected(ready_ark, hub):
    r = ready_ark.post("/api/resolve", json={"input": "acme/toy", "revision": "../../main"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_revision"


def test_repo_with_traversal_paths_is_refused(ready_ark, hub, dirs):
    evil = hub.add_repo("evil/traversal")
    evil.add_commit({"config.json": b"{}", "../../escape.txt": b"pwned"})
    r = ready_ark.post("/api/resolve", json={"input": "evil/traversal"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsafe_repo"
    assert not (dirs["archive"].parent / "escape.txt").exists()


def test_unsafe_api_paths(ready_ark, toy_repo, dirs):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    for url in ("/api/models/../etc", "/api/models/acme/..%2F..", f"/api/models/acme/toy-llm/snapshots/{'z' * 40}/files"):
        assert ready_ark.get(url).status_code in (400, 404), url
    # A symlink planted inside a snapshot is refused rather than followed
    target = dirs["archive"] / "snapshots/acme/toy-llm" / commit / "models/acme/toy-llm" / "config.json"
    target.unlink()
    outside = dirs["archive"].parent / "outside-secret.txt"
    outside.write_text("secret")
    target.symlink_to(outside)
    v = ready_ark.run_job("verify", "acme/toy-llm", commit)
    summary = v["result"]["verify"]
    assert summary["ok"] is False and any(p["path"] == "config.json" for p in summary["problems"])


def test_purge_never_leaves_quarantine(ready_ark, toy_repo, dirs):
    preview, _ = ready_ark.archive("acme/toy-llm")
    commit = preview["resolved_commit"]
    r = ready_ark.post(f"/api/models/acme/toy-llm/snapshots/{commit}/quarantine", json={"confirm_commit": commit})
    qid = r.json()["quarantine_id"]
    precious = dirs["archive"].parent / "precious"
    precious.mkdir()
    (precious / "keep.txt").write_text("keep")
    ready_ark.state.db.execute("UPDATE quarantine SET quarantine_rel_path = ? WHERE id = ?", ("../precious", qid))
    bad = ready_ark.post(f"/api/quarantine/{qid}/purge", json={"confirm": f"acme/toy-llm@{commit[:7]}"})
    assert bad.status_code == 400
    assert (precious / "keep.txt").exists()


def test_child_never_receives_token_in_argv(ready_ark, hub, monkeypatch, toy_repo):
    hub.tokens[GOOD_TOKEN] = {"name": "alice", "auth": {"accessToken": {"role": "read"}}}
    ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
    import subprocess

    seen = {}
    real = subprocess.Popen

    def spy(argv, *args, **kwargs):
        seen["argv"] = argv
        seen["env"] = kwargs.get("env", {})
        return real(argv, *args, **kwargs)

    monkeypatch.setattr("llm_ark.supervisor.subprocess.Popen", spy)
    ready_ark.archive("acme/toy-llm")
    assert seen["argv"][1:] == ["-I", "-m", "llm_ark.runner"]
    assert GOOD_TOKEN not in " ".join(seen["argv"])
    assert GOOD_TOKEN not in json.dumps(seen["env"])
    assert seen["env"]["HF_TOKEN_PATH"].endswith("hf_token")
    assert "HF_TOKEN" not in seen["env"]


def test_netguard_policy(monkeypatch):
    monkeypatch.setattr("llm_ark.netguard.socket.getaddrinfo",
                        lambda *args, **kwargs: [(None, None, None, "", ("1.1.1.1", 443))])
    import httpx

    from llm_ark.netguard import BlockedDestination, make_guard

    guard = make_guard("https://huggingface.co")

    def check(url, headers=None):
        request = httpx.Request("GET", url, headers=headers or {})
        guard(request)
        return request

    for bad in ("http://huggingface.co/x", "https://evil.example/x", "https://huggingface.co.evil.example/x",
                "https://localhost/x", "https://169.254.169.254/latest"):
        with pytest.raises(BlockedDestination):
            check(bad)
    with pytest.raises(BlockedDestination):
        check("https://huggingface.co:8443/api/models/x")
    req = check("https://cdn-lfs.hf.co/x", {"authorization": "Bearer hf_secret_value_123"})
    assert "authorization" not in req.headers, "tokens are only sent to the Hub host itself"
    req = check("https://huggingface.co/api/models/x", {"authorization": "Bearer hf_secret_value_123"})
    assert req.headers["authorization"].startswith("Bearer")
    monkeypatch.setattr("llm_ark.netguard.socket.getaddrinfo",
                        lambda *args, **kwargs: [(None, None, None, "", ("100.64.0.1", 443))])
    with pytest.raises(BlockedDestination):
        check("https://huggingface.co/api/models/x")


def test_redaction():
    from llm_ark.redact import redact, register_secret

    register_secret("hf_abcdefghijklmnopqrstuvwxyz0123")
    text = redact("token hf_abcdefghijklmnopqrstuvwxyz0123 Authorization: Bearer abc.def.ghi ?X-Amz-Signature=xyz&a=1")
    assert "hf_abc" not in text and "abc.def.ghi" not in text and "xyz" not in text


def test_form_validation_never_echoes_secrets(ark):
    secret = "hf_" + "A" * 500
    for response in (ark.req("PUT", "/api/token", json={"token": secret}),
                     ark.post("/api/auth/login", json={"username": "admin", "password": secret})):
        assert response.status_code == 422
        assert secret not in response.text
        assert response.json()["error"]["code"] == "invalid_input"
    oversized = ark.post("/api/auth/login", json={"password": "x" * 20000})
    assert oversized.status_code == 413


def test_ambiguous_token_roles_are_not_saved(ready_ark, hub):
    for access in ({}, {"role": "admin"}, {"role": "fineGrained"}):
        hub.tokens[GOOD_TOKEN] = {"name": "alice", "auth": {"accessToken": access}}
        r = ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unknown_token_role"
        assert not ready_ark.get("/api/token").json()["configured"]


def test_storage_read_only_session_check_does_not_extend_idle_timeout(ark):
    from llm_ark.auth import load_session

    db = ark.state.db
    db.execute("UPDATE sessions SET last_seen_at=last_seen_at-3600")
    before = db.one("SELECT last_seen_at FROM sessions")[0]
    assert load_session(db, ark.client.cookies.get("ark_session"), idle=7200, touch=False)
    assert db.one("SELECT last_seen_at FROM sessions")[0] == before


def test_no_partial_queue_for_invalid_batch(ready_ark, toy_repo):
    ready_ark.archive("acme/toy-llm")
    response = ready_ark.post("/api/verify-many", json={"repo_ids": ["acme/toy-llm", "invalid"]})
    assert response.status_code == 400
    assert not ready_ark.state.db.one("SELECT 1 FROM jobs WHERE kind='verify'")


def test_private_release_not_sent_to_discover(ready_ark, hub):
    from llm_ark.discover import channel_fetches

    hub.tokens[GOOD_TOKEN] = {"name": "alice", "auth": {"accessToken": {"role": "read"}}}
    ready_ark.req("PUT", "/api/token", json={"token": GOOD_TOKEN})
    private = hub.add_repo("acme/hidden", private=True, allowed_tokens={GOOD_TOKEN})
    private.add_commit(tiny_model_files("hidden"))
    assert ready_ark.archive("acme/hidden")[1]["state"] == "succeeded"
    assert not channel_fetches(ready_ark.state.db, "quantizations")


def test_archive_confirmation_rechecks_free_space(ready_ark, toy_repo, monkeypatch):
    preview = ready_ark.resolve("acme/toy-llm")
    monkeypatch.setattr("llm_ark.storage._space", lambda path: (10**12, 0))
    error = ready_ark.confirm(preview["preview_id"], expect=409)
    assert error["error"]["code"] == "insufficient_space"
    assert ready_ark.get("/api/jobs").json()["jobs"] == []


def test_readme_and_metadata_reject_links(ready_ark, toy_repo, dirs):
    commit = ready_ark.archive("acme/toy-llm")[0]["resolved_commit"]
    snapshot = dirs["archive"] / "snapshots/acme/toy-llm" / commit
    manifest = snapshot / "llm-ark.json"
    actual = manifest.rename(dirs["export"] / "record")
    manifest.symlink_to(actual)
    url = f"/api/models/acme/toy-llm/snapshots/{commit}"
    assert ready_ark.get(url + "/readme").status_code == 400
    assert ready_ark.get(url + "/files").status_code == 400
    assert ready_ark.get("/api/storage/inspect").json()["errors"]
