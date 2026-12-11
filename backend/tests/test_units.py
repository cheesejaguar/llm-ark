"""Small pure-function checks."""

from __future__ import annotations

import sqlite3

import pytest

from llm_ark.hub import HubError, parse_model_input, weight_groups
from llm_ark.layout import LayoutError, safe_child, validate_repo_id
from llm_ark.storage import preflight_space


@pytest.mark.parametrize("text,repo,rev", [
    ("Qwen/Qwen3-32B", "Qwen/Qwen3-32B", None),
    ("https://huggingface.co/Qwen/Qwen3-32B", "Qwen/Qwen3-32B", None),
    ("huggingface.co/Qwen/Qwen3-32B/tree/v1.0", "Qwen/Qwen3-32B", "v1.0"),
    ("https://hf.co/acme/m/blob/main/config.json", "acme/m", "main"),
    ("https://huggingface.co/acme/m/tree/refs%2Fpr%2F3", "acme/m", "refs/pr/3"),
])
def test_parse_inputs(text, repo, rev):
    parsed = parse_model_input(text)
    assert parsed.repo_id == repo and parsed.revision == rev


def test_explicit_revision_wins():
    assert parse_model_input("https://huggingface.co/a/b/tree/x", "y").revision == "y"


def test_weight_groups_explain_quantizations():
    files = [{"path": f"model-{q}.gguf", "size": s} for q, s in
             [("Q4_K_M", 18_000), ("Q5_K_M", 21_000), ("Q8_0", 32_000), ("BF16", 61_000)]]
    files.append({"path": "README.md", "size": 10})
    g = weight_groups(files)
    assert {v["name"] for v in g["variants"]} == {"Q4_K_M", "Q5_K_M", "Q8_0", "BF16"}
    assert "4 variants" in g["note"]
    multi = weight_groups([{"path": "model.safetensors", "size": 10}, {"path": "pytorch_model.bin", "size": 10}])
    assert "2 formats" in multi["note"]


def test_preflight_space():
    plan = preflight_space(free_bytes=50 * 10**9, remaining_bytes=60 * 10**9, largest_file=5 * 10**9,
                           reserved_by_other_jobs=0, unraid_user_share=True)
    assert plan.ok is False and any("Not enough" in w for w in plan.warnings)
    assert any("Minimum Free Space" in w for w in plan.warnings)
    ok = preflight_space(10**13, 10**9, 10**8, 0, False)
    assert ok.ok and not ok.warnings


def test_safe_child_rejects(tmp_path):
    for bad in ("../x", "/etc/passwd", "a/../../b", "a\\b", "a\x00b", ""):
        with pytest.raises(LayoutError):
            safe_child(tmp_path, bad)
    (tmp_path / "link").symlink_to("/etc")
    with pytest.raises(LayoutError):
        safe_child(tmp_path, "link/passwd")
    with pytest.raises(LayoutError):
        validate_repo_id("a--b/c")


def test_db_backup_is_consistent(tmp_path):
    from llm_ark.db import Database

    db = Database(tmp_path / "c.sqlite3")
    db.set_setting("hello", {"x": 1})
    out = db.backup_to(tmp_path / "b" / "backup.sqlite3")
    conn = sqlite3.connect(out)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT value FROM settings WHERE key='hello'").fetchone()[0] == '{"x": 1}'
    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 1


def test_newer_schema_refused(tmp_path):
    from llm_ark.db import Database, DatabaseError

    path = tmp_path / "c.sqlite3"
    Database(path).close()
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version=99")
    conn.close()
    with pytest.raises(DatabaseError):
        Database(path)
