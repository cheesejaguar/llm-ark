"""Durable, opt-in integrity sweeps. The supervisor advances by one revision when idle."""

from __future__ import annotations

import http.client
import json
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from . import hub
from .layout import LayoutError, open_regular, safe_child, write_atomic


class Schedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frequency: Literal["off", "weekly", "monthly"] = "off"
    weekday: int = Field(6, ge=0, le=6)
    day: int = Field(1, ge=1, le=28)
    hour: int = Field(2, ge=0, le=23)
    hours: int = Field(4, ge=1, le=24)
    paused: bool = False
    watch: bool = False
    low_percent: int = Field(10, ge=0, le=95)
    discord: bool = False
    ntfy: bool = False
    unraid: bool = False


def window(schedule: Schedule, now: datetime) -> tuple[str, bool]:
    """Key each run to its most recent due date. Continue unfinished work in nightly windows."""
    start = now.replace(hour=schedule.hour, minute=0, second=0, microsecond=0)
    if start > now:
        start -= timedelta(days=1)
    if schedule.frequency == "weekly":
        due = start - timedelta(days=(start.weekday() - schedule.weekday) % 7)
    else:
        month = start if start.day >= schedule.day else start.replace(day=1) - timedelta(days=1)
        due = month.replace(day=schedule.day)
    return f"{schedule.frequency}-{due.date()}", now < start + timedelta(hours=schedule.hours)


def destination(settings, channel):
    """Destinations come only from an operator-owned secret file, never from a web request."""
    try:
        path = safe_child(settings.config_dir, f"secrets/{channel}_url")
        with open_regular(path) as f:
            raw = f.read(1025).decode("ascii").strip()
        if len(raw) > 1024:
            return None
        pattern = (r"https://discord\.com/api/webhooks/[0-9]+/[\w.-]+" if channel == "discord"
                   else r"https://ntfy\.sh/[A-Za-z0-9_-]{1,64}")
        if re.fullmatch(pattern, raw):
            return urlsplit(raw)
    except (ValueError, OSError):
        return None
    return None


def deliver(settings, channel, message):
    if channel == "unraid":
        # A host-side helper forwards only these plain-text lines, with no access to Docker.
        folder = safe_child(settings.config_dir, "notifications")
        folder.mkdir(mode=0o700, exist_ok=True)
        if sum(1 for _ in folder.glob("*.txt")) >= 100:
            raise OSError("Notification inbox full")
        write_atomic(folder / f"{time.time_ns()}.txt", message.encode(), mode=0o600)
        return
    url = destination(settings, channel)
    if not url:
        raise ValueError("Destination missing")
    conn = http.client.HTTPSConnection(url.hostname, timeout=5)
    try:
        if channel == "discord":
            payload = json.dumps({"content": message, "allowed_mentions": {"parse": []}}).encode()
            mime = "application/json"
        else:
            payload, mime = message.encode(), "text/plain"
        conn.request("POST", url.path, body=payload, headers={"Content-Type": mime})
        if not 200 <= conn.getresponse().status < 300:
            raise OSError("Notification refused")
    finally:
        conn.close()


def notify(db, settings, message):
    config = Schedule(**db.get_setting("schedule", {}))
    failed = []
    for channel in ("ntfy", "discord", "unraid"):
        if getattr(config, channel):
            try:
                deliver(settings, channel, f"LLM Ark · {message}")
            except (OSError, ValueError, http.client.HTTPException):
                failed.append(channel)
    with db.tx():
        alerts = db.get_setting("alerts", [])
        alerts.insert(0, {"at": time.time(), "message": message, "failed": failed})
        db.set_setting("alerts", alerts[:30])


