from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fakehub import FakeHub, tiny_model_files

ORIGIN = "http://testserver"


@pytest.fixture
def hub():
    server = FakeHub().start()
    yield server
    server.stop()


@pytest.fixture
def dirs(tmp_path):
    d = {
        "config": tmp_path / "config",
        "archive": tmp_path / "archive",
        "runtime": tmp_path / "runtime",
        "export": tmp_path / "export",
    }
    for key in ("config", "archive", "runtime", "export"):
        d[key].mkdir()
    return d


def make_env(dirs, hub, **extra) -> dict:
    env = {
        "LLM_ARK_DEV": "1",
        "LLM_ARK_DEV_ALLOW_NON_MOUNT": "1",
        "LLM_ARK_ENABLE_FAULTS": "1",
        "LLM_ARK_CONFIG_DIR": str(dirs["config"]),
        "LLM_ARK_ARCHIVE_DIR": str(dirs["archive"]),
        "LLM_ARK_RUNTIME_DIR": str(dirs["runtime"]),
        "LLM_ARK_DEV_HF_ENDPOINT": hub.endpoint if hub else "http://127.0.0.1:9",
        "LLM_ARK_STALL_TIMEOUT": "20",
    }
    env.update(extra)
    return env


class Ark:
    """Test driver around a TestClient with Origin + CSRF handling."""

    def __init__(self, client: TestClient, app):
        self.client = client
        self.app = app
        self.csrf: str | None = None

    @property
    def state(self):
        return self.app.state.ark

    def req(self, method: str, url: str, **kwargs):
        headers = {"Origin": ORIGIN, **kwargs.pop("headers", {})}
        if self.csrf and method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            headers.setdefault("X-CSRF-Token", self.csrf)
        return self.client.request(method, url, headers=headers, **kwargs)

    def get(self, url, **kw):
        return self.req("GET", url, **kw)

    def post(self, url, **kw):
        return self.req("POST", url, **kw)

    def setup_admin(self, username="keeper", password="correct horse battery"):
        from llm_ark.auth import issue_setup_code

        code = issue_setup_code(self.state.db)
        r = self.post("/api/setup/admin", json={"setup_code": code, "username": username, "password": password})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf_token"]
        return r

    def enroll(self):
        r = self.post("/api/storage/enroll", json={"label": "TestArchive"})
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "ready", r.json()
        return r.json()

    def resolve(self, text, revision=None, expect=200):
        r = self.post("/api/resolve", json={"input": text, "revision": revision})
        assert r.status_code == expect, r.text
        return r.json()

    def confirm(self, preview_id, expect=(200, 201)):
        r = self.post("/api/jobs", json={"kind": "archive", "preview_id": preview_id})
        assert r.status_code in (expect if isinstance(expect, tuple) else (expect,)), r.text
        return r.json()

    def wait_job(self, job_id, states=("succeeded", "failed", "canceled"), timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.get(f"/api/jobs/{job_id}").json()
            if job["state"] in states:
                return job
            time.sleep(0.1)
        raise AssertionError(f"job {job_id} stuck in {job['state']} / {job.get('phase')}")

    def archive(self, repo_id, revision=None):
        preview = self.resolve(repo_id, revision)
        job = self.confirm(preview["preview_id"])["job"]
        return preview, self.wait_job(job["id"])

    def run_job(self, kind, repo_id, commit):
        r = self.post("/api/jobs", json={"kind": kind, "repo_id": repo_id, "commit": commit})
        assert r.status_code in (200, 201), r.text
        return self.wait_job(r.json()["job"]["id"])


@pytest.fixture
def make_ark(monkeypatch, dirs, hub):
    started = []

    def factory(env_overrides=None, use_hub=True, dirs_override=None):
        d = dirs_override or dirs
        env = make_env(d, hub if use_hub else None, **(env_overrides or {}))
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        from llm_ark.app import create_app
        from llm_ark.settings import load_settings

        app = create_app(load_settings())
        client = TestClient(app, base_url=ORIGIN)
        client.__enter__()
        started.append(client)
        return Ark(client, app)

    yield factory
    for client in started:
        try:
            client.__exit__(None, None, None)
        except Exception:
            pass


@pytest.fixture
def ark(make_ark):
    a = make_ark()
    a.setup_admin()
    return a


@pytest.fixture
def ready_ark(ark):
    ark.enroll()
    return ark


@pytest.fixture
def toy_repo(hub):
    repo = hub.add_repo("acme/toy-llm")
    repo.add_commit(tiny_model_files("v1"))
    return repo


@pytest.fixture
def big_repo(hub):
    """A repo whose main shard exceeds huggingface_hub's 10 MB HTTP write chunk, so partials land on disk."""
    repo = hub.add_repo("acme/big-llm")
    repo.add_commit(tiny_model_files("big", big=24_000_000))
    return repo