def check_upstream(db, settings, broker, repo_id):
    model = db.one("SELECT * FROM models WHERE repo_id=?", (repo_id,))
    if not model:
        raise LayoutError("That model is not in the library.")
    snaps = db.query("SELECT commit_sha, requested_ref FROM snapshots WHERE model_id = ? AND state='complete' "
                     "ORDER BY published_at DESC", (model["id"],))
    if repo_id.startswith("local-ark/") and (not snaps or snaps[0]["requested_ref"] == ":local:"):
        raise LayoutError("Local imports have no upstream repository.")
    ref = next((s["requested_ref"] for s in snaps if s["requested_ref"] and len(s["requested_ref"]) != 40), "main")
    now = time.time()
    try:
        info = hub.repo_info(repo_id, ref, hub.read_token(settings))
    except hub.HubError as exc:
        if exc.code in {"repo_not_found", "revision_not_found"}:
            upstream, message, commit = "gone", (
                "Hugging Face no longer lists this repository or branch (it may also be private or renamed). "
                "Your saved copy is unaffected."), None
        elif exc.code == "hub_unreachable":
            upstream, message, commit = "unreachable", "Archive intact. Hugging Face unreachable.", model["upstream_commit"]
        elif exc.code in {"gated", "gated_no_access", "bad_token"}:
            upstream, message, commit = "no_access", exc.message, model["upstream_commit"]
        else:
            raise
    else:
        commit = info.sha
        if any(s["commit_sha"] == commit for s in snaps):
            upstream, message = "current", f"No newer revision on {ref}."
        else:
            upstream, message = "newer", f"A newer revision is available on {ref}."
    db.execute("UPDATE models SET upstream_checked_at=?, upstream_state=?, upstream_commit=?, upstream_message=? "
               "WHERE id=?", (now, upstream, commit, message, model["id"]))
    broker.publish("library", repo_id=repo_id)
    if upstream == "gone" and model["upstream_state"] != "gone" and db.one(
            "SELECT 1 FROM lab_follows WHERE owner=?", (model["owner"],)):
        notify(db, settings, f"{repo_id} is no longer listed on the Hub. Check access or a possible rename.")
    return {"state": upstream, "message": message, "commit": commit, "ref": ref, "checked_at": now}


def allowed(db, now=None):
    schedule = Schedule(**db.get_setting("schedule", {}))
    return (schedule.frequency != "off" and not schedule.paused
            and window(schedule, now or datetime.now(UTC))[1])


def tick(sup, status, now=None):
    db, settings = sup.db, sup.settings
    schedule = Schedule(**db.get_setting("schedule", {}))
    if not status.can_read:
        return
    if status.total_bytes and status.free_bytes is not None:
        low = status.free_bytes * 100 < status.total_bytes * schedule.low_percent
        if low != db.get_setting("low_space", False):
            db.set_setting("low_space", low)
            if low:
                notify(db, settings, f"Less than {schedule.low_percent}% free on the archive share.")
    if schedule.frequency == "off" or schedule.paused:
        return
    now = now or datetime.now(UTC)
    key, inside = window(schedule, now)
    if not inside:
        return
    state = db.get_setting("sweep", {})
    if not state or (state.get("finished") and state["key"] != key):
        # A new schedule starts on its chosen date, not during today's unrelated window.
        first_date = db.get_setting("schedule_start", 0)
        due = datetime.fromisoformat(key.split("-", 1)[1]).replace(hour=schedule.hour, tzinfo=UTC)
        if (due + timedelta(hours=schedule.hours)).timestamp() <= first_date:
            return
        highest = db.one("SELECT MAX(id) FROM snapshots WHERE state='complete'")[0]
        if not highest:
            return
        state = {"key": key, "through": highest, "cursor": 0, "checked": 0, "issues": 0,
                 "started": now.timestamp(), "finished": None}
        db.set_setting("sweep", state)
    if state.get("finished"):
        return
    if state.get("job"):
        job = db.one("SELECT state, snapshot_id, result FROM jobs WHERE id=?", (state["job"],))
        if job and job["state"] in ("queued", "running"):
            return
        if job:
            state["cursor"] = job["snapshot_id"]
            state["checked"] += 1
            if job["state"] != "succeeded" or not json.loads(job["result"] or "{}").get("verify", {}).get("ok"):
                state["issues"] += 1
        state.pop("job")
        db.set_setting("sweep", state)
    snap = db.one("SELECT s.id,s.commit_sha,s.bytes,s.file_count,s.requested_ref,m.repo_id,m.upstream_checked_at,"
                  "f.owner AS followed FROM snapshots s JOIN models m ON s.model_id=m.id "
                  "LEFT JOIN lab_follows f ON m.owner=f.owner WHERE s.state='complete' AND s.id>? AND s.id<=? "
                  "ORDER BY s.id LIMIT 1", (state["cursor"], state["through"]))
    if not snap:
        state["finished"] = now.timestamp()
        db.set_setting("sweep", state)
        return
    if (schedule.watch and snap["followed"] and snap["requested_ref"] != ":local:"
            and (snap["upstream_checked_at"] or 0) < state["started"]):
        try:
            check_upstream(db, settings, sup.broker, snap["repo_id"])
        except (hub.HubError, LayoutError):
            pass
    result = sup.enqueue("verify", snap["repo_id"], commit=snap["commit_sha"], snapshot_id=snap["id"],
                         plan={"total_bytes": snap["bytes"], "file_count": snap["file_count"], "scheduled": True})
    state["job"] = result["job"]["id"]
    db.set_setting("sweep", state)
